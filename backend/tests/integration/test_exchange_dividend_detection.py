"""#1066：CN_EXCHANGE（场内）现金分红检测 × 确认预览/快照闸门集成验证。"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from app.models.dividend_method_config import DividendMethodConfig
from app.models.share_change_event import ShareChangeEvent
from app.services.reinvest_receivable import list_cash_dividend_in_transit
from app.services.share_change_event_service import (
    compute_share_change_event_preview, confirm_share_change_event,
)
from app.services.snapshot_service import _check_share_change_events
from app.services.task_runner import _detect_dividends
from tests.factories import (
    create_platform, create_portfolio, create_position_snapshot, create_product,
)

RECORD = date(2026, 12, 8)
EX = date(2026, 12, 9)
PAY = date(2026, 12, 14)
ANNOUNCEMENT = {
    "record_date": "20261208", "ex_date": "20261209",
    "div_cash": 0.012, "div_proc": "实施", "pay_date": "20261214",
}


def _setup(db, *, code="563020.SH", port="PF1066", plat="PL1066"):
    create_portfolio(db, code=port, status="active")
    create_platform(db, code=plat)
    product = create_product(
        db, code=code, market="CN_EXCHANGE", product_type="ETF", confirm_days=0,
    )
    product.data_source = "tushare"
    create_position_snapshot(
        db, port, code, "CN_EXCHANGE", snapshot_date=RECORD, platform_code=plat,
        shares=1000, unit_price=2.0, cost_price=2.0, market_value=2000,
    )
    db.commit()
    return product


def test_exchange_cash_dividend_gate_in_transit_and_preview_amount(test_db):
    product = _setup(test_db)
    with patch("app.services.tushare_client.get_fund_div", return_value=[ANNOUNCEMENT]):
        detected, skipped, degraded, fetch_failed = _detect_dividends(test_db, [product])
    assert (detected, skipped, degraded, fetch_failed) == (1, [], [], [])
    event = test_db.query(ShareChangeEvent).filter_by(product_code="563020.SH").one()
    assert (event.event_type, event.status) == ("cash_dividend", "pending")

    # ex_date <= D < pay_date：pending cash_dividend 由现金在途补足，不阻断快照
    assert _check_share_change_events(test_db, "PF1066", EX)["status"] == "passed"
    assert _check_share_change_events(test_db, "PF1066", date(2026, 12, 13))["status"] == "passed"
    assert [row.amount for row in list_cash_dividend_in_transit(test_db, "PF1066", EX)] == [
        Decimal("12.00")
    ]
    # 到账日仍 pending 则阻断快照
    assert _check_share_change_events(test_db, "PF1066", PAY)["status"] == "failed"
    # 确认预览金额 = 权益份额 × div_cash（1000 × 0.012）
    preview = compute_share_change_event_preview(test_db, event)
    assert preview["cash_change"] == Decimal("12.00")
    assert preview["entitlement_shares"] == Decimal("1000.00")


def test_exchange_missing_pay_date_fallback_blocks_from_ex_date(test_db):
    product = _setup(test_db, code="161017.SZ", port="PF1066B", plat="PL1066B")
    announcement = {**ANNOUNCEMENT, "pay_date": None}
    with patch("app.services.tushare_client.get_fund_div", return_value=[announcement]):
        detected, skipped, degraded, fetch_failed = _detect_dividends(test_db, [product])
    assert (detected, skipped, fetch_failed) == (1, [], [])
    assert degraded[0]["reason"] == "pay_date_missing"
    event = test_db.query(ShareChangeEvent).filter_by(product_code="161017.SZ").one()
    assert event.event_type == "dividend_pending"
    # 非同日 dividend_pending：自除息日起阻断快照
    assert _check_share_change_events(test_db, "PF1066B", EX)["status"] == "failed"


def test_same_code_dual_market_events_preview_and_confirm_scope_market(test_db):
    """#1125 L2 Blocker 1：同组合/同平台/同 code/同除息日的 CN_EXCHANGE 与 CN_OTC
    双市场持仓各建一条事件（existing 去重含 market）；预览/确认只取 event.market
    的权益份额（1000 → 12.00 / 500 → 6.00）；重复检测幂等不重复建。"""
    port, plat, code = "PFDUAL", "PLDUAL", "DUAL461.SZ"
    create_portfolio(test_db, code=port, status="active")
    create_platform(test_db, code=plat)
    ex_product = create_product(
        test_db, code=code, market="CN_EXCHANGE", product_type="LOF", confirm_days=0,
    )
    ex_product.data_source = "tushare"
    otc_product = create_product(
        test_db, code=code, market="CN_OTC", product_type="LOF", confirm_days=0,
    )
    otc_product.data_source = "tushare"
    create_position_snapshot(
        test_db, port, code, "CN_EXCHANGE", snapshot_date=RECORD, platform_code=plat,
        shares=1000, unit_price=2.0, cost_price=2.0, market_value=2000,
    )
    create_position_snapshot(
        test_db, port, code, "CN_OTC", snapshot_date=RECORD, platform_code=plat,
        shares=500, unit_price=2.0, cost_price=2.0, market_value=1000,
    )
    test_db.add(DividendMethodConfig(
        portfolio_code=port, product_code=code, market="CN_OTC", platform_code=plat,
        dividend_method="cash_dividend", effective_from=RECORD, source="explicit",
    ))
    test_db.commit()

    with patch("app.services.tushare_client.get_fund_div", return_value=[ANNOUNCEMENT]):
        detected, skipped, degraded, fetch_failed = _detect_dividends(
            test_db, [ex_product, otc_product],
        )
    assert (detected, skipped, degraded, fetch_failed) == (2, [], [], [])
    events = test_db.query(ShareChangeEvent).filter_by(portfolio_code=port).all()
    by_market = {e.market: e for e in events}
    assert set(by_market) == {"CN_EXCHANGE", "CN_OTC"}
    assert all(e.event_type == "cash_dividend" for e in events)

    previews = {
        market: compute_share_change_event_preview(test_db, event)
        for market, event in by_market.items()
    }
    assert previews["CN_EXCHANGE"]["entitlement_shares"] == Decimal("1000.00")
    assert previews["CN_EXCHANGE"]["cash_change"] == Decimal("12.00")
    assert previews["CN_OTC"]["entitlement_shares"] == Decimal("500.00")
    assert previews["CN_OTC"]["cash_change"] == Decimal("6.00")

    for event in by_market.values():
        confirm_share_change_event(test_db, event)
    assert by_market["CN_EXCHANGE"].status == "confirmed"
    assert by_market["CN_EXCHANGE"].entitlement_shares == Decimal("1000.00")
    assert by_market["CN_EXCHANGE"].cash_change == Decimal("12.00")
    assert by_market["CN_OTC"].status == "confirmed"
    assert by_market["CN_OTC"].entitlement_shares == Decimal("500.00")
    assert by_market["CN_OTC"].cash_change == Decimal("6.00")
    test_db.commit()

    with patch("app.services.tushare_client.get_fund_div", return_value=[ANNOUNCEMENT]):
        detected_again, *_ = _detect_dividends(test_db, [ex_product, otc_product])
    assert detected_again == 0
    assert test_db.query(ShareChangeEvent).filter_by(portfolio_code=port).count() == 2
