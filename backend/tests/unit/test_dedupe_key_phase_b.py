"""#997：Phase B 哈希规范化与唯一索引错误识别。"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.dedupe_guard import (
    cash_transfer_dedupe_hash,
    hash_dedupe_key,
    is_dedupe_unique_violation,
    share_event_dedupe_hash,
    subscription_dedupe_hash,
)


def test_hash_is_versioned_stable_and_known_vector():
    natural = ("P1", "I1", "MYCF", "subscribe", date(2025, 9, 1), Decimal("1000.00"))
    first = hash_dedupe_key("sub", natural)
    assert first == hash_dedupe_key("sub", natural)
    assert len(first) == 64
    assert first != hash_dedupe_key("sce", natural)
    assert first != hash_dedupe_key("sub", (*natural, None))


def test_none_date_decimal_and_direction_are_unambiguous():
    base = ("P1", "000001", "CN_OTC", "dividend", date(2025, 9, 1), None, None, None)
    assert hash_dedupe_key("sce", base) == share_event_dedupe_hash(
        portfolio_code="P1",
        product_code="000001",
        market="CN_OTC",
        event_type="dividend_pending",
        ex_date=date(2025, 9, 1),
        platform_code=None,
    )
    # 同一分红事件族的待定/现金/再投资归一为同一 key。
    other_type = share_event_dedupe_hash(
        portfolio_code="P1",
        product_code="000001",
        market="CN_OTC",
        event_type="cash_dividend",
        ex_date=date(2025, 9, 1),
        platform_code=None,
    )
    assert other_type == hash_dedupe_key("sce", base)
    assert share_event_dedupe_hash(
        portfolio_code="P1", product_code="000001", market="CN_OTC",
        event_type="cash_dividend", ex_date=date(2025, 9, 1),
        platform_code="MYCF",
    ) != other_type

    ct_kwargs = dict(
        portfolio_code="P1", from_platform="A", to_platform="B",
        transfer_date=date(2025, 9, 1), amount=Decimal("10.001"),
    )
    assert cash_transfer_dedupe_hash(**ct_kwargs) == cash_transfer_dedupe_hash(
        **{**ct_kwargs, "amount": Decimal("10.00")}
    )
    assert cash_transfer_dedupe_hash(**ct_kwargs) != cash_transfer_dedupe_hash(
        **{**ct_kwargs, "from_platform": "B", "to_platform": "A"}
    )


def test_subscription_amount_and_shares_do_not_cross_types():
    common = dict(
        portfolio_code="P1", investor_code="I1", platform_code="MYCF",
        apply_date=date(2025, 9, 1),
    )
    subscribe = subscription_dedupe_hash(
        **common, sub_type="subscribe", amount=Decimal("100"), shares=None
    )
    redeem = subscription_dedupe_hash(
        **common, sub_type="redeem", amount=None, shares=Decimal("100")
    )
    assert subscribe != redeem
    assert subscribe == subscription_dedupe_hash(
        **common, sub_type="subscribe", amount=Decimal("100.004"), shares=None
    )


def _integrity(args):
    orig = SimpleNamespace(args=args)
    return SimpleNamespace(orig=orig)


@pytest.mark.parametrize("index", [
    "uq_subscription_dedupe_key",
    "uq_share_change_event_dedupe_key",
    "uq_trade_dedupe_key",
])
def test_mysql_1062_requires_matching_dedupe_index(index):
    exc = _integrity((1062, f"Duplicate entry 'x' for key '{index}'"))
    assert is_dedupe_unique_violation(exc, index)
    other = _integrity((1062, "Duplicate entry 'x' for key 'uq_other'"))
    assert not is_dedupe_unique_violation(other, index)
    deadlock = _integrity((1213, "Deadlock found"))
    assert not is_dedupe_unique_violation(deadlock, index)


def test_sqlite_unique_message_requires_table_column():
    exc = _integrity(("UNIQUE constraint failed: subscription.dedupe_key",))
    assert is_dedupe_unique_violation(exc, "uq_subscription_dedupe_key")
    other = _integrity(("UNIQUE constraint failed: subscription.investor_code",))
    assert not is_dedupe_unique_violation(other, "uq_subscription_dedupe_key")
