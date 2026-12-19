"""台账原子链式收益、纯单段 Dietz 与最后估值日 MWR（#1086）。"""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from tests.factories import (create_portfolio, create_investor, create_platform,
                             create_subscription, create_value_snapshot)
from app.models.ledger_entry import LedgerEntry
from app.models.ledger_flow import LedgerFlow
from app.services import ledger_profit_service as lps, performance_service
from app.utils import business_time


@pytest.fixture
def port(test_db):
    create_investor(test_db, code="INV_PERF")
    create_platform(test_db, code="PLAT_A")
    create_platform(test_db, code="PLAT_B")
    return create_portfolio(test_db, code="P_PERF", kind="ledger",
                            owner_investor_code="INV_PERF", status="active")


def _entry(db, d, mv, platform="PLAT_A", kind="non_cash"):
    row = LedgerEntry(portfolio_code="P_PERF", platform_code=platform, value_date=d,
                      market_value=Decimal(mv), asset_kind=kind)
    db.add(row)
    db.flush()
    return row


def _flow(db, d, direction, amt, platform="PLAT_A"):
    row = LedgerFlow(portfolio_code="P_PERF", platform_code=platform, flow_date=d,
                     direction=direction, amount=Decimal(amt))
    db.add(row)
    db.flush()
    return row


class TestModifiedDietz:
    """单段权重在纯函数验证，不为已退出的窗口口径保留查库函数。"""

    def test_hand_calc_with_flow(self):
        flows = [SimpleNamespace(flow_date=date(2026, 1, 16), direction="inflow", amount=Decimal("100"))]
        rate, reason = lps._dietz_return(date(2026, 1, 1), date(2026, 1, 31),
                                       Decimal("1000"), Decimal("1150"), flows)
        assert rate == Decimal("50") / Decimal("1050")
        assert reason is None

    @pytest.mark.parametrize("emv,expected", [("1200", "0.2"), ("0", "-1")])
    def test_no_flow_and_full_loss(self, emv, expected):
        assert lps._dietz_return(date(2026, 1, 1), date(2026, 1, 31),
                                 Decimal("1000"), Decimal(emv), []) == (Decimal(expected), None)

    @pytest.mark.parametrize("bmv,amount", [("0", "0"), ("100", "200"), ("100", "300")])
    def test_invalid_bmv_or_denominator(self, bmv, amount):
        flows = [SimpleNamespace(flow_date=date(2026, 1, 16), direction="outflow", amount=Decimal(amount))]
        assert lps._dietz_return(date(2026, 1, 1), date(2026, 1, 31),
                                 Decimal(bmv), Decimal("100"), flows) == (None, "invalid_base")

    def test_same_day_net_flows_and_boundaries(self):
        flows = [SimpleNamespace(flow_date=when, direction=direction, amount=Decimal(amount))
                 for when, direction, amount in [
                     (date(2026, 1, 1), "inflow", "9999"),  # start 不属于本段
                     (date(2026, 1, 16), "inflow", "200"),
                     (date(2026, 1, 16), "outflow", "100"),
                     (date(2026, 2, 1), "inflow", "9999"),
                 ]]
        assert lps._dietz_return(date(2026, 1, 1), date(2026, 1, 31),
                                 Decimal("1000"), Decimal("1150"), flows) == (
                                     Decimal("50") / Decimal("1050"), None)


class TestPerformanceKoujingA:
    def test_three_valuations_two_flows_hand_calculation(self, test_db, port, client, admin_headers):
        _entry(test_db, date(2026, 1, 1), "1000")
        _entry(test_db, date(2026, 1, 11), "1210")
        _entry(test_db, date(2026, 1, 21), "1230")
        _flow(test_db, date(2026, 1, 11), "inflow", "100")
        _flow(test_db, date(2026, 1, 21), "outflow", "100")
        perf = lps.compute_ledger_performance(test_db, "P_PERF")
        # (1 + 110/1000) * (1 + 120/1210) - 1；仅最终量化。
        assert perf["twr_chained"] == 22.0083
        assert perf["twr_chained_reason"] is None
        assert perf["as_of_date"] == date(2026, 1, 21)
        assert perf["cash_flow_count"] == 2
        for key in ("twr", "annualized_twr", "initial_nav", "current_nav", "nav_series_consistent",
                    "max_drawdown", "max_drawdown_peak_date", "max_drawdown_trough_date",
                    "annualized_volatility", "return_1m", "return_3m", "return_6m",
                    "return_ytd", "return_1y", "return_3y"):
            assert perf[key] is None
        response = client.get("/api/portfolios/P_PERF/performance", headers=admin_headers)
        assert response.status_code == 200, response.text
        assert response.json()["twr_chained"] == 22.0083
        assert response.json()["as_of_date"] == "2026-01-21"

    def test_staggered_platform_dates_step_forward(self, test_db, port):
        _entry(test_db, date(2026, 1, 1), "1000")
        _entry(test_db, date(2026, 1, 6), "500", "PLAT_B", "cash")
        _flow(test_db, date(2026, 1, 6), "inflow", "500", "PLAT_B")
        _entry(test_db, date(2026, 1, 11), "1100")
        _flow(test_db, date(2026, 1, 11), "inflow", "100")
        _entry(test_db, date(2026, 1, 21), "550", "PLAT_B", "cash")
        perf = lps.compute_ledger_performance(test_db, "P_PERF")
        assert perf["twr_chained"] == 3.125
        assert perf["twr_chained_reason"] is None

    @pytest.mark.parametrize("wrong_platform", [False, True])
    def test_unpaired_history_invalidates_entire_chain(self, test_db, port, wrong_platform):
        _entry(test_db, date(2026, 1, 1), "1000")
        if wrong_platform:
            _entry(test_db, date(2026, 1, 6), "500", "PLAT_B")
        _flow(test_db, date(2026, 1, 6), "inflow", "100")
        _entry(test_db, date(2026, 1, 11), "1200")
        _entry(test_db, date(2026, 1, 21), "1300")
        perf = lps.compute_ledger_performance(test_db, "P_PERF")
        assert perf["twr_chained"] is None
        assert perf["twr_chained_reason"] == "missing_valuation"

    def test_delete_flow_day_valuation_breaks_chain_and_prev(self, test_db, port, client, admin_headers):
        _entry(test_db, date(2026, 1, 1), "1000")
        middle = _entry(test_db, date(2026, 1, 11), "1210")
        _entry(test_db, date(2026, 1, 21), "1300")
        _flow(test_db, date(2026, 1, 11), "inflow", "100")
        assert lps.compute_ledger_performance(test_db, "P_PERF")["twr_chained"] is not None
        response = client.delete(f"/api/portfolios/P_PERF/ledger/entries/{middle.id}", headers=admin_headers)
        assert response.status_code == 200
        assert test_db.query(LedgerFlow).filter_by(portfolio_code="P_PERF").count() == 1
        assert lps.compute_ledger_performance(test_db, "P_PERF")["twr_chained_reason"] == "missing_valuation"
        performance = client.get("/api/portfolios/P_PERF/performance", headers=admin_headers)
        assert performance.status_code == 200, performance.text
        assert performance.json()["twr_chained"] is None
        assert performance.json()["twr_chained_reason"] == "missing_valuation"
        assert performance.json()["as_of_date"] == "2026-01-21"
        rows = client.get("/api/portfolios/P_PERF/ledger/entries", headers=admin_headers).json()
        assert rows[-1]["prev_return"] is None
        assert rows[-1]["prev_return_reason"] == "missing_valuation"
        assert rows[-1]["prev_value_date"] == "2026-01-01"

    def test_initial_flows_do_not_need_valuation_and_sparse_bridge(self, test_db, port):
        _flow(test_db, date(2025, 12, 1), "inflow", "600")
        _flow(test_db, date(2026, 1, 1), "inflow", "400", "PLAT_B")
        _entry(test_db, date(2026, 1, 1), "1000")
        _entry(test_db, date(2026, 12, 31), "1200")
        perf = lps.compute_ledger_performance(test_db, "P_PERF")
        assert perf["twr_chained"] == 20.0
        assert perf["twr_chained_reason"] is None
        assert perf["mwr"] is not None
        assert perf["annualization_reliable"] is True

    def test_intermediate_segments_are_not_rounded(self, test_db, port):
        _entry(test_db, date(2026, 1, 1), "3")
        _entry(test_db, date(2026, 1, 11), "4")
        _entry(test_db, date(2026, 1, 21), "5")
        # 精确连乘 = 5/3 - 1；先将首段 33.3333% 四舍五入会误得 66.6666%。
        assert lps.compute_ledger_performance(test_db, "P_PERF")["twr_chained"] == 66.6667

    def test_same_day_flows_are_combined(self, test_db, port):
        _entry(test_db, date(2026, 1, 1), "1000")
        _entry(test_db, date(2026, 1, 11), "1200")
        _flow(test_db, date(2026, 1, 11), "inflow", "200")
        _flow(test_db, date(2026, 1, 11), "outflow", "100")
        assert lps.compute_ledger_performance(test_db, "P_PERF")["twr_chained"] == 10.0

    def test_invalid_base_breaks_whole_chain(self, test_db, port):
        _entry(test_db, date(2026, 1, 1), "0")
        _entry(test_db, date(2026, 1, 11), "100")
        _entry(test_db, date(2026, 1, 21), "110")
        perf = lps.compute_ledger_performance(test_db, "P_PERF")
        assert perf["twr_chained"] is None
        assert perf["twr_chained_reason"] == "invalid_base"

    @pytest.mark.parametrize("entry_count", [0, 1])
    def test_insufficient_history_and_unvalued_flows(self, test_db, port, entry_count):
        _flow(test_db, date(2025, 1, 1), "inflow", "1000")
        if entry_count:
            _entry(test_db, date(2026, 1, 1), "1000")
        perf = lps.compute_ledger_performance(test_db, "P_PERF")
        assert perf["twr_chained"] is None
        assert perf["twr_chained_reason"] == "insufficient_history"
        assert perf["cash_flow_count"] == entry_count
        if not entry_count:
            assert perf["mwr"] is None
            assert perf["as_of_date"] is None
            assert perf["holding_days"] is None

    def test_draft_empty(self, test_db):
        create_investor(test_db, code="INV_PERFD")
        create_portfolio(test_db, code="P_PERF_D", kind="ledger",
                         owner_investor_code="INV_PERFD", status="draft")
        perf = lps.compute_ledger_performance(test_db, "P_PERF_D")
        assert perf["mwr"] is None
        assert perf["as_of_date"] is None
        assert perf["twr_chained_reason"] == "insufficient_history"

    def test_mwr_uses_last_valuation_not_today_and_excludes_later_flows(self, test_db, port, monkeypatch):
        start, end = date(2025, 1, 1), date(2026, 1, 1)
        _entry(test_db, start, "1000")
        _entry(test_db, end, "1100")
        _flow(test_db, start, "inflow", "1000")
        _flow(test_db, date(2026, 1, 2), "inflow", "999999")
        captured = []
        solve = performance_service._xirr

        def capture(flows):
            captured.append(list(flows))
            return solve(flows)

        monkeypatch.setattr(performance_service, "_xirr", capture)
        results = []
        for today in [datetime(2025, 6, 1, tzinfo=timezone.utc), datetime(2030, 6, 1, tzinfo=timezone.utc)]:
            monkeypatch.setattr(business_time, "_utcnow", lambda: today)
            results.append(lps.compute_ledger_performance(test_db, "P_PERF"))
        assert results[0] == results[1]
        assert captured == [[(start, -1000.0), (end, 1100.0)]] * 2
        assert results[0]["mwr"] == pytest.approx(10.0, abs=0.001)
        assert results[0]["cash_flow_count"] == 1
        assert results[0]["as_of_date"] == end

    def test_nav_performance_numbers_unchanged_new_fields_default_null(self, test_db, port, client, admin_headers):
        create_portfolio(test_db, code="PERF_NAV_UNCHANGED", status="active")
        create_subscription(test_db, "PERF_NAV_UNCHANGED", "INV_PERF", amount=1000,
                            sub_type="subscribe", confirm_date=date(2025, 1, 1),
                            apply_date=date(2025, 1, 1), status="confirmed", platform_code="PLAT_A")
        create_value_snapshot(test_db, "PERF_NAV_UNCHANGED", date(2025, 1, 1), 1000, 1000, 1)
        create_value_snapshot(test_db, "PERF_NAV_UNCHANGED", date(2026, 1, 1), 1200, 1000, 1.2)
        response = client.get("/api/portfolios/PERF_NAV_UNCHANGED/performance", headers=admin_headers)
        assert response.status_code == 200, response.text
        perf = response.json()
        assert perf["twr"] == perf["twr_chained"] == perf["annualized_twr"] == 20.0
        assert perf["mwr"] == 20.0
        assert perf["initial_nav"] == 1.0
        assert perf["current_nav"] == 1.2
        assert perf["holding_days"] == 365
        assert perf["as_of_date"] is None
        assert perf["twr_chained_reason"] is None

    def test_performance_query_count_constant(self, test_db, port):
        statements = []
        engine = test_db.get_bind()

        def capture(_conn, _cursor, statement, *_args):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)

        def count():
            statements.clear()
            event.listen(engine, "before_cursor_execute", capture)
            try:
                lps.compute_ledger_performance(test_db, "P_PERF")
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            return len(statements)

        _entry(test_db, date(2026, 1, 1), "1000")
        _entry(test_db, date(2026, 1, 2), "1010")
        assert count() == 3
        for day in range(3, 25):
            _entry(test_db, date(2026, 1, day), "1100")
        assert count() == 3
