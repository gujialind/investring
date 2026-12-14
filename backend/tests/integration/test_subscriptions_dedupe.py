# ============ 集成测试：申赎自然键防重（#994 Phase A） ============
# 覆盖同键重复/取消后重建/confirmed 拒绝/不同维度放行/量化一致/allow_duplicate/
# 全额赎回重试先撞可用份额校验的边界。
# 无迁移：防重只在服务层查询，唯一索引留给 Phase B（#997）。

from datetime import date

from tests.factories import (
    create_investor,
    create_investor_holding,
    create_portfolio,
    create_subscription,
    create_value_snapshot,
    ensure_trading_day,
)
from app.models.subscription import Subscription


def _base(db, code: str, investor: str = "DEDUPE_I1"):
    create_portfolio(db, code=code, status="active")
    create_investor(db, code=investor)
    ensure_trading_day(db, date(2025, 9, 1), is_open=True)
    ensure_trading_day(db, date(2025, 9, 2), is_open=True)
    ensure_trading_day(db, date(2025, 9, 3), is_open=True)
    return code, investor


def _post_subscribe(client, headers, code: str, investor: str, amount=1000.0, **overrides):
    payload = {
        "portfolio_code": code,
        "investor_code": investor,
        "sub_type": "subscribe",
        "amount": amount,
        "apply_date": "2025-09-01",
        "platform_code": "MYCF",
    }
    payload.update(overrides)
    return client.post("/api/subscriptions", json=payload, headers=headers)


def _post_redeem(client, headers, code: str, investor: str, shares=100.0, **overrides):
    payload = {
        "portfolio_code": code,
        "investor_code": investor,
        "sub_type": "redeem",
        "shares": shares,
        "apply_date": "2025-09-01",
        "platform_code": "MYCF",
    }
    payload.update(overrides)
    return client.post("/api/subscriptions", json=payload, headers=headers)


class TestSubscriptionDedupe:
    def test_same_key_rejected_with_existing_id(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P1")

        first = _post_subscribe(client, admin_headers, code, investor)
        assert first.status_code in (200, 201), first.json()
        first_id = first.json()["id"]

        second = _post_subscribe(client, admin_headers, code, investor)
        assert second.status_code == 422
        detail = second.json()["detail"]
        assert detail["error"] == "DUPLICATE_SUBSCRIPTION"
        assert detail["details"]["existing_id"] == first_id
        assert detail["details"]["existing_status"] == "pending"
        assert detail["details"]["amount"] == 1000.0
        assert detail["details"]["shares"] is None
        # 未落第二笔
        assert (
            test_db.query(Subscription)
            .filter(Subscription.portfolio_code == code)
            .count()
            == 1
        )

    def test_cancelled_does_not_block(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P2")

        first = _post_subscribe(client, admin_headers, code, investor)
        assert first.status_code in (200, 201), first.json()
        sub_id = first.json()["id"]
        cancelled = client.post(f"/api/subscriptions/{sub_id}/cancel", headers=admin_headers)
        assert cancelled.status_code == 200

        second = _post_subscribe(client, admin_headers, code, investor)
        assert second.status_code in (200, 201), second.json()
        assert second.json()["id"] != sub_id

    def test_confirmed_still_blocks(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P3")
        existing = create_subscription(
            test_db, code, investor, sub_type="subscribe", amount=1000.0,
            apply_date=date(2025, 9, 1), status="confirmed",
        )

        resp = _post_subscribe(client, admin_headers, code, investor)
        assert resp.status_code == 422
        assert resp.json()["detail"]["details"]["existing_id"] == existing.id

    def test_dimension_differences_do_not_collide(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P4")
        assert create_portfolio(test_db, code="DEDUPE_P4_OTHER", status="active")
        create_investor(test_db, code="DEDUPE_I_OTHER")

        first = _post_subscribe(client, admin_headers, code, investor, amount=1000)
        assert first.status_code in (200, 201), first.json()

        # 不同金额/平台/投资人/申请日分别放行
        assert _post_subscribe(client, admin_headers, code, investor, amount=1000.01).status_code in (200, 201)
        assert _post_subscribe(
            client, admin_headers, code, investor, amount=1000, platform_code="HBZQ"
        ).status_code in (200, 201)
        assert _post_subscribe(
            client, admin_headers, "DEDUPE_P4_OTHER", "DEDUPE_I_OTHER", amount=1000
        ).status_code in (200, 201)
        assert _post_subscribe(
            client, admin_headers, code, investor, amount=1000, apply_date="2025-09-02"
        ).status_code in (200, 201)

    def test_subscribe_and_redeem_same_number_do_not_collide(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P5")
        create_value_snapshot(
            test_db, code, date(2025, 8, 29), total_value=10000, total_shares=10000, unit_price=1.0
        )
        create_investor_holding(test_db, code, investor, date(2025, 8, 29), shares=10000)

        assert _post_subscribe(client, admin_headers, code, investor, amount=100).status_code in (200, 201)
        assert _post_redeem(client, admin_headers, code, investor, shares=100).status_code in (200, 201)

    def test_amount_quantization_matches(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P6")

        assert _post_subscribe(client, admin_headers, code, investor, amount=1000).status_code in (200, 201)
        # 1000.001 量化到分后仍是 1000.00，视为同键
        second = _post_subscribe(client, admin_headers, code, investor, amount=1000.001)
        assert second.status_code == 422
        assert second.json()["detail"]["error"] == "DUPLICATE_SUBSCRIPTION"

    def test_redeem_shares_duplicate_and_quantization(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P7")
        create_value_snapshot(
            test_db, code, date(2025, 8, 29), total_value=10000, total_shares=10000, unit_price=1.0
        )
        create_investor_holding(test_db, code, investor, date(2025, 8, 29), shares=10000)

        first = _post_redeem(client, admin_headers, code, investor, shares=100)
        assert first.status_code in (200, 201), first.json()
        second = _post_redeem(client, admin_headers, code, investor, shares="100.00")
        assert second.status_code == 422
        assert second.json()["detail"]["details"]["shares"] == 100.0
        assert second.json()["detail"]["details"]["amount"] is None

    def test_allow_duplicate_creates_second_row(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P8")

        first = _post_subscribe(client, admin_headers, code, investor)
        assert first.status_code in (200, 201), first.json()
        second = _post_subscribe(client, admin_headers, code, investor, allow_duplicate=True)
        assert second.status_code in (200, 201), second.json()
        assert second.json()["id"] != first.json()["id"]
        test_db.expire_all()
        rows = test_db.query(Subscription).order_by(Subscription.id).all()
        assert rows[0].dedupe_key is not None
        assert rows[1].dedupe_key is None

        # 放行/历史 NULL 行不因 PUT 被自动升级为托管 key。
        updated = client.put(
            f"/api/subscriptions/{rows[1].id}",
            json={"amount": 1000},
            headers=admin_headers,
        )
        assert updated.status_code == 200, updated.text
        test_db.expire_all()
        assert test_db.get(Subscription, rows[1].id).dedupe_key is None

    def test_legacy_payload_without_flag_gets_422_not_500(self, client, admin_headers, test_db):
        code, investor = _base(test_db, "DEDUPE_P9")
        assert _post_subscribe(client, admin_headers, code, investor).status_code in (200, 201)
        resp = _post_subscribe(client, admin_headers, code, investor)
        assert resp.status_code == 422
        assert "allow_duplicate" in resp.json()["detail"]["message"]

    def test_full_redeem_retry_hits_insufficient_shares_before_dedupe(
        self, client, admin_headers, test_db
    ):
        """边界（#994 评审 S1）：可用份额校验先于防重。

        全额赎回首次 pending 已占用全部可用份额，同键重试先撞 INSUFFICIENT_SHARES
        而非 DUPLICATE_SUBSCRIPTION；allow_duplicate 也不绕过真实可用份额上限。
        详细 SPEC §4 明确「可用份额校验在查重之前」，此用例钉住该口径。
        """
        code, investor = _base(test_db, "DEDUPE_P10")
        create_value_snapshot(
            test_db, code, date(2025, 8, 29),
            total_value=10000, total_shares=100, unit_price=100.0,
        )
        create_investor_holding(test_db, code, investor, date(2025, 8, 29), shares=100)

        first = _post_redeem(client, admin_headers, code, investor, shares=100)
        assert first.status_code in (200, 201), first.json()

        second = _post_redeem(client, admin_headers, code, investor, shares=100)
        assert second.status_code == 422
        assert second.json()["detail"]["error"] == "INSUFFICIENT_SHARES"

        retried = _post_redeem(
            client, admin_headers, code, investor, shares=100, allow_duplicate=True
        )
        assert retried.status_code == 422
        assert retried.json()["detail"]["error"] == "INSUFFICIENT_SHARES"
