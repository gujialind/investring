import re
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import TextClause

from app.constants.return_periods import HOLDING_RETURN_KEYS
from app.models import PriceRecord, Product
from app.services import market_data_service
from app.services.market_data_service import (
    _nav_records,
    get_nav_analysis,
    get_product_market_summaries,
    get_product_market_summaries_aggregated,
)


_FIELDS = ("m3", "y1", "y3")


def _product(db, code="AGG_TEST", market="CN_OTC", product_type="OEF"):
    product = Product(code=code, market=market, name=code, product_type=product_type)
    db.add(product)
    db.flush()
    return product


def _prices(db, product, rows):
    db.add_all([
        PriceRecord(
            product_code=product.code,
            market=product.market,
            price_date=day,
            unit_price=Decimal(str(unit)),
            accumulated_nav=Decimal(str(accumulated)) if accumulated is not None else None,
            source="test",
        )
        for day, unit, accumulated in rows
    ])
    db.flush()


def _legacy(db, products):
    return get_product_market_summaries(db, products)


def _aggregated(db, products):
    return get_product_market_summaries_aggregated(db, products)


def _assert_matches_legacy(db, product):
    old = _legacy(db, [product])[(product.code, product.market)]
    new = _aggregated(db, [product])[(product.code, product.market)]
    assert new == old
    return new


def _assert_matches_detail(db, product, summary):
    detail = get_nav_analysis(db, product.code, product.market, "1y")
    assert summary["interval_returns"] == {
        field: detail["interval_returns"][field] for field in _FIELDS
    }
    expected_basis = detail["nav_basis"]
    if expected_basis == "unit" and product.market == "CN_EXCHANGE":
        expected_basis = "price"
    assert summary["return_basis"] == expected_basis
    assert summary["return_as_of"] == detail["curve"][-1]["date"]


class _ExecuteRecorder:
    def __init__(self):
        self.statements = []
        self.returned_rows = []

    def reset(self):
        self.statements = []
        self.returned_rows = []

    def install(self, monkeypatch, db):
        original = db.execute

        def wrapped(statement, *args, **kwargs):
            result = original(statement, *args, **kwargs)
            sql = str(statement)
            # MySQL 顶层 UNION ALL 的带 ORDER BY/LIMIT 分支以 `(SELECT` 开头；
            # 剥掉前导括号后再判 SELECT，避免 S2/S3 逃出统计使守卫恒真。
            normalized = sql.lstrip()
            while normalized.startswith("("):
                normalized = normalized[1:].lstrip()
            if (
                isinstance(statement, TextClause)
                and "price_record" in sql.lower()
                and normalized.upper().startswith("SELECT")
            ):
                rows = result.all()
                self.statements.append(sql)
                self.returned_rows.append(len(rows))

                class _Replay:
                    def all(self_inner):
                        return rows

                return _Replay()
            return result

        monkeypatch.setattr(db, "execute", wrapped)


@pytest.mark.parametrize("market", ["CN_OTC", "CN_EXCHANGE", "HK_MUTUAL"])
@pytest.mark.parametrize("accumulated", [True, False])
def test_full_windows_match_legacy_and_detail(test_db, market, accumulated):
    product = _product(test_db, market=market)
    rows = [
        (date(2022, 11, 30), "9", "2"),
        (date(2022, 12, 1), "1.1", "2.5"),
        (date(2024, 12, 1), "2", "3"),
        (date(2025, 9, 1), "2.2", "4"),
        (date(2025, 9, 2), "2.4", "5"),
        (date(2025, 12, 1), "3", "6"),
    ]
    _prices(test_db, product, [
        (day, unit, acc if accumulated else None) for day, unit, acc in reversed(rows)
    ])

    summary = _assert_matches_legacy(test_db, product)
    value_basis = "price" if market == "CN_EXCHANGE" else "unit"
    assert summary == {
        "latest_value": 3.0,
        "latest_value_date": date(2025, 12, 1),
        "value_basis": value_basis,
        "interval_returns": (
            {"m3": 20.0, "y1": 100.0, "y3": 140.0} if accumulated
            else {"m3": 25.0, "y1": 50.0, "y3": 172.7273}
        ),
        "return_reasons": dict.fromkeys(_FIELDS),
        "return_basis": "accumulated" if accumulated else value_basis,
        "return_as_of": date(2025, 12, 1),
    }
    _assert_matches_detail(test_db, product, summary)


def test_reuses_original_nav_interval_return_and_sparse_sorted_sequence(
    test_db, monkeypatch
):
    product = _product(test_db)
    _prices(test_db, product, [
        (date(2022, 1, 1), "1", "2"),
        (date(2022, 12, 1), "1.5", "3"),
        (date(2024, 12, 2), "2", "4"),
        (date(2025, 9, 2), "2.2", "5"),
        (date(2025, 12, 1), "2.5", "6"),
    ])
    expected = _legacy(test_db, [product])[(product.code, product.market)]
    calls = []
    original = market_data_service._nav_interval_return

    def spy(records, start, *, column, clip_to_first=False):
        calls.append({
            "dates": [row.price_date for row in records],
            "start": start,
            "column": column,
            "clip_to_first": clip_to_first,
        })
        return original(records, start, column=column, clip_to_first=clip_to_first)

    monkeypatch.setattr(market_data_service, "_nav_interval_return", spy)
    summary = _aggregated(test_db, [product])[(product.code, product.market)]

    assert summary == expected
    assert len(calls) == 3
    for call in calls:
        assert call["column"] == "accumulated_nav"
        assert call["clip_to_first"] is False
        assert call["dates"] == [
            date(2022, 1, 1),
            date(2022, 12, 1),
            date(2024, 12, 2),
            date(2025, 9, 2),
            date(2025, 12, 1),
        ]


@pytest.mark.parametrize("rows, expected_reason", [
    ([(date(2025, 12, 1), "1", "2")], "history_insufficient"),
    (
        [(date(2020, 1, 1), "1", "2"), (date(2020, 6, 1), "2", "3")],
        "history_insufficient",
    ),
    (
        [(date(2020, 1, 1), "1", "2"), (date(2025, 12, 1), "2", "3")],
        "history_insufficient",
    ),
])
def test_history_insufficient_forms_match_legacy(test_db, rows, expected_reason):
    product = _product(test_db)
    _prices(test_db, product, rows)

    summary = _assert_matches_legacy(test_db, product)
    assert summary["interval_returns"] == dict.fromkeys(_FIELDS)
    assert summary["return_reasons"] == dict.fromkeys(_FIELDS, expected_reason)
    _assert_matches_detail(test_db, product, summary)


@pytest.mark.parametrize("base", ["0", "-1"])
@pytest.mark.parametrize("accumulated", [True, False])
def test_nonpositive_base_and_priority_match_legacy(test_db, base, accumulated):
    product = _product(test_db)
    days = [date(2022, 12, 1), date(2024, 12, 1), date(2025, 9, 2)]
    rows = [
        (day, "1" if accumulated else base, base if accumulated else None)
        for day in days
    ] + [(date(2025, 12, 1), "2", "2" if accumulated else None)]
    _prices(test_db, product, rows)

    summary = _assert_matches_legacy(test_db, product)
    assert summary["interval_returns"] == dict.fromkeys(_FIELDS)
    assert summary["return_reasons"] == dict.fromkeys(_FIELDS, "invalid_base")
    _assert_matches_detail(test_db, product, summary)

    short = _product(test_db, code="AGG_SHORT_BASE")
    _prices(test_db, short, [(date(2025, 12, 1), "0", None)])
    short_summary = _assert_matches_legacy(test_db, short)
    assert short_summary["return_reasons"] == dict.fromkeys(
        _FIELDS, "history_insufficient"
    )


@pytest.mark.parametrize("first_day, expected, reason", [
    (date(2021, 2, 28), 100.0, None),
    (date(2021, 3, 1), None, "history_insufficient"),
])
def test_zero_return_and_leap_day_boundaries_match_legacy(
    test_db, first_day, expected, reason
):
    flat = _product(test_db, code="AGG_FLAT")
    _prices(test_db, flat, [
        (date(2022, 12, 1), "2", None),
        (date(2024, 12, 1), "2", None),
        (date(2025, 9, 2), "2", None),
        (date(2025, 12, 1), "2", None),
    ])
    flat_summary = _assert_matches_legacy(test_db, flat)
    assert flat_summary["interval_returns"] == dict.fromkeys(_FIELDS, 0.0)
    assert flat_summary["return_reasons"] == dict.fromkeys(_FIELDS)

    leap = _product(test_db, code="AGG_LEAP")
    _prices(test_db, leap, [
        (first_day, "1", "2"),
        (date(2023, 2, 28), "1.5", "3"),
        (date(2024, 2, 29), "2", "4"),
    ])
    leap_summary = _assert_matches_legacy(test_db, leap)
    assert leap_summary["interval_returns"]["y3"] == expected
    assert leap_summary["return_reasons"]["y3"] == reason
    assert leap_summary["interval_returns"]["y1"] == 33.3333
    _assert_matches_detail(test_db, leap, leap_summary)


def test_overlapping_window_bases_dedupe_and_separated_bases_differ(test_db, monkeypatch):
    overlapped = _product(test_db, code="AGG_OVERLAP")
    _prices(test_db, overlapped, [
        (date(2020, 1, 1), "1", "2"),
        (date(2025, 10, 1), "3", "4"),
        (date(2025, 12, 1), "5", "6"),
    ])
    expected = _legacy(test_db, [overlapped])[(overlapped.code, overlapped.market)]
    calls = []
    original = market_data_service._nav_interval_return

    def spy(records, start, *, column, clip_to_first=False):
        calls.append([row.price_date for row in records])
        return original(records, start, column=column, clip_to_first=clip_to_first)

    monkeypatch.setattr(market_data_service, "_nav_interval_return", spy)
    summary = _aggregated(test_db, [overlapped])[(overlapped.code, overlapped.market)]
    assert summary == expected
    assert calls == [[date(2020, 1, 1), date(2025, 10, 1), date(2025, 12, 1)]] * 3
    assert summary["interval_returns"] == {"m3": 50.0, "y1": 50.0, "y3": 50.0}

    separated = _product(test_db, code="AGG_SEPARATED")
    _prices(test_db, separated, [
        (date(2020, 1, 1), "1", "2"),
        (date(2022, 12, 1), "2", "3"),
        (date(2024, 12, 2), "3", "4"),
        (date(2025, 9, 3), "4", "5"),
        (date(2025, 12, 1), "5", "6"),
    ])
    monkeypatch.setattr(market_data_service, "_nav_interval_return", original)
    separated_expected = _legacy(test_db, [separated])[
        (separated.code, separated.market)
    ]
    monkeypatch.setattr(market_data_service, "_nav_interval_return", spy)
    calls.clear()
    separated_summary = _aggregated(test_db, [separated])[
        (separated.code, separated.market)
    ]
    assert separated_summary == separated_expected
    assert len(calls) == 3
    assert all(len(dates) == 5 for dates in calls)
    assert separated_summary["interval_returns"] == {"m3": 20.0, "y1": 50.0, "y3": 100.0}


@pytest.mark.parametrize("old_accumulated, recent_accumulated, expected_basis", [
    (None, "20", "unit"),
    ("10", None, "accumulated"),
])
def test_full_history_basis_coverage_matches_legacy(
    test_db, old_accumulated, recent_accumulated, expected_basis
):
    product = _product(test_db)
    rows = [
        (date(2018, 1, 1) + timedelta(days=index), "1", old_accumulated)
        for index in range(5)
    ] + [
        (date(2022, 12, 1), "2", recent_accumulated),
        (date(2025, 9, 2), "3", recent_accumulated),
        (date(2025, 12, 1), "4", recent_accumulated),
    ]
    _prices(test_db, product, rows)

    summary = _assert_matches_legacy(test_db, product)
    assert summary["return_basis"] == expected_basis
    assert summary["latest_value"] == 4.0
    assert summary["latest_value_date"] == date(2025, 12, 1)
    if expected_basis == "unit":
        assert summary["interval_returns"]["y3"] == 100.0
    else:
        assert summary["return_as_of"] == date(2018, 1, 5)
        assert summary["return_reasons"] == dict.fromkeys(
            _FIELDS, "history_insufficient"
        )
    _assert_matches_detail(test_db, product, summary)


def test_exact_half_coverage_keeps_accumulated_and_earlier_return_date(test_db):
    product = _product(test_db, market="CN_EXCHANGE")
    _prices(test_db, product, [
        (date(2022, 6, 1), "1", "2"),
        (date(2025, 6, 1), "2", "3"),
        (date(2025, 8, 1), "3", None),
        (date(2025, 12, 1), "4", None),
    ])

    summary = _assert_matches_legacy(test_db, product)
    assert summary["value_basis"] == "price"
    assert summary["return_basis"] == "accumulated"
    assert summary["return_as_of"] == date(2025, 6, 1)
    assert summary["interval_returns"]["y3"] == 50.0
    assert summary["return_reasons"] == {
        "m3": "history_insufficient", "y1": "history_insufficient", "y3": None,
    }
    _assert_matches_detail(test_db, product, summary)


def test_sparse_endpoints_change_when_new_latest_day_is_added(test_db, monkeypatch):
    product = _product(test_db, code="AGG_ADD_DAY")
    _prices(test_db, product, [
        (date(2020, 1, 1), "1", "2"),
        (date(2025, 12, 1), "2", "3"),
    ])
    calls = []
    original = market_data_service._nav_interval_return

    def spy(records, start, *, column, clip_to_first=False):
        calls.append([row.price_date for row in records])
        return original(records, start, column=column, clip_to_first=clip_to_first)

    monkeypatch.setattr(market_data_service, "_nav_interval_return", spy)
    _aggregated(test_db, [product])
    assert calls[0] == [date(2020, 1, 1), date(2025, 12, 1)]

    test_db.add(PriceRecord(
        product_code=product.code, market=product.market,
        price_date=date(2026, 1, 2), unit_price=Decimal("4"),
        accumulated_nav=Decimal("5"), source="test",
    ))
    test_db.flush()
    calls.clear()
    _aggregated(test_db, [product])
    assert calls[0] == [
        date(2020, 1, 1), date(2025, 12, 1), date(2026, 1, 2),
    ]


def test_composite_identity_and_unit_latest_separation_match_legacy(test_db):
    otc = _product(test_db, code="AGG_DUAL", market="CN_OTC")
    exchange = _product(test_db, code="AGG_DUAL", market="CN_EXCHANGE")
    for product, value in [(otc, "2"), (exchange, "8")]:
        _prices(test_db, product, [
            (date(2022, 12, 1), "1", None),
            (date(2024, 12, 1), "1", None),
            (date(2025, 9, 2), "1", None),
            (date(2025, 12, 1), value, None),
        ])

    summaries = _aggregated(test_db, [otc, exchange])
    assert set(summaries) == {
        (otc.code, otc.market), (exchange.code, exchange.market),
    }
    assert summaries[(otc.code, otc.market)] == _legacy(test_db, [otc])[(otc.code, otc.market)]
    assert summaries[(exchange.code, exchange.market)] == _legacy(
        test_db, [exchange]
    )[(exchange.code, exchange.market)]
    assert summaries[(otc.code, otc.market)]["latest_value"] == 2.0
    assert summaries[(exchange.code, exchange.market)]["latest_value"] == 8.0
    assert summaries[(otc.code, otc.market)]["return_basis"] == "unit"
    assert summaries[(exchange.code, exchange.market)]["return_basis"] == "price"

    separated = _product(test_db, code="AGG_SEP")
    _prices(test_db, separated, [
        (date(2022, 1, 1), "1", "2"),
        (date(2024, 12, 1), "2", "3"),
        (date(2025, 12, 1), "5", "9"),
        (date(2026, 1, 2), "7", None),
    ])
    separated_summary = _assert_matches_legacy(test_db, separated)
    assert separated_summary["latest_value"] == 7.0
    assert separated_summary["latest_value_date"] == date(2026, 1, 2)
    assert separated_summary["return_as_of"] == date(2025, 12, 1)
    assert separated_summary["return_basis"] == "accumulated"


def test_empty_virtual_and_no_price_cases(test_db, monkeypatch):
    db = Mock(spec=Session)
    db.execute.side_effect = AssertionError("virtual products must not query prices")
    virtual = [
        Product(code="CASH", market="", product_type="CASH"),
        Product(code="IN_TRANSIT_BUY", market="", product_type="IN_TRANSIT"),
    ]
    assert _aggregated(db, []) == {}
    summaries = _aggregated(db, virtual)
    assert len(summaries) == 2
    for summary in summaries.values():
        assert summary == {
            "latest_value": None,
            "latest_value_date": None,
            "value_basis": None,
            "interval_returns": dict.fromkeys(_FIELDS),
            "return_reasons": dict.fromkeys(_FIELDS, "not_applicable"),
            "return_basis": None,
            "return_as_of": None,
        }
    db.execute.assert_not_called()

    missing = _product(test_db, code="AGG_EMPTY")
    recorder = _ExecuteRecorder()
    recorder.install(monkeypatch, test_db)
    summary = _aggregated(test_db, [missing])[(missing.code, missing.market)]
    assert summary == _legacy(test_db, [missing])[(missing.code, missing.market)]
    assert summary["return_reasons"] == dict.fromkeys(_FIELDS, "missing")
    assert len(recorder.statements) == 1


def test_new_function_never_commits_rolls_back_or_flushes(test_db, monkeypatch):
    product = _product(test_db, code="AGG_TX")
    _prices(test_db, product, [
        (date(2022, 12, 1), "1", "2"),
        (date(2025, 12, 1), "2", "3"),
    ])
    monkeypatch.setattr(test_db, "autoflush", False)
    for method in ("commit", "rollback", "flush"):
        monkeypatch.setattr(
            test_db, method,
            Mock(side_effect=AssertionError(f"service must not call {method}")),
        )
    summary = _aggregated(test_db, [product])[(product.code, product.market)]
    assert summary["interval_returns"]["y3"] == 50.0


def test_read_failure_is_not_disguised(test_db, monkeypatch):
    product = _product(test_db, code="AGG_FAIL")
    _prices(test_db, product, [(date(2025, 12, 1), "1", None)])
    original = test_db.execute
    calls = {"count": 0}

    def failing_execute(statement, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("read failed")
        return original(statement, *args, **kwargs)

    monkeypatch.setattr(test_db, "execute", failing_execute)
    with pytest.raises(RuntimeError, match="read failed"):
        _aggregated(test_db, [product])


def test_query_and_returned_row_bounds_for_large_populations(test_db, monkeypatch):
    total_products = 134
    history_len = 2500
    products = []
    base_day = date(2015, 1, 1)

    def accumulated_for(index, day_index):
        shape = index % 3
        if shape == 0:
            return True  # 全非空
        if shape == 1:
            return False  # 全 NULL（回退单位口径）
        # 部分 NULL：首尾各 250 行为空，中间 2000 行非空，仍按累计口径
        return 250 <= day_index < history_len - 250

    for index in range(total_products):
        market = "CN_EXCHANGE" if index % 3 == 0 else "CN_OTC"
        product = _product(test_db, code=f"AGGL{index:04d}", market=market)
        products.append(product)
        rows = []
        for day_index in range(history_len):
            unit = Decimal("1") + Decimal(day_index) / Decimal("10000")
            has_accum = accumulated_for(index, day_index)
            rows.append({
                "product_code": product.code,
                "market": product.market,
                "price_date": base_day + timedelta(days=day_index),
                "unit_price": unit,
                "accumulated_nav": unit if has_accum else None,
                "source": "test",
            })
        test_db.bulk_insert_mappings(PriceRecord, rows)
    test_db.flush()

    recorder = _ExecuteRecorder()
    recorder.install(monkeypatch, test_db)

    def check(population):
        recorder.reset()
        summaries = _aggregated(test_db, population)
        assert len(summaries) == len(population)
        assert 1 <= len(recorder.statements) <= 3
        assert sum(recorder.returned_rows) <= 10 * len(population)
        assert summaries == _legacy(test_db, population)

    def check_production_shapes():
        for index, expected_basis in ((0, "accumulated"), (1, "unit"), (2, "accumulated")):
            product = products[index]
            recorder.reset()
            summary = _aggregated(test_db, [product])[(product.code, product.market)]
            assert summary == _legacy(test_db, [product])[(product.code, product.market)]
            assert summary["return_basis"] == expected_basis
            assert 1 <= len(recorder.statements) <= 3
            assert sum(recorder.returned_rows) <= 10

    for population in (products[:1], products[:50], products):
        check(population)
    check_production_shapes()

    extra_day = base_day + timedelta(days=history_len)
    extra_rows = [{
        "product_code": product.code,
        "market": product.market,
        "price_date": extra_day,
        "unit_price": Decimal("2"),
        "accumulated_nav": Decimal("2") if index % 3 == 0 else None,
        "source": "test",
    } for index, product in enumerate(products)]
    test_db.bulk_insert_mappings(PriceRecord, extra_rows)
    test_db.flush()

    for population in (products[:1], products[:50], products):
        check(population)
    check_production_shapes()


def test_product_count_compound_select_boundaries(test_db, monkeypatch):
    products = []
    base_day = date(2020, 1, 1)
    for index in range(501):
        product = _product(test_db, code=f"AGGBOUND{index:03d}")
        products.append(product)
        test_db.bulk_insert_mappings(PriceRecord, [
            {
                "product_code": product.code,
                "market": product.market,
                "price_date": base_day + timedelta(days=day_index),
                "unit_price": Decimal("1") + Decimal(day_index),
                "accumulated_nav": Decimal("1") + Decimal(day_index),
                "source": "test",
            }
            for day_index in range(4)
        ])
    test_db.flush()
    recorder = _ExecuteRecorder()
    recorder.install(monkeypatch, test_db)

    for count, max_statements in ((166, 3), (167, 3), (200, 3), (501, 6)):
        population = products[:count]
        recorder.reset()
        summaries = _aggregated(test_db, population)
        assert len(summaries) == count
        assert 1 <= len(recorder.statements) <= max_statements
        assert sum(recorder.returned_rows) <= 10 * count
        assert summaries == _legacy(test_db, population)


# ---------------------------------------------------------------------------
# #1169 持仓五档形状：fields=HOLDING_RETURN_KEYS + ytd clip + 日涨跌
# ---------------------------------------------------------------------------


def _legacy_holdings(db, products):
    return get_product_market_summaries(
        db, products, fields=HOLDING_RETURN_KEYS,
        clip_ytd_to_first=True, include_daily_change=True,
    )


def _aggregated_holdings(db, products):
    return get_product_market_summaries_aggregated(
        db, products, fields=HOLDING_RETURN_KEYS,
        clip_ytd_to_first=True, include_daily_change=True,
    )


def _assert_holdings_matches_legacy(db, product):
    old = _legacy_holdings(db, [product])[(product.code, product.market)]
    new = _aggregated_holdings(db, [product])[(product.code, product.market)]
    assert new == old
    return new


def _prices_with_pct(db, product, rows):
    """rows: (day, unit, accumulated|None, pct|None)。"""
    db.add_all([
        PriceRecord(
            product_code=product.code,
            market=product.market,
            price_date=day,
            unit_price=Decimal(str(unit)),
            accumulated_nav=Decimal(str(acc)) if acc is not None else None,
            pct_change=Decimal(str(pct)) if pct is not None else None,
            source="test",
        )
        for day, unit, acc, pct in rows
    ])
    db.flush()


@pytest.mark.parametrize("market", ["CN_OTC", "CN_EXCHANGE", "HK_MUTUAL"])
@pytest.mark.parametrize("shape", ["all_accum", "all_null", "partial_null"])
def test_holding_five_windows_clip_daily_change_match_legacy(test_db, market, shape):
    product = _product(test_db, code="HOLD5", market=market)
    base_rows = [
        (date(2022, 11, 30), "9", "2", None),
        (date(2022, 12, 1), "1.1", "2.5", None),
        (date(2024, 12, 1), "2", "3", None),
        (date(2025, 9, 1), "2.2", "4", 0.5),
        (date(2025, 12, 1), "3", "6", None),
        (date(2026, 1, 2), "3.3", "6.6", None),
        (date(2026, 2, 1), "3.6", "7.2", None),
        (date(2026, 3, 1), "4", "8", 1.2345),
    ]
    rows = []
    for index, (day, unit, acc, pct) in enumerate(base_rows):
        if shape == "all_null":
            acc = None
        elif shape == "partial_null" and index in (3, 6):
            acc = None
        rows.append((day, unit, acc, pct))
    _prices_with_pct(test_db, product, rows)

    summary = _assert_holdings_matches_legacy(test_db, product)
    assert set(summary["interval_returns"]) == set(HOLDING_RETURN_KEYS)
    assert summary["daily_change_percent"] == 1.2345
    assert summary["latest_value"] == 4.0
    assert summary["latest_value_date"] == date(2026, 3, 1)
    if shape == "all_null":
        assert summary["return_basis"] == (
            "price" if market == "CN_EXCHANGE" else "unit"
        )
        # 单位口径：ytd = 4/3.3 − 1（本年首个有价日 2026-01-02 起算）
        assert summary["interval_returns"]["ytd"] == 21.2121
        assert summary["interval_returns"]["m1"] == 11.1111
    elif shape == "all_accum":
        assert summary["return_basis"] == "accumulated"
        assert summary["interval_returns"] == {
            "m1": 11.1111, "m3": 33.3333, "y1": 100.0,
            "y3": 166.6667, "ytd": 21.2121,
        }
        assert summary["return_reasons"] == dict.fromkeys(HOLDING_RETURN_KEYS)
    else:
        # 部分 NULL（2025-09-01 / 2026-02-01 累计为空）：仍累计口径（6/8 ≥ 一半），
        # 窗口基准落在非空子集上——m1 基准即最新日 → 历史不足；y1 基准退到 2025-12-01。
        assert summary["return_basis"] == "accumulated"
        assert summary["interval_returns"]["m1"] is None
        assert summary["return_reasons"]["m1"] == "history_insufficient"
        assert summary["interval_returns"]["y1"] == 33.3333
        assert summary["interval_returns"]["ytd"] == 21.2121


def test_holding_ytd_clips_for_new_product_within_year(test_db):
    product = _product(test_db, code="HOLD_NEW")
    _prices_with_pct(test_db, product, [
        (date(2026, 1, 2), "2", "2", None),
        (date(2026, 12, 1), "2.4", "2.4", 0.0),
    ])
    summary = _assert_holdings_matches_legacy(test_db, product)
    # 本年新成立：ytd clip 到首条记录（#637 L2 S3 同口径），不得占位
    assert summary["interval_returns"]["ytd"] == 20.0
    assert summary["return_reasons"]["ytd"] is None
    # 平盘 0.0 是真实日涨跌，不折成 None
    assert summary["daily_change_percent"] == 0.0
    # m1 窗口起点晚于首条记录且基准即最新日 → 历史不足（clip 只作用 ytd）
    assert summary["interval_returns"]["m1"] is None
    assert summary["return_reasons"]["m1"] == "history_insufficient"


def test_holding_ytd_not_clipped_when_history_precedes_year(test_db):
    product = _product(test_db, code="HOLD_OLD")
    _prices_with_pct(test_db, product, [
        (date(2022, 6, 1), "1", "2", None),
        (date(2024, 6, 1), "1.5", "3", None),
        (date(2026, 3, 1), "2", "4", None),
    ])
    summary = _assert_holdings_matches_legacy(test_db, product)
    # 首条记录早于本年：ytd 基准取本年首条（=最新日）→ 历史不足，不得 clip 到 2022
    assert summary["interval_returns"]["ytd"] is None
    assert summary["return_reasons"]["ytd"] == "history_insufficient"
    assert summary["interval_returns"]["y3"] == 33.3333


def test_holding_daily_change_tracks_unit_latest_not_accum_latest(test_db):
    product = _product(test_db, code="HOLD_DC")
    _prices_with_pct(test_db, product, [
        (date(2024, 12, 1), "1", "2", None),
        (date(2025, 12, 1), "2", "4", None),
        (date(2026, 1, 2), "3", None, 2.5),
    ])
    summary = _assert_holdings_matches_legacy(test_db, product)
    # 最新单位行累计为 NULL：日涨跌取单位末行，收益截止日仍是累计末日
    assert summary["daily_change_percent"] == 2.5
    assert summary["latest_value_date"] == date(2026, 1, 2)
    assert summary["return_as_of"] == date(2025, 12, 1)
    assert summary["return_basis"] == "accumulated"

    missing = _product(test_db, code="HOLD_DC_NONE")
    _prices_with_pct(test_db, missing, [
        (date(2024, 12, 1), "1", "2", None),
        (date(2025, 12, 1), "2", "4", None),
    ])
    assert _assert_holdings_matches_legacy(test_db, missing)["daily_change_percent"] is None


def test_holding_sparse_calls_reuse_nav_interval_return_with_ytd_clip(test_db, monkeypatch):
    product = _product(test_db, code="HOLD_SPARSE")
    _prices_with_pct(test_db, product, [
        (date(2022, 1, 1), "1", "2", None),
        (date(2024, 12, 2), "2", "4", None),
        (date(2025, 9, 2), "2.2", "5", None),
        (date(2025, 12, 1), "2.5", "6", None),
        (date(2026, 2, 1), "3", "7", 0.1),
    ])
    expected = _legacy_holdings(test_db, [product])[(product.code, product.market)]
    calls = []
    original = market_data_service._nav_interval_return

    def spy(records, start, *, column, clip_to_first=False):
        calls.append({
            "dates": [row.price_date for row in records],
            "start": start,
            "clip_to_first": clip_to_first,
        })
        return original(records, start, column=column, clip_to_first=clip_to_first)

    monkeypatch.setattr(market_data_service, "_nav_interval_return", spy)
    summary = _aggregated_holdings(test_db, [product])[(product.code, product.market)]
    assert summary == expected
    assert len(calls) == 5
    for call in calls:
        assert call["dates"] == sorted(set(call["dates"]))
        assert len(call["dates"]) <= 7  # 首末 + 五窗取点，去重后有界
    ytd_calls = [c for c in calls if c["start"] == date(2026, 1, 1)]
    assert len(ytd_calls) == 1 and ytd_calls[0]["clip_to_first"] is True
    assert all(c["clip_to_first"] is False for c in calls if c["start"] != date(2026, 1, 1))


def test_holding_virtual_and_empty_shapes_include_daily_change_key(test_db):
    db = Mock(spec=Session)
    db.execute.side_effect = AssertionError("virtual products must not query prices")
    virtual = [
        Product(code="CASH", market="", product_type="CASH"),
        Product(code="IN_TRANSIT_BUY", market="", product_type="IN_TRANSIT"),
    ]
    assert _aggregated_holdings(db, []) == {}
    summaries = _aggregated_holdings(db, virtual)
    for summary in summaries.values():
        assert summary == {
            "latest_value": None,
            "latest_value_date": None,
            "value_basis": None,
            "interval_returns": dict.fromkeys(HOLDING_RETURN_KEYS),
            "return_reasons": dict.fromkeys(HOLDING_RETURN_KEYS, "not_applicable"),
            "return_basis": None,
            "return_as_of": None,
            "daily_change_percent": None,
        }
    db.execute.assert_not_called()

    missing = _product(test_db, code="HOLD_EMPTY")
    summary = _assert_holdings_matches_legacy(test_db, missing)
    assert summary["return_reasons"] == dict.fromkeys(HOLDING_RETURN_KEYS, "missing")
    assert summary["daily_change_percent"] is None


def test_holding_query_and_row_bounds_for_portfolio_population(test_db, monkeypatch):
    """PORT005 同形态（45 只 × 600 行，三覆盖率形态）：SELECT ≤3、行数 ≤10K、逐字段等价。"""
    total_products = 45
    history_len = 600
    products = []
    base_day = date(2024, 1, 1)
    for index in range(total_products):
        market = "CN_EXCHANGE" if index % 3 == 0 else "CN_OTC"
        product = _product(test_db, code=f"HOLDP{index:03d}", market=market)
        products.append(product)
        rows = []
        for day_index in range(history_len):
            unit = Decimal("1") + Decimal(day_index) / Decimal("10000")
            shape = index % 3
            has_accum = (
                True if shape == 0
                else False if shape == 1
                else 60 <= day_index < history_len - 60
            )
            rows.append({
                "product_code": product.code,
                "market": product.market,
                "price_date": base_day + timedelta(days=day_index),
                "unit_price": unit,
                "accumulated_nav": unit if has_accum else None,
                "pct_change": Decimal("0.0100"),
                "source": "test",
            })
        test_db.bulk_insert_mappings(PriceRecord, rows)
    test_db.flush()

    recorder = _ExecuteRecorder()
    recorder.install(monkeypatch, test_db)
    for population in (products[:1], products[:10], products):
        recorder.reset()
        summaries = _aggregated_holdings(test_db, population)
        assert len(summaries) == len(population)
        assert 1 <= len(recorder.statements) <= 3
        assert sum(recorder.returned_rows) <= 10 * len(population)
        assert summaries == _legacy_holdings(test_db, population)


@pytest.mark.dialect
class TestAggregatedMysqlDialect:
    def _mysql_only(self, db):
        if db.get_bind().dialect.name != "mysql":
            pytest.skip("MySQL 排序规则与跨会话事务语义仅在 MySQL 方言成立")

    def test_query_recorder_counts_mysql_parenthesized_s2_s3(self, test_db, monkeypatch):
        self._mysql_only(test_db)
        product = _product(test_db, code="AGGREC0001", market="CN_OTC")
        _prices(test_db, product, [
            (date(2022, 1, 1), "1", "2"),
            (date(2024, 12, 1), "2", "4"),
            (date(2025, 12, 1), "3", "6"),
        ])
        recorder = _ExecuteRecorder()
        recorder.install(monkeypatch, test_db)

        summaries = _aggregated(test_db, [product])

        assert len(summaries) == 1
        assert len(recorder.statements) == 3
        assert recorder.statements[1].lstrip().startswith("(SELECT")
        assert recorder.statements[2].lstrip().startswith("(SELECT")
        assert "AS field" in recorder.statements[1]
        assert "AS role" in recorder.statements[2]
        assert recorder.returned_rows == [1, 3, 3]

    def test_s2_s3_constant_arms_have_unique_params_and_no_derived_req(self, test_db):
        self._mysql_only(test_db)
        rows = [
            (0, "AGGKEYCAFE", "CN_OTC", date(2025, 12, 1)),
            (1, "AGGKEYCASE", "CN_EXCHANGE", date(2024, 1, 1)),
        ]
        s2_sql, s2_params = market_data_service._window_point_branch_sql(
            "mysql", "m3", rows, prefix="s2d_m3", filter_accumulated=False
        )
        s3_sql, s3_params = market_data_service._endpoint_branch_sql(
            "mysql",
            [(rid, code, market) for rid, code, market, _ in rows],
            prefix="s3d_0",
            role=0,
            first=True,
            filter_accumulated=False,
        )
        for sql in (s2_sql, s3_sql):
            assert " AS req" not in sql
            assert "FROM (SELECT" not in sql
            assert "JOIN price_record AS pr" not in sql
            assert "CONVERT(" in sql and "COLLATE" in sql
        combined_sql = f"{s2_sql} UNION ALL {s3_sql}"
        placeholders = set(re.findall(r":([A-Za-z_][A-Za-z0-9_]*)", combined_sql))
        assert placeholders == set(s2_params) | set(s3_params)
        assert len(placeholders) == len(s2_params) + len(s3_params)
        assert all(name.startswith(("c", "m", "d")) for name in placeholders)

    def test_equivalent_variant_keys_merge_and_return_request_key(self, test_db):
        self._mysql_only(test_db)
        product = _product(test_db, code="AGGKEYCAFE", market="CN_OTC")
        no_match_product = _product(test_db, code="AGGKEYCASE", market="CN_OTC")
        other = _product(test_db, code="AGGKEYCAFE", market="CN_EXCHANGE")
        test_db.add_all([
            PriceRecord(
                product_code="aggkeycafe", market="cn_otc",
                price_date=date(2021, 1, 1),
                unit_price=Decimal("1"), accumulated_nav=Decimal("2"), source="test",
            ),
            PriceRecord(
                product_code="AGGKEYCAFE ", market="CN_OTC ",
                price_date=date(2022, 12, 1),
                unit_price=Decimal("2"), accumulated_nav=Decimal("4"), source="test",
            ),
            PriceRecord(
                product_code="aggkeycafé", market="cn_otc",
                price_date=date(2024, 12, 1),
                unit_price=Decimal("3"), accumulated_nav=Decimal("6"), source="test",
            ),
            PriceRecord(
                product_code="AGGKEYCAFÉ", market="CN_OTC",
                price_date=date(2025, 12, 1),
                unit_price=Decimal("4"), accumulated_nav=Decimal("8"), source="test",
            ),
            PriceRecord(
                product_code=other.code, market=other.market,
                price_date=date(2025, 12, 1),
                unit_price=Decimal("99"), accumulated_nav=Decimal("99"), source="test",
            ),
        ])
        test_db.flush()

        summaries = _aggregated(test_db, [product, no_match_product, other])
        assert set(summaries) == {
            (product.code, product.market),
            (no_match_product.code, no_match_product.market),
            (other.code, other.market),
        }
        summary = summaries[(product.code, product.market)]
        assert summary == {
            "latest_value": 4.0,
            "latest_value_date": date(2025, 12, 1),
            "value_basis": "unit",
            "interval_returns": {
                "m3": None,
                "y1": 33.3333,
                "y3": 100.0,
            },
            "return_reasons": {
                "m3": "history_insufficient",
                "y1": None,
                "y3": None,
            },
            "return_basis": "accumulated",
            "return_as_of": date(2025, 12, 1),
        }
        assert summaries[(other.code, other.market)]["latest_value"] == 99.0
        assert summaries[(other.code, other.market)]["interval_returns"] == (
            dict.fromkeys(_FIELDS)
        )
        assert summaries[(no_match_product.code, no_match_product.market)]["return_reasons"] == (
            dict.fromkeys(_FIELDS, "missing")
        )
        with pytest.raises(KeyError):
            get_product_market_summaries(test_db, [product])

    @pytest.mark.parametrize("default_isolation", ["READ COMMITTED", "REPEATABLE READ"])
    def test_real_cross_session_interleaving_and_isolation_reset(
        self, test_engine, default_isolation
    ):
        if test_engine.dialect.name != "mysql":
            pytest.skip("真实跨会话事务可见性仅在 MySQL 方言成立")
        from app import database
        from tests.conftest import TEST_DB_URL

        code = "AGGRC" + ("C" if default_isolation.startswith("READ") else "R")
        read_engine = create_engine(
            TEST_DB_URL,
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
            isolation_level=default_isolation,
        )
        writer = Session(bind=test_engine)
        product = Product(
            code=code, market="CN_OTC", name=code, product_type="OEF"
        )
        read_product = Product(
            code=code, market="CN_OTC", name=code, product_type="OEF"
        )
        try:
            writer.add(product)
            writer.commit()
            writer.add_all([
                PriceRecord(
                    product_code=code, market="CN_OTC", price_date=day,
                    unit_price=Decimal(str(unit)), accumulated_nav=Decimal(str(acc)),
                    source="test",
                )
                for day, unit, acc in [
                    (date(2022, 1, 1), "1", "2"),
                    (date(2024, 12, 1), "2", "4"),
                    (date(2025, 12, 1), "3", "6"),
                ]
            ])
            writer.commit()
            def fresh_read():
                with database._consistent_read_session(read_engine) as db:
                    database.begin_consistent_read_snapshot(db)
                    return _aggregated(db, [read_product])[(code, "CN_OTC")]

            before = fresh_read()
            statements = []
            triggered = {"done": False}

            def after_execute(conn, cursor, statement, parameters, context, executemany):
                if "COUNT(pr.price_date)" not in statement or triggered["done"]:
                    return
                triggered["done"] = True
                mutation = Session(bind=test_engine)
                try:
                    mutation.query(PriceRecord).filter(
                        PriceRecord.product_code == code,
                        PriceRecord.market == "CN_OTC",
                    ).update(
                        {PriceRecord.accumulated_nav: None},
                        synchronize_session=False,
                    )
                    mutation.add(PriceRecord(
                        product_code=code, market="CN_OTC",
                        price_date=date(2026, 1, 2),
                        unit_price=Decimal("7"), accumulated_nav=None,
                        source="test",
                    ))
                    mutation.commit()
                finally:
                    mutation.close()

            def record(conn, cursor, statement, parameters, context, executemany):
                statements.append(statement)

            event.listen(read_engine, "after_cursor_execute", after_execute)
            event.listen(read_engine, "before_cursor_execute", record)
            try:
                with database._consistent_read_session(read_engine) as db:
                    database.begin_consistent_read_snapshot(db)
                    during = _aggregated(db, [read_product])[(code, "CN_OTC")]
            finally:
                event.remove(read_engine, "after_cursor_execute", after_execute)
                event.remove(read_engine, "before_cursor_execute", record)

            assert during == before
            assert triggered["done"] is True
            assert any(
                stmt.strip().upper().startswith("SET TRANSACTION READ ONLY")
                for stmt in statements
            )
            after = fresh_read()
            assert after != before
            assert after["return_basis"] == "unit"
            assert after["latest_value"] == 7.0
            assert after["latest_value_date"] == date(2026, 1, 2)

            with read_engine.connect() as conn:
                isolation = conn.execute(text("SELECT @@session.transaction_isolation")).scalar()
            normalized = str(isolation).upper().replace("_", "-").replace(" ", "-")
            assert normalized == default_isolation.replace(" ", "-")
        finally:
            cleanup = Session(bind=test_engine)
            try:
                cleanup.query(PriceRecord).filter(
                    PriceRecord.product_code == code
                ).delete(synchronize_session=False)
                cleanup.query(Product).filter(Product.code == code).delete(
                    synchronize_session=False
                )
                cleanup.commit()
            finally:
                cleanup.close()
                writer.close()
                read_engine.dispose()

    def test_holding_variant_keys_merge_and_return_request_key(self, test_db):
        """#1169 持仓形状沿用 #1077 D5 同构行为：变体键不再 KeyError→500。"""
        self._mysql_only(test_db)
        product = _product(test_db, code="HOLDKEYCAFE", market="CN_OTC")
        test_db.add_all([
            PriceRecord(
                product_code="holdkeycafe", market="cn_otc",
                price_date=date(2024, 12, 1),
                unit_price=Decimal("2"), accumulated_nav=Decimal("4"),
                pct_change=Decimal("0.5"), source="test",
            ),
            PriceRecord(
                product_code="HOLDKEYCAFE ", market="CN_OTC ",
                price_date=date(2025, 12, 1),
                unit_price=Decimal("3"), accumulated_nav=Decimal("6"),
                pct_change=Decimal("1.0"), source="test",
            ),
            PriceRecord(
                product_code="HOLDKEYCAFÉ", market="CN_OTC",
                price_date=date(2026, 1, 2),
                unit_price=Decimal("4"), accumulated_nav=Decimal("8"),
                pct_change=Decimal("2.0"), source="test",
            ),
        ])
        test_db.flush()

        summaries = _aggregated_holdings(test_db, [product])
        summary = summaries[(product.code, product.market)]
        assert summary["latest_value"] == 4.0
        assert summary["latest_value_date"] == date(2026, 1, 2)
        assert summary["daily_change_percent"] == 2.0
        assert summary["interval_returns"]["y1"] == 33.3333
        # ytd 窗口内首条即最新日 → 历史不足（clip 不改变该判定）
        assert summary["interval_returns"]["ytd"] is None
        assert summary["return_reasons"]["ytd"] == "history_insufficient"
        assert summary["return_basis"] == "accumulated"
        with pytest.raises(KeyError):
            _legacy_holdings(test_db, [product])

    def test_holding_s3_arms_pad_pct_change_and_keep_column_parity(self, test_db):
        self._mysql_only(test_db)
        product = _product(test_db, code="HOLDPAD001", market="CN_OTC")
        _prices_with_pct(test_db, product, [
            (date(2024, 12, 1), "1", "2", None),
            (date(2025, 12, 1), "2", "4", None),
            (date(2026, 1, 2), "3", "6", 1.5),
        ])
        # 直接检查 SQL 形态：role 0/1 臂 NULL 占位、role 2 臂取真实列，列数一致。
        s3_sql, _ = market_data_service._endpoint_branch_sql(
            "mysql",
            [(0, product.code, product.market)],
            prefix="s3d_0",
            role=0,
            first=True,
            filter_accumulated=False,
            pad_pct_change=True,
        )
        assert "NULL AS pct_change" in s3_sql
        assert "p2.pct_change" not in s3_sql
        s3u_sql, _ = market_data_service._endpoint_branch_sql(
            "mysql",
            [(0, product.code, product.market)],
            prefix="s3u",
            role=2,
            first=False,
            filter_accumulated=False,
            include_pct_change=True,
        )
        assert "p2.pct_change" in s3u_sql
        # 真实执行：五档 + 日涨跌全量走通（UNION ALL 列数一致才不抛 1222）。
        summary = _aggregated_holdings(test_db, [product])[(product.code, product.market)]
        assert summary["daily_change_percent"] == 1.5
        assert summary == _legacy_holdings(test_db, [product])[(product.code, product.market)]
