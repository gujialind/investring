"""现金转移自然键防重集成测试（#996 Phase A）。

键 = 组合 + 有序转出/转入平台 + 转移日 + 量化到分的金额；cross_day/notes 不参与。
只有同组双腿都 cancelled 才放行；Phase A 不解决并发竞态（#997）。
"""
from decimal import Decimal

from app.models import AuditLog, Trade
from tests.factories import create_platform
from tests.integration.cash_transfer_helpers import (
    INITIAL_CASH,
    PLAT_A,
    PLAT_B,
    T,
    T1,
    cash_transfer_group_legs,
    create_cash_transfer_via_api,
    ensure_cash_transfer_trading_days,
    setup_cash_transfer_portfolio,
)


def _setup(db, code):
    ensure_cash_transfer_trading_days(db)
    setup_cash_transfer_portfolio(db, code)


def _assert_duplicate(resp, first, *, sell_status="confirmed", buy_status="confirmed"):
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["error"] == "DUPLICATE_CASH_TRANSFER"
    details = detail["details"]
    assert details["existing_transfer_group"] == first["transfer_group"]
    assert details["existing_id"] == first["sell_trade_id"]
    assert details["existing_status"] == sell_status
    assert details["existing_sell_status"] == sell_status
    assert details["existing_buy_status"] == buy_status
    assert details["from_platform"] == PLAT_A
    assert details["to_platform"] == PLAT_B
    assert details["transfer_date"] == T.isoformat()
    assert details["amount"] == first["amount"]
    return details


def _transfer_count(db, code):
    return (
        db.query(Trade)
        .filter(
            Trade.portfolio_code == code,
            Trade.product_code == "CASH",
            Trade.transfer_group.isnot(None),
        )
        .count()
    )


class TestCashTransferDedupe:
    def test_same_key_returns_structured_duplicate_and_zero_writes(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A1"
        _setup(test_db, code)
        first_resp = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        assert first_resp.status_code == 200, first_resp.text
        first = first_resp.json()
        before_trades = _transfer_count(test_db, code)
        before_audits = test_db.query(AuditLog).filter_by(
            resource_type="cash_transfer", action="create"
        ).count()

        second = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        _assert_duplicate(second, first)

        test_db.expire_all()
        assert _transfer_count(test_db, code) == before_trades
        assert test_db.query(AuditLog).filter_by(
            resource_type="cash_transfer", action="create"
        ).count() == before_audits

    def test_duplicate_check_precedes_insufficient_cash_but_allow_does_not_bypass_it(
        self, client, admin_headers, test_db
    ):
        code = "CTD_ORDER"
        _setup(test_db, code)
        # 全额当天转出后，A 的可用现金为 0；同键重试若先验资会得到 INSUFFICIENT_CASH。
        first_resp = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=INITIAL_CASH
        )
        assert first_resp.status_code == 200, first_resp.text
        first = first_resp.json()

        retry = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=INITIAL_CASH
        )
        _assert_duplicate(retry, first)

        forced = create_cash_transfer_via_api(
            client,
            admin_headers,
            code,
            False,
            amount=INITIAL_CASH,
            allow_duplicate=True,
        )
        assert forced.status_code == 422, forced.text
        assert forced.json()["detail"]["error"] == "INSUFFICIENT_CASH"

    def test_both_legs_cancelled_allows_recreate(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A2"
        _setup(test_db, code)
        first = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        ).json()
        cancelled = client.post(
            f"/api/portfolios/{code}/cash-transfer/{first['transfer_group']}/cancel",
            headers=admin_headers,
        )
        assert cancelled.status_code == 200, cancelled.text

        second = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        assert second.status_code == 200, second.text
        assert second.json()["transfer_group"] != first["transfer_group"]

    def test_one_cancelled_leg_does_not_release_active_group(
        self, client, admin_headers, test_db
    ):
        code = "CTD_HALF"
        _setup(test_db, code)
        first = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        ).json()
        test_db.expire_all()
        legs = cash_transfer_group_legs(test_db, first["transfer_group"])
        # 接口拒绝这种混合状态；直接构造异常历史数据验证查重不会漏掉活跃 buy。
        legs["sell"].status = "cancelled"
        test_db.flush()

        retry = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        _assert_duplicate(
            retry, first, sell_status="cancelled", buy_status="confirmed"
        )

    def test_cross_day_partial_group_blocks_and_flag_is_not_part_of_key(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A3A6"
        _setup(test_db, code)
        first = create_cash_transfer_via_api(
            client, admin_headers, code, True, amount=1000
        ).json()

        # 重试改成即时到账仍命中；details.cross_day 描述已有组，而非本次表单。
        retry = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        details = _assert_duplicate(
            retry, first, sell_status="confirmed", buy_status="pending"
        )
        assert details["cross_day"] is True

    def test_same_day_and_cross_day_collide_in_both_directions(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A6B"
        _setup(test_db, code)
        first = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        ).json()
        retry = create_cash_transfer_via_api(
            client, admin_headers, code, True, amount=1000
        )
        assert _assert_duplicate(retry, first)["cross_day"] is False

        cancelled = client.post(
            f"/api/portfolios/{code}/cash-transfer/{first['transfer_group']}/cancel",
            headers=admin_headers,
        )
        assert cancelled.status_code == 200, cancelled.text
        cross_day = create_cash_transfer_via_api(
            client, admin_headers, code, True, amount=1000
        )
        assert cross_day.status_code == 200, cross_day.text
        retry = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        details = _assert_duplicate(
            retry, cross_day.json(), sell_status="confirmed", buy_status="pending"
        )
        assert details["cross_day"] is True

    def test_reverse_and_dimension_differences_do_not_collide(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A4A5"
        _setup(test_db, code)
        create_platform(test_db, code="CTD_PLAT_C")

        first = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        assert first.status_code == 200, first.text

        # 反向：B 已有同额 confirmed 买入，可作为转出资金。
        reverse = create_cash_transfer_via_api(
            client,
            admin_headers,
            code,
            False,
            amount=1000,
            from_platform=PLAT_B,
            to_platform=PLAT_A,
        )
        assert reverse.status_code == 200, reverse.text

        different_target = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000,
            to_platform="CTD_PLAT_C",
        )
        assert different_target.status_code == 200, different_target.text

        different_amount = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000.01
        )
        assert different_amount.status_code == 200, different_amount.text

        different_date = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000, transfer_date=T1
        )
        assert different_date.status_code == 200, different_date.text

    def test_amount_is_quantized_to_cents(self, client, admin_headers, test_db):
        code = "CTD_PREC"
        _setup(test_db, code)
        first = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        ).json()
        retry = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000.001
        )
        details = _assert_duplicate(retry, first)
        assert details["amount"] == 1000.0

    def test_allow_duplicate_creates_distinct_groups_and_correct_legs(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A7"
        _setup(test_db, code)
        first = create_cash_transfer_via_api(
            client, admin_headers, code, True, amount=1000
        ).json()
        second_resp = create_cash_transfer_via_api(
            client,
            admin_headers,
            code,
            True,
            amount=1000,
            allow_duplicate=True,
        )
        assert second_resp.status_code == 200, second_resp.text
        second = second_resp.json()
        assert second["transfer_group"] != first["transfer_group"]

        test_db.expire_all()
        for created in (first, second):
            legs = cash_transfer_group_legs(test_db, created["transfer_group"])
            assert legs["sell"].platform_code == PLAT_A
            assert legs["buy"].platform_code == PLAT_B
            assert quantized(legs["sell"].amount) == Decimal("1000.00")
            assert quantized(legs["buy"].amount) == Decimal("1000.00")
            assert legs["sell"].status == "confirmed"
            assert legs["buy"].status == "pending"

    def test_legacy_payload_defaults_to_duplicate_guard(
        self, client, admin_headers, test_db
    ):
        code = "CTD_A10"
        _setup(test_db, code)
        assert create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        ).status_code == 200
        resp = create_cash_transfer_via_api(
            client, admin_headers, code, False, amount=1000
        )
        assert resp.status_code == 422
        detail = resp.json()["detail"]
        assert detail["error"] == "DUPLICATE_CASH_TRANSFER"
        assert "allow_duplicate=true" in detail["message"]


def quantized(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))
