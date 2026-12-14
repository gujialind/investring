# ============ 集成测试：份额变动事件录入防重（issue #995 Phase A） ============
# 自然键：组合/产品/市场/事件族/除息日/平台；分红三类归一为 dividend 族，
# forced_adjustment 另比量化后的份额/金额；只匹配 pending/confirmed 父事件。
# 本文件钉住 REST 创建路径的 422/放行/边界，以及自动检测行（event_source=tushare）
# 对人工录入同样可见——后者是 #1003 跨路径收敛的前提。

from datetime import date
from decimal import Decimal

import pytest

from app.models.share_change_event import ShareChangeEvent
from tests.factories import (
    create_platform, create_portfolio, create_position_snapshot, create_product,
    create_share_change_event, ensure_trading_day,
)

PORT = "P995"
FUND = "FUND995.OF"
PLAT = "PLAT995"
ENT = date(2026, 10, 16)   # 权益登记日（周五，基线快照日）
EX = date(2026, 10, 19)    # 除息日（周一）
SHARES = 10000.0


@pytest.fixture
def base(test_db):
    create_portfolio(test_db, code=PORT, status="active")
    create_product(test_db, code=FUND, market="CN_OTC", product_type="OEF")
    create_platform(test_db, code=PLAT)
    ensure_trading_day(test_db, ENT, is_open=True)
    ensure_trading_day(test_db, date(2026, 10, 17), is_open=False)
    ensure_trading_day(test_db, date(2026, 10, 18), is_open=False)
    ensure_trading_day(test_db, EX, is_open=True)
    create_position_snapshot(
        test_db, PORT, FUND, "CN_OTC", snapshot_date=ENT, shares=SHARES,
        unit_price=1.0, cost_price=1.0, market_value=SHARES, platform_code=PLAT,
    )
    test_db.commit()
    return test_db


def _body(**overrides):
    body = {
        "portfolio_code": PORT,
        "product_code": FUND,
        "market": "CN_OTC",
        "event_type": "cash_dividend",
        "ex_date": EX.isoformat(),
        "entitlement_date": ENT.isoformat(),
        "platform_code": PLAT,
        "div_cash": 0.05,
    }
    body.update(overrides)
    return body


def _error(resp):
    assert resp.status_code == 422, resp.json()
    return resp.json()["detail"]


def _post(client, admin_headers, **overrides):
    return client.post(
        "/api/share-change-events", json=_body(**overrides), headers=admin_headers
    )


class TestShareEventDedupe:
    def test_same_key_rejected_with_existing_metadata(self, client, admin_headers, base):
        first = _post(client, admin_headers)
        assert first.status_code in (200, 201), first.json()
        first_id = first.json()["id"]

        detail = _error(_post(client, admin_headers))
        assert detail["error"] == "DUPLICATE_SHARE_EVENT"
        assert detail["details"]["existing_id"] == first_id
        assert detail["details"]["existing_status"] == "pending"
        assert detail["details"]["existing_event_type"] == "cash_dividend"
        assert detail["details"]["platform_code"] == PLAT
        assert detail["details"]["ex_date"] == EX.isoformat()
        # 摘要/建议由调用端按 details 渲染；message 不泄漏 REST/CLI 专用参数
        assert "allow_duplicate" not in detail["message"]
        assert str(first_id) not in detail["message"]
        base.expire_all()
        assert base.query(ShareChangeEvent).count() == 1

    def test_cancelled_does_not_block_confirmed_still_blocks(self, client, admin_headers, base):
        first = _post(client, admin_headers)
        first_id = first.json()["id"]
        event = base.get(ShareChangeEvent, first_id)
        event.status = "cancelled"
        # 直接状态造数绕过 service，必须同时模拟 #997 的取消 key 释放。
        event.dedupe_key = None
        base.commit()

        assert _post(client, admin_headers).status_code in (200, 201)

        base.expire_all()
        second = base.query(ShareChangeEvent).filter(
            ShareChangeEvent.status == "pending"
        ).one()
        second.status = "confirmed"
        base.commit()

        detail = _error(_post(client, admin_headers, div_cash=0.05))
        assert detail["details"]["existing_id"] == second.id

    def test_dividend_family_cross_type_blocks(self, client, admin_headers, base):
        pending = create_share_change_event(
            base, PORT, FUND, "CN_OTC", event_type="dividend_pending",
            ex_date=EX, entitlement_date=ENT, platform_code=PLAT,
            event_source="tushare",
        )
        detail = _error(_post(client, admin_headers, event_type="cash_dividend"))
        assert detail["details"]["existing_id"] == pending.id
        assert detail["details"]["existing_event_type"] == "dividend_pending"

        base.delete(pending)
        base.commit()
        cash = _post(client, admin_headers, event_type="cash_dividend")
        cash_id = cash.json()["id"]
        detail = _error(_post(client, admin_headers, event_type="reinvest_dividend"))
        assert detail["details"]["existing_id"] == cash_id

    def test_auto_source_row_visible_to_manual_create(self, client, admin_headers, base):
        """#1003 前提：查询不按 event_source 过滤。"""
        auto = create_share_change_event(
            base, PORT, FUND, "CN_OTC", event_type="cash_dividend",
            ex_date=EX, entitlement_date=ENT, platform_code=PLAT,
            event_source="tushare", div_cash=Decimal("0.05"),
        )
        detail = _error(_post(client, admin_headers))
        assert detail["details"]["existing_id"] == auto.id

    def test_fund_level_types_are_exact(self, client, admin_headers, base):
        split_body = _body(
            event_type="share_split", platform_code=None, ratio=2, div_cash=None
        )
        first = client.post("/api/share-change-events", json=split_body, headers=admin_headers)
        assert first.status_code in (200, 201), first.json()

        bonus = client.post(
            "/api/share-change-events",
            json=_body(event_type="bonus_share", platform_code=None, ratio=0.1, div_cash=None),
            headers=admin_headers,
        )
        assert bonus.status_code in (200, 201), bonus.json()

        detail = _error(client.post(
            "/api/share-change-events", json=split_body, headers=admin_headers
        ))
        assert detail["details"]["existing_event_type"] == "share_split"

    def test_fund_level_null_platform_hits(self, client, admin_headers, base):
        body = _body(event_type="share_split", platform_code=None, ratio=2, div_cash=None)
        first = client.post("/api/share-change-events", json=body, headers=admin_headers)
        assert first.status_code in (200, 201), first.json()
        detail = _error(client.post("/api/share-change-events", json=body, headers=admin_headers))
        assert detail["details"]["platform_code"] is None
        assert detail["details"]["existing_id"] == first.json()["id"]

    def test_forced_adjustment_compares_amounts(self, client, admin_headers, base):
        base_body = dict(
            event_type="forced_adjustment", platform_code=PLAT, div_cash=None,
            shares_change=10, cash_change=0,
        )
        first = _post(client, admin_headers, **base_body)
        assert first.status_code in (200, 201), first.json()

        different = _post(client, admin_headers, **{**base_body, "shares_change": 11})
        assert different.status_code in (200, 201), different.json()

        detail = _error(_post(client, admin_headers, **base_body))
        assert detail["details"]["existing_id"] == first.json()["id"]

    @pytest.mark.parametrize("first_cash,second_cash", [(None, 0), (0, None)])
    def test_forced_adjustment_none_and_zero_cash_are_equivalent(
        self, client, admin_headers, base, first_cash, second_cash
    ):
        """UI 恒提交 0、CLI 省略为 None：同一「无现金腿」不得因端不同漏判。"""
        common = dict(
            event_type="forced_adjustment", platform_code=PLAT, div_cash=None,
            shares_change=10,
        )
        first = _post(client, admin_headers, **common, cash_change=first_cash)
        assert first.status_code in (200, 201), first.json()

        detail = _error(_post(client, admin_headers, **common, cash_change=second_cash))
        assert detail["details"]["existing_id"] == first.json()["id"]

    def test_forced_adjustment_cash_rounds_through_column_scale(
        self, client, admin_headers, base
    ):
        """4 位列标度半进位边界：100.0049999 落库为 100.0050，均折到 100.01。"""
        common = dict(
            event_type="forced_adjustment", platform_code=PLAT, div_cash=None,
            shares_change=10,
        )
        first = _post(client, admin_headers, **common, cash_change=100.0049999)
        assert first.status_code in (200, 201), first.json()

        detail = _error(_post(client, admin_headers, **common, cash_change=100.0050))
        assert detail["details"]["existing_id"] == first.json()["id"]

    def test_child_rows_do_not_participate(self, client, admin_headers, base):
        # 父记录用不同事件族（merge），避免父记录本身命中目标键；
        # 子记录虽是 split 同键，但 parent_event_id 非空，不应参与防重。
        parent = create_share_change_event(
            base, PORT, FUND, "CN_OTC", event_type="share_merge",
            ex_date=EX, entitlement_date=ENT, status="confirmed", ratio=Decimal("2"),
        )
        create_share_change_event(
            base, PORT, FUND, "CN_OTC", event_type="share_split",
            ex_date=EX, entitlement_date=ENT, status="pending",
            platform_code=PLAT, parent_event_id=parent.id,
        )
        # 子记录不参与：同日基金级拆分可正常创建
        resp = client.post(
            "/api/share-change-events",
            json=_body(event_type="share_split", platform_code=None, ratio=2, div_cash=None),
            headers=admin_headers,
        )
        assert resp.status_code in (200, 201), resp.json()

    def test_allow_duplicate_and_force_cover_together(self, client, admin_headers, base):
        first = client.post(
            "/api/share-change-events", json=_body(), params={"force_cover": "true"},
            headers=admin_headers,
        )
        assert first.status_code in (200, 201), first.json()
        second = client.post(
            "/api/share-change-events",
            json=_body(allow_duplicate=True),
            params={"force_cover": "true"},
            headers=admin_headers,
        )
        assert second.status_code in (200, 201), second.json()
        assert second.json()["id"] != first.json()["id"]
        base.expire_all()
        rows = base.query(ShareChangeEvent).order_by(ShareChangeEvent.id).all()
        assert len(rows) == 2
        assert rows[0].dedupe_key is not None
        assert rows[1].dedupe_key is None
        updated = client.put(
            f"/api/share-change-events/{rows[1].id}",
            json={"notes": "NULL 行不自动补键"},
            headers=admin_headers,
        )
        assert updated.status_code == 200, updated.text
        base.expire_all()
        assert base.get(ShareChangeEvent, rows[1].id).dedupe_key is None

    def test_legacy_payload_without_flag_gets_422_not_500(self, client, admin_headers, base):
        assert _post(client, admin_headers).status_code in (200, 201)
        resp = _post(client, admin_headers)
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "DUPLICATE_SHARE_EVENT"
