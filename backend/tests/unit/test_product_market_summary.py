from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import PriceRecord, Product
from app.services import market_data_service
from app.services.market_data_service import get_nav_analysis, get_product_market_summaries


_FIELDS = ("m3", "y1", "y3")


def _product(db, code="SUMMARY_TEST", market="CN_OTC", product_type="OEF"):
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


def _summary(db, product):
    return get_product_market_summaries(db, [product])[(product.code, product.market)]


def _assert_detail_matches(db, product, summary):
    detail = get_nav_analysis(db, product.code, product.market, "1y")
    assert summary["interval_returns"] == {
        field: detail["interval_returns"][field] for field in _FIELDS
    }
    expected_basis = detail["nav_basis"]
    if expected_basis == "unit" and product.market == "CN_EXCHANGE":
        expected_basis = "price"
    assert summary["return_basis"] == expected_basis
    assert summary["return_as_of"] == detail["curve"][-1]["date"]


@pytest.mark.parametrize("market", ["CN_OTC", "CN_EXCHANGE", "HK_MUTUAL"])
@pytest.mark.parametrize("accumulated", [True, False])
def test_full_windows_keep_m3_at_90_days_and_match_detail(test_db, market, accumulated):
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

    summary = _summary(test_db, product)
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
    _assert_detail_matches(test_db, product, summary)


@pytest.mark.parametrize("first_day, expected, reason", [
    (date(2021, 2, 28), 100.0, None),
    (date(2021, 3, 1), None, "history_insufficient"),
])
def test_y3_leap_day_calendar_boundary(test_db, first_day, expected, reason):
    product = _product(test_db)
    _prices(test_db, product, [
        (first_day, "1", "2"),
        (date(2023, 2, 28), "1.5", "3"),
        (date(2024, 2, 29), "2", "4"),
    ])

    summary = _summary(test_db, product)
    assert summary["interval_returns"]["y3"] == expected
    assert summary["return_reasons"]["y3"] == reason
    assert summary["interval_returns"]["y1"] == 33.3333
    _assert_detail_matches(test_db, product, summary)


@pytest.mark.parametrize("old_accumulated, recent_accumulated, expected_basis", [
    (None, "20", "unit"),
    ("10", None, "accumulated"),
])
def test_basis_coverage_uses_full_history(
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

    summary = _summary(test_db, product)
    assert summary["return_basis"] == expected_basis
    assert summary["latest_value"] == 4.0
    assert summary["latest_value_date"] == date(2025, 12, 1)
    if expected_basis == "unit":
        assert summary["interval_returns"]["y3"] == 100.0
    else:
        assert summary["return_as_of"] == date(2018, 1, 5)
        assert summary["return_reasons"] == dict.fromkeys(_FIELDS, "history_insufficient")
    _assert_detail_matches(test_db, product, summary)


def test_exact_half_coverage_preserves_accumulated_and_earlier_return_date(test_db):
    product = _product(test_db, market="CN_EXCHANGE")
    _prices(test_db, product, [
        (date(2022, 6, 1), "1", "2"),
        (date(2025, 6, 1), "2", "3"),
        (date(2025, 8, 1), "3", None),
        (date(2025, 12, 1), "4", None),
    ])

    summary = _summary(test_db, product)
    assert summary["value_basis"] == "price"
    assert summary["latest_value"] == 4.0
    assert summary["latest_value_date"] == date(2025, 12, 1)
    assert summary["return_basis"] == "accumulated"
    assert summary["return_as_of"] == date(2025, 6, 1)
    assert summary["interval_returns"]["y3"] == 50.0
    assert summary["return_reasons"] == {
        "m3": "history_insufficient", "y1": "history_insufficient", "y3": None,
    }
    _assert_detail_matches(test_db, product, summary)


@pytest.mark.parametrize("base", ["0", "-1"])
@pytest.mark.parametrize("accumulated", [True, False])
def test_nonpositive_window_base_is_invalid(test_db, base, accumulated):
    product = _product(test_db)
    days = [date(2022, 12, 1), date(2024, 12, 1), date(2025, 9, 2)]
    rows = [
        (day, "1" if accumulated else base, base if accumulated else None)
        for day in days
    ] + [(date(2025, 12, 1), "2", "2" if accumulated else None)]
    _prices(test_db, product, rows)

    summary = _summary(test_db, product)
    assert summary["interval_returns"] == dict.fromkeys(_FIELDS)
    assert summary["return_reasons"] == dict.fromkeys(_FIELDS, "invalid_base")
    _assert_detail_matches(test_db, product, summary)


@pytest.mark.parametrize("rows", [
    [(date(2025, 12, 1), "0", None)],
    [(date(2025, 11, 30), "0", None), (date(2025, 12, 1), "1", None)],
    [(date(2020, 1, 1), "1", None), (date(2025, 12, 1), "0", None)],
])
def test_short_or_single_endpoint_history_takes_precedence_over_invalid_base(test_db, rows):
    product = _product(test_db)
    _prices(test_db, product, rows)

    summary = _summary(test_db, product)
    assert summary["interval_returns"] == dict.fromkeys(_FIELDS)
    assert summary["return_reasons"] == dict.fromkeys(_FIELDS, "history_insufficient")
    _assert_detail_matches(test_db, product, summary)


def test_flat_return_is_zero_not_missing(test_db):
    product = _product(test_db)
    _prices(test_db, product, [
        (date(2022, 12, 1), "2", None),
        (date(2024, 12, 1), "2", None),
        (date(2025, 9, 2), "2", None),
        (date(2025, 12, 1), "2", None),
    ])

    summary = _summary(test_db, product)
    assert summary["interval_returns"] == dict.fromkeys(_FIELDS, 0.0)
    assert summary["return_reasons"] == dict.fromkeys(_FIELDS)
    _assert_detail_matches(test_db, product, summary)


def test_missing_real_product_has_explicit_missing_reasons(test_db):
    product = _product(test_db)
    assert _summary(test_db, product) == {
        "latest_value": None,
        "latest_value_date": None,
        "value_basis": None,
        "interval_returns": dict.fromkeys(_FIELDS),
        "return_reasons": dict.fromkeys(_FIELDS, "missing"),
        "return_basis": None,
        "return_as_of": None,
    }
    detail = get_nav_analysis(test_db, product.code, product.market, "1y")
    assert detail["curve"] == []
    assert all(value is None for value in detail["interval_returns"].values())


def test_empty_and_virtual_only_lists_do_not_query():
    db = Mock(spec=Session)
    db.query.side_effect = AssertionError("virtual products must not read prices")
    products = [
        Product(code="CASH", market="", product_type="CASH"),
        *[
            Product(code=code, market="", product_type="IN_TRANSIT")
            for code in ("IN_TRANSIT_BUY", "IN_TRANSIT_SELL", "IN_TRANSIT_DIVIDEND")
        ],
    ]
    assert get_product_market_summaries(db, []) == {}
    summaries = get_product_market_summaries(db, products)
    assert len(summaries) == 4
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
    db.query.assert_not_called()


def test_composite_identity_does_not_mix_markets_or_read_unrelated_pairs(test_db):
    otc = _product(test_db, code="SUMMARY_DUAL", market="CN_OTC")
    exchange = _product(test_db, code="SUMMARY_DUAL", market="CN_EXCHANGE")
    other = _product(test_db, code="SUMMARY_OTHER", market="CN_EXCHANGE")
    virtual = _product(test_db, code="SUMMARY_CASH", market="", product_type="CASH")
    for product, value in [(otc, "2"), (exchange, "8"), (other, "16"), (virtual, "99")]:
        _prices(test_db, product, [
            (date(2022, 12, 1), "1", None),
            (date(2024, 12, 1), "1", None),
            (date(2025, 9, 2), "1", None),
            (date(2025, 12, 1), value, None),
        ])

    summaries = get_product_market_summaries(test_db, [otc, other, virtual])
    assert set(summaries) == {
        (otc.code, otc.market), (other.code, other.market), (virtual.code, virtual.market),
    }
    assert summaries[(otc.code, otc.market)]["latest_value"] == 2.0
    assert summaries[(other.code, other.market)]["latest_value"] == 16.0
    assert summaries[(virtual.code, virtual.market)]["latest_value"] is None
    assert summaries[(virtual.code, virtual.market)]["return_reasons"] == dict.fromkeys(
        _FIELDS, "not_applicable"
    )

    dual = get_product_market_summaries(test_db, [otc, exchange])
    assert dual[(otc.code, otc.market)]["interval_returns"]["y3"] == 100.0
    assert dual[(exchange.code, exchange.market)]["interval_returns"]["y3"] == 700.0
    assert dual[(otc.code, otc.market)]["return_basis"] == "unit"
    assert dual[(exchange.code, exchange.market)]["return_basis"] == "price"


def test_query_count_is_constant_and_only_required_columns_are_loaded(test_db, monkeypatch):
    products = [_product(test_db, code=f"SUMMARY_BATCH_{index}") for index in range(25)]
    for product in products:
        _prices(test_db, product, [(date(2025, 12, 1), "1", None)])
    for name in ("get_nav_analysis", "_nav_records", "get_fund_daily", "get_fund_nav"):
        monkeypatch.setattr(market_data_service, name, Mock(side_effect=AssertionError(name)))
    monkeypatch.setattr(test_db, "commit", Mock(side_effect=AssertionError("commit")))
    monkeypatch.setattr(test_db, "rollback", Mock(side_effect=AssertionError("rollback")))
    statements = []

    def record_statement(state):
        statements.append(state.statement)

    event.listen(test_db, "do_orm_execute", record_statement)
    try:
        one = get_product_market_summaries(test_db, products[:1])
        one_count = len(statements)
        statements.clear()
        many = get_product_market_summaries(test_db, products)
    finally:
        event.remove(test_db, "do_orm_execute", record_statement)

    assert len(one) == 1
    assert len(many) == 25
    assert len(statements) == one_count == 1
    assert {column.name for column in statements[0].selected_columns} == {
        "product_code", "market", "price_date", "unit_price", "accumulated_nav",
    }
