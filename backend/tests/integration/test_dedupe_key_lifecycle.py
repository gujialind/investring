"""#997：dedupe_key 创建、更新、取消与通用 trade 旁路的集成回归。"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.models import AuditLog, ShareChangeEvent, Subscription
from app.services.dedupe_guard import (
    cash_transfer_dedupe_hash,
    share_event_dedupe_hash,
    subscription_dedupe_hash,
)
from tests.factories import (
    create_investor,
    create_platform,
    create_portfolio,
    create_product,
    create_share_change_event,
    ensure_trading_day,
)
from tests.integration.cash_transfer_helpers import (
    PLAT_A,
    PLAT_B,
    T,
    cash_transfer_group_legs,
    create_cash_transfer_via_api,
    ensure_cash_transfer_trading_days,
    setup_cash_transfer_portfolio,
)


def test_cash_key_only_sell_and_allow_duplicate_null(client, admin_headers, test_db):
    code = "DKL_CT_CREATE"
    ensure_cash_transfer_trading_days(test_db)
    setup_cash_transfer_portfolio(test_db, code)

    first_resp = create_cash_transfer_via_api(
        client, admin_headers, code, False, amount=100
    )
    assert first_resp.status_code == 200, first_resp.text
    first = first_resp.json()
    legs = cash_transfer_group_legs(test_db, first["transfer_group"])
    assert legs["sell"].dedupe_key == cash_transfer_dedupe_hash(
        portfolio_code=code,
        from_platform=PLAT_A,
        to_platform=PLAT_B,
        transfer_date=T,
        amount=Decimal("100"),
    )
    assert legs["buy"].dedupe_key is None

    forced = create_cash_transfer_via_api(
        client, admin_headers, code, False, amount=100, allow_duplicate=True
    )
    assert forced.status_code == 200, forced.text
    forced_group = forced.json()["transfer_group"]
    forced_legs = cash_transfer_group_legs(test_db, forced_group)
    assert forced_legs["sell"].dedupe_key is None
    assert forced_legs["buy"].dedupe_key is None


def test_cash_generic_trade_cancel_releases_only_when_both_legs_cancelled(
    client, admin_headers, test_db
):
    code = "DKL_CT_CANCEL"
    ensure_cash_transfer_trading_days(test_db)
    setup_cash_transfer_portfolio(test_db, code)
    resp = create_cash_transfer_via_api(
        client, admin_headers, code, False, amount=100
    )
    assert resp.status_code == 200, resp.text
    group = resp.json()["transfer_group"]
    legs = cash_transfer_group_legs(test_db, group)

    # 手工制造半取消：通用 cancel sell 后 sync 可能联动 buy，因此直接置 buy
    # active 来验证组级释放守卫，不把异常状态当作正常业务路径。
    legs["sell"].status = "cancelled"
    legs["buy"].status = "confirmed"
    test_db.commit()
    from app.services.dedupe_guard import release_cash_transfer_key

    release_cash_transfer_key(test_db, group)
    test_db.flush()
    assert legs["sell"].dedupe_key is not None

    # 恢复完整 pending 后走真实通用端点（该端点只允许 pending）；端点会
    # 联动撤销 paired cash leg。这里只构造可取消状态，不绕过被测释放逻辑。
    legs["sell"].status = "pending"
    legs["buy"].status = "pending"
    test_db.commit()
    resp = client.post(f"/api/trades/{legs['sell'].id}/cancel", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    test_db.expire_all()
    legs = cash_transfer_group_legs(test_db, group)
    assert legs["sell"].status == "cancelled"
    assert legs["buy"].status == "cancelled"
    assert legs["sell"].dedupe_key is None

    deleted = client.delete(
        f"/api/trades/{legs['sell'].id}", headers=admin_headers
    )
    assert deleted.status_code == 200, deleted.text
    recreated = create_cash_transfer_via_api(
        client, admin_headers, code, False, amount=100
    )
    assert recreated.status_code == 200, recreated.text


def test_subscription_cancel_releases_key(client, admin_headers, test_db):
    from tests.factories import create_investor

    code = "DKL_SUB_CANCEL"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="MYCF")
    create_investor(test_db, code="DKL_INV", name="key test")
    ensure_trading_day(test_db, date(2025, 6, 9), is_open=True)
    payload = {
        "portfolio_code": code,
        "investor_code": "DKL_INV",
        "platform_code": "MYCF",
        "sub_type": "subscribe",
        "apply_date": "2025-06-09",
        "amount": 1000,
    }
    resp = client.post("/api/subscriptions", json=payload, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    sub_id = resp.json()["id"]
    sub = test_db.query(Subscription).filter_by(id=sub_id).one()
    expected = subscription_dedupe_hash(
        portfolio_code=code,
        investor_code="DKL_INV",
        platform_code="MYCF",
        sub_type="subscribe",
        apply_date=date(2025, 6, 9),
        amount=Decimal("1000"),
        shares=None,
    )
    assert sub.dedupe_key == expected

    resp = client.post(f"/api/subscriptions/{sub_id}/cancel", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    test_db.expire_all()
    assert test_db.query(Subscription).filter_by(id=sub_id).one().dedupe_key is None


def test_subscription_put_recomputes_key_and_conflict_rolls_back(
    client, admin_headers, test_db
):
    code = "DKL_SUB_PUT"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="MYCF")
    create_investor(test_db, code="DKL_SUB_PUT_INV", name="put key test")
    ensure_trading_day(test_db, date(2025, 6, 9), is_open=True)
    payload = {
        "portfolio_code": code,
        "investor_code": "DKL_SUB_PUT_INV",
        "platform_code": "MYCF",
        "sub_type": "subscribe",
        "apply_date": "2025-06-09",
        "amount": 1000,
    }
    first_resp = client.post("/api/subscriptions", json=payload, headers=admin_headers)
    assert first_resp.status_code == 200, first_resp.text
    second_resp = client.post(
        "/api/subscriptions",
        json={**payload, "amount": 2000},
        headers=admin_headers,
    )
    assert second_resp.status_code == 200, second_resp.text
    first_id = first_resp.json()["id"]
    second_id = second_resp.json()["id"]

    conflict = client.put(
        f"/api/subscriptions/{second_id}",
        json={"amount": 1000},
        headers=admin_headers,
    )
    assert conflict.status_code == 422, conflict.text
    assert conflict.json()["detail"]["error"] == "DUPLICATE_SUBSCRIPTION"
    assert conflict.json()["detail"]["details"]["existing_id"] == first_id
    test_db.expire_all()
    unchanged = test_db.get(Subscription, second_id)
    assert unchanged.amount == Decimal("2000.0000")
    assert unchanged.dedupe_key == subscription_dedupe_hash(
        portfolio_code=code,
        investor_code="DKL_SUB_PUT_INV",
        platform_code="MYCF",
        sub_type="subscribe",
        apply_date=date(2025, 6, 9),
        amount=Decimal("2000"),
        shares=None,
    )
    assert test_db.query(AuditLog).filter_by(
        resource_type="subscription", resource_id=str(second_id), action="update"
    ).count() == 0

    # 另一笔普通托管行改金额：key 必须跟随合并终值。
    moved = client.put(
        f"/api/subscriptions/{first_id}",
        json={"amount": 1100},
        headers=admin_headers,
    )
    assert moved.status_code == 200, moved.text
    test_db.expire_all()
    updated = test_db.get(Subscription, first_id)
    assert updated.dedupe_key == subscription_dedupe_hash(
        portfolio_code=code,
        investor_code="DKL_SUB_PUT_INV",
        platform_code="MYCF",
        sub_type="subscribe",
        apply_date=date(2025, 6, 9),
        amount=Decimal("1100"),
        shares=None,
    )


def test_event_forced_adjustment_amounts_participate_in_put_key(
    client, admin_headers, test_db
):
    code = "DKL_EVENT_ADJ_KEY"
    create_portfolio(test_db, code=code, status="active")
    create_product(
        test_db, code="DKL_ADJ_FUND", market="CN_OTC",
        product_type="OEF", asset_class_code="ASSET_STOCK",
    )
    ensure_trading_day(test_db, date(2025, 11, 12), is_open=True)
    event = create_share_change_event(
        test_db, code, "DKL_ADJ_FUND", "CN_OTC",
        event_type="forced_adjustment", ex_date=date(2025, 11, 12),
        status="pending", platform_code=None,
        shares_change=Decimal("10"), cash_change=Decimal("0"),
    )
    event.dedupe_key = share_event_dedupe_hash(
        portfolio_code=code,
        product_code="DKL_ADJ_FUND",
        market="CN_OTC",
        event_type=event.event_type,
        ex_date=event.ex_date,
        platform_code=None,
        shares_change=event.shares_change,
        cash_change=event.cash_change,
    )
    test_db.commit()

    resp = client.put(
        f"/api/share-change-events/{event.id}",
        json={"shares_change": "12.3456"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    test_db.expire_all()
    updated = test_db.get(ShareChangeEvent, event.id)
    assert updated.dedupe_key == share_event_dedupe_hash(
        portfolio_code=code,
        product_code="DKL_ADJ_FUND",
        market="CN_OTC",
        event_type="forced_adjustment",
        ex_date=date(2025, 11, 12),
        platform_code=None,
        shares_change=Decimal("12.3456"),
        cash_change=Decimal("0"),
    )


def test_subscription_confirm_unconfirm_and_delete_keep_or_release_key(
    client, admin_headers, test_db, monkeypatch
):
    code = "DKL_SUB_ACTIVE_KEY"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="MYCF")
    create_investor(test_db, code="DKL_ACTIVE_INV", name="active key test")
    day = date(2025, 6, 9)
    ensure_trading_day(test_db, day, is_open=True)
    resp = client.post(
        "/api/subscriptions",
        json={
            "portfolio_code": code,
            "investor_code": "DKL_ACTIVE_INV",
            "platform_code": "MYCF",
            "sub_type": "subscribe",
            "apply_date": day.isoformat(),
            "amount": 1000,
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    sub_id = resp.json()["id"]
    before = test_db.get(Subscription, sub_id).dedupe_key
    assert before

    # 本用例只验证 key 生命周期；净值确认的业务计算由既有生命周期套件覆盖。
    from app.routers import subscriptions as subscription_router

    monkeypatch.setattr(
        subscription_router, "confirm_single_subscription",
        lambda db, sub: setattr(sub, "status", "confirmed"),
    )
    monkeypatch.setattr(
        subscription_router, "unconfirm_single_subscription",
        lambda db, sub: setattr(sub, "status", "pending"),
    )
    confirmed = client.post(f"/api/subscriptions/{sub_id}/confirm", headers=admin_headers)
    assert confirmed.status_code == 200, confirmed.text
    assert test_db.get(Subscription, sub_id).dedupe_key == before
    unconfirmed = client.post(f"/api/subscriptions/{sub_id}/unconfirm", headers=admin_headers)
    assert unconfirmed.status_code == 200, unconfirmed.text
    assert test_db.get(Subscription, sub_id).dedupe_key == before

    deleted = client.delete(f"/api/subscriptions/{sub_id}", headers=admin_headers)
    assert deleted.status_code == 200, deleted.text
    test_db.expire_all()
    assert test_db.get(Subscription, sub_id) is None
    recreated = client.post(
        "/api/subscriptions",
        json={
            "portfolio_code": code,
            "investor_code": "DKL_ACTIVE_INV",
            "platform_code": "MYCF",
            "sub_type": "subscribe",
            "apply_date": day.isoformat(),
            "amount": 1000,
        },
        headers=admin_headers,
    )
    assert recreated.status_code == 200, recreated.text


def test_event_put_updates_key_and_conflict_rolls_back(
    client, admin_headers, test_db
):
    code = "DKL_EVENT_PUT"
    create_portfolio(test_db, code=code, status="active")
    create_product(
        test_db, code="DKL_FUND", market="CN_OTC",
        product_type="OEF", asset_class_code="ASSET_STOCK",
    )
    create_platform(test_db, code="DKL_PLAT")
    for day in (
        date(2025, 11, 10), date(2025, 11, 12),
        date(2025, 11, 13), date(2025, 11, 14),
    ):
        ensure_trading_day(test_db, day, is_open=True)

    def make(ex_date):
        event = create_share_change_event(
            test_db, code, "DKL_FUND", "CN_OTC",
            event_type="cash_dividend", ex_date=ex_date,
            entitlement_date=date(2025, 11, 10), status="pending",
            platform_code="DKL_PLAT", div_cash=Decimal("0.1"),
        )
        event.dedupe_key = share_event_dedupe_hash(
            portfolio_code=code,
            product_code="DKL_FUND",
            market="CN_OTC",
            event_type=event.event_type,
            ex_date=event.ex_date,
            platform_code=event.platform_code,
        )
        test_db.commit()
        return event

    first = make(date(2025, 11, 12))
    second = make(date(2025, 11, 13))
    resp = client.put(
        f"/api/share-change-events/{second.id}",
        json={"ex_date": "2025-11-12"},
        headers=admin_headers,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"] == "DUPLICATE_SHARE_EVENT"
    assert resp.json()["detail"]["details"]["existing_id"] == first.id
    test_db.expire_all()
    unchanged = test_db.query(ShareChangeEvent).filter_by(id=second.id).one()
    assert unchanged.ex_date == date(2025, 11, 13)
    assert test_db.query(AuditLog).filter_by(
        resource_type="share_change_event", resource_id=str(second.id), action="update"
    ).count() == 0

    # 改成另一个合法且无冲突的日期，已托管 key 必须随终值更新。
    resp = client.put(
        f"/api/share-change-events/{second.id}",
        json={"ex_date": "2025-11-14"},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    test_db.expire_all()
    updated = test_db.query(ShareChangeEvent).filter_by(id=second.id).one()
    assert updated.ex_date == date(2025, 11, 14)
    assert updated.dedupe_key == share_event_dedupe_hash(
        portfolio_code=code,
        product_code="DKL_FUND",
        market="CN_OTC",
        event_type=updated.event_type,
        ex_date=updated.ex_date,
        platform_code=updated.platform_code,
    )

    deleted = client.delete(
        f"/api/share-change-events/{first.id}", headers=admin_headers
    )
    assert deleted.status_code == 200, deleted.text
    recreated = client.post(
        "/api/share-change-events",
        json={
            "portfolio_code": code,
            "product_code": "DKL_FUND",
            "market": "CN_OTC",
            "event_type": "cash_dividend",
            "ex_date": "2025-11-12",
            "entitlement_date": "2025-11-10",
            "platform_code": "DKL_PLAT",
            "div_cash": 0.1,
        },
        headers=admin_headers,
    )
    assert recreated.status_code == 200, recreated.text


def test_subscription_unique_race_returns_existing_owner(client, admin_headers, test_db, monkeypatch):
    code = "DKL_SUB_DB_RACE"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="MYCF")
    create_investor(test_db, code="DKL_DB_RACE_INV", name="db race test")
    ensure_trading_day(test_db, date(2025, 6, 9), is_open=True)
    payload = {
        "portfolio_code": code,
        "investor_code": "DKL_DB_RACE_INV",
        "platform_code": "MYCF",
        "sub_type": "subscribe",
        "apply_date": "2025-06-09",
        "amount": 1000,
    }
    first = client.post("/api/subscriptions", json=payload, headers=admin_headers)
    assert first.status_code == 200, first.text

    from app.services import subscription_service

    monkeypatch.setattr(subscription_service, "find_duplicate_subscription", lambda *a, **k: None)
    second = client.post("/api/subscriptions", json=payload, headers=admin_headers)
    assert second.status_code == 422, second.text
    detail = second.json()["detail"]
    assert detail["error"] == "DUPLICATE_SUBSCRIPTION"
    assert detail["details"]["existing_id"] == first.json()["id"]


def test_event_unique_race_returns_owner_and_missing_owner_diagnostic(
    client, admin_headers, test_db, monkeypatch
):
    code = "DKL_EVENT_DB_RACE"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="DKL_PLAT")
    create_product(
        test_db, code="DKL_RACE_FUND", market="CN_OTC",
        product_type="OEF", asset_class_code="ASSET_STOCK",
    )
    ensure_trading_day(test_db, date(2025, 11, 12), is_open=True)
    payload = {
        "portfolio_code": code,
        "product_code": "DKL_RACE_FUND",
        "market": "CN_OTC",
        "event_type": "cash_dividend",
        "ex_date": "2025-11-12",
        "entitlement_date": "2025-11-10",
        "platform_code": "DKL_PLAT",
        "div_cash": 0.1,
    }
    first = client.post("/api/share-change-events", json=payload, headers=admin_headers)
    assert first.status_code == 200, first.text

    from app.services import share_change_event_service

    monkeypatch.setattr(share_change_event_service, "find_duplicate_share_event", lambda *a, **k: None)
    second = client.post("/api/share-change-events", json=payload, headers=admin_headers)
    assert second.status_code == 422, second.text
    detail = second.json()["detail"]
    assert detail["details"]["existing_id"] == first.json()["id"]

    monkeypatch.setattr(share_change_event_service, "find_dedupe_key_owner", lambda *a, **k: None)
    missing = client.post("/api/share-change-events", json=payload, headers=admin_headers)
    assert missing.status_code == 422, missing.text
    missing_details = missing.json()["detail"]["details"]
    assert missing_details["existing_id"] is None
    assert len(missing_details["dedupe_key"]) == 64


def test_cash_unique_race_returns_existing_group(client, admin_headers, test_db, monkeypatch):
    code = "DKL_CT_DB_RACE"
    ensure_cash_transfer_trading_days(test_db)
    setup_cash_transfer_portfolio(test_db, code)
    first = create_cash_transfer_via_api(client, admin_headers, code, False, amount=100)
    assert first.status_code == 200, first.text

    from app.services import cash_transfer_service

    monkeypatch.setattr(cash_transfer_service, "find_duplicate_cash_transfer", lambda *a, **k: None)
    second = create_cash_transfer_via_api(client, admin_headers, code, False, amount=100)
    assert second.status_code == 422, second.text
    details = second.json()["detail"]["details"]
    assert details["existing_id"] == first.json()["sell_trade_id"]
    assert details["existing_transfer_group"] == first.json()["transfer_group"]


def _mysql_deadlock_on_first_commit(monkeypatch, session):
    original_commit = session.commit
    attempts = 0

    def commit_once_then_deadlock():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OperationalError(
                "INSERT INTO dedupe_test",
                {},
                Exception(1213, "Deadlock found when trying to get lock"),
            )
        return original_commit()

    monkeypatch.setattr(session, "commit", commit_once_then_deadlock)
    return lambda: attempts


def test_subscription_put_refreshes_cancelled_state_before_recomputing_key(
    client, admin_headers, test_db
):
    code = "DKL_SUB_STALE_CANCEL"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="MYCF")
    create_investor(test_db, code="DKL_STALE_INV", name="stale cancel test")
    ensure_trading_day(test_db, date(2025, 6, 9), is_open=True)
    response = client.post(
        "/api/subscriptions",
        json={
            "portfolio_code": code,
            "investor_code": "DKL_STALE_INV",
            "platform_code": "MYCF",
            "sub_type": "subscribe",
            "apply_date": "2025-06-09",
            "amount": 1000,
        },
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    sub_id = response.json()["id"]

    # 保留 Session 身份映射中的 pending 对象，另用 SQL 模拟取消事务已提交。
    stale = test_db.get(Subscription, sub_id)
    assert stale.status == "pending" and stale.dedupe_key is not None
    test_db.execute(
        text(
            "UPDATE subscription SET status='cancelled', dedupe_key=NULL WHERE id=:id"
        ),
        {"id": sub_id},
    )
    # Core UPDATE 不同步 stale 的 ORM 属性；它仍保留读取时的 pending/key。
    # populate_existing 必须在锁定读取时丢弃这份陈旧状态。
    put = client.put(
        f"/api/subscriptions/{sub_id}",
        json={"amount": 2000},
        headers=admin_headers,
    )
    assert put.status_code == 422, put.text
    test_db.expire_all()
    current = test_db.get(Subscription, sub_id)
    assert current.status == "cancelled"
    assert current.dedupe_key is None
    assert current.amount == Decimal("1000.0000")


@pytest.mark.parametrize("resource", ["subscription", "share_event", "cash_transfer"])
def test_create_endpoints_replay_whole_unit_after_1213(
    client, admin_headers, test_db, monkeypatch, resource
):
    """模拟 1213 只验证端点事务边界；真实 MySQL 死锁另需隔离库演练。"""
    if resource == "subscription":
        code = "DKL_1213_SUB"
        create_portfolio(test_db, code=code, status="active")
        create_investor(test_db, code="DKL_1213_INV", name="deadlock replay")
        ensure_trading_day(test_db, date(2025, 6, 9), is_open=True)
    elif resource == "share_event":
        code = "DKL_1213_EVENT"
        create_portfolio(test_db, code=code, status="active")
        create_product(
            test_db, code="DKL_1213_FUND", market="CN_OTC",
            product_type="OEF", asset_class_code="ASSET_STOCK",
        )
        ensure_trading_day(test_db, date(2025, 11, 11), is_open=True)
        ensure_trading_day(test_db, date(2025, 11, 12), is_open=True)
    else:
        code = "DKL_1213_CT"
        ensure_cash_transfer_trading_days(test_db)
        setup_cash_transfer_portfolio(test_db, code)

    # 造数全部提交后再注入首次 commit 1213，避免污染 fixture/业务前置。
    attempts = _mysql_deadlock_on_first_commit(monkeypatch, test_db)
    if resource == "subscription":
        response = client.post(
            "/api/subscriptions",
            json={
                "portfolio_code": code,
                "investor_code": "DKL_1213_INV",
                "platform_code": "MYCF",
                "sub_type": "subscribe",
                "apply_date": "2025-06-09",
                "amount": 1000,
            },
            headers=admin_headers,
        )
    elif resource == "share_event":
        response = client.post(
            "/api/share-change-events",
            json={
                "portfolio_code": code,
                "product_code": "DKL_1213_FUND",
                "market": "CN_OTC",
                "event_type": "share_split",
                "ex_date": "2025-11-12",
                "entitlement_date": "2025-11-11",
                "platform_code": None,
                "ratio": 2,
            },
            headers=admin_headers,
        )
    else:
        response = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=100
        )

    assert response.status_code == 200, response.text
    assert attempts() == 2
