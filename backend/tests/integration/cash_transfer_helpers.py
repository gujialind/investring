"""现金转移集成测试共享造数（#996 提取自 test_cash_transfers_cancel.py）。

平台/组合/快照与日期是撤销、防重测试共同需要的最小账务起点；
不创建快照之后的交易，避免触发 create_cash_transfer 的日期冻结闸门。
"""
from datetime import date

from app.models import Trade
from tests.factories import (
    create_investor_holding,
    create_platform,
    create_portfolio,
    create_position_snapshot,
    create_value_snapshot,
    ensure_trading_day,
)

D0 = date(2025, 6, 6)   # 周五
T = date(2025, 6, 9)    # 周一
T1 = date(2025, 6, 10)  # 周二

PLAT_A = "CTC_PLAT_A"
PLAT_B = "CTC_PLAT_B"
INITIAL_CASH = 50000.0
TRANSFER_AMOUNT = 20000.0


def ensure_cash_transfer_trading_days(db):
    for d in [D0, T, T1]:
        ensure_trading_day(db, d, is_open=True)


def setup_cash_transfer_portfolio(db, code):
    """组合 + 两平台 + D0 快照（平台 A 持有全部现金）。"""
    create_portfolio(db, code=code, status="active")
    create_platform(db, code=PLAT_A)
    create_platform(db, code=PLAT_B)
    create_position_snapshot(
        db, code, "CASH", "", D0,
        cash_amount=INITIAL_CASH, unit_price=None, cost_price=None,
        market_value=INITIAL_CASH, platform_code=PLAT_A,
    )
    create_value_snapshot(
        db, code, D0, total_value=INITIAL_CASH,
        total_shares=INITIAL_CASH, unit_price=1.0,
    )
    create_investor_holding(db, code, "VIEWER", D0, shares=INITIAL_CASH)


def create_cash_transfer_via_api(
    client,
    admin_headers,
    code,
    cross_day,
    *,
    amount=TRANSFER_AMOUNT,
    transfer_date=T,
    from_platform=PLAT_A,
    to_platform=PLAT_B,
    allow_duplicate=None,
):
    payload = {
        "from_platform": from_platform,
        "to_platform": to_platform,
        "amount": amount,
        "cross_day": cross_day,
        "transfer_date": transfer_date.isoformat(),
    }
    if allow_duplicate is not None:
        payload["allow_duplicate"] = allow_duplicate
    return client.post(
        f"/api/portfolios/{code}/cash-transfer",
        json=payload,
        headers=admin_headers,
    )


def cash_transfer_group_legs(db, group):
    legs = {
        t.trade_type: t
        for t in db.query(Trade).filter(Trade.transfer_group == group).all()
    }
    assert set(legs) == {"sell", "buy"}, f"组 {group} 两腿结构异常: {set(legs)}"
    return legs
