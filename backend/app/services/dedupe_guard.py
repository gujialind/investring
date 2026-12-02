"""录入防重共享工具（#994 Phase A）。

自然键只在服务层查询、不落唯一约束；本模块集中定义「键如何量化/比较」，
供申赎先行使用，后续分红事件与现金转移在同一文件扩展。
"""
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.subscription import Subscription
from app.utils.quantize import quantize_amount, quantize_shares


def compute_subscription_dedupe_key(
    *,
    portfolio_code: str,
    investor_code: str,
    platform_code: str,
    sub_type: str,
    apply_date: date,
    amount: Optional[Decimal] = None,
    shares: Optional[Decimal] = None,
) -> tuple[str, str, str, str, date, Optional[Decimal], Optional[Decimal]]:
    """返回申赎自然键：只保留该类型实际使用的金额或份额，并量化到落库口径。

    申购比金额、赎回比份额；另一维度恒为 None，避免申购与赎回同数字互撞。
    """
    if sub_type == "subscribe":
        amount_key = quantize_amount(amount) if amount is not None else None
        shares_key = None
    elif sub_type == "redeem":
        amount_key = None
        shares_key = quantize_shares(shares) if shares is not None else None
    else:
        raise ValueError(f"unsupported subscription sub_type: {sub_type}")
    return (portfolio_code, investor_code, platform_code, sub_type, apply_date, amount_key, shares_key)


def find_duplicate_subscription(
    db: Session,
    *,
    portfolio_code: str,
    investor_code: str,
    platform_code: str,
    sub_type: str,
    apply_date: date,
    amount: Optional[Decimal] = None,
    shares: Optional[Decimal] = None,
) -> Optional[Subscription]:
    """查找同自然键的 pending/confirmed 申赎；cancelled 不阻塞重新录入。

    先按维度收窄候选，再在 Python 侧按量化后的 Decimal 比较——避免依赖
    SQLite/MySQL 对 Numeric 标度的读回差异。
    """
    target = compute_subscription_dedupe_key(
        portfolio_code=portfolio_code,
        investor_code=investor_code,
        platform_code=platform_code,
        sub_type=sub_type,
        apply_date=apply_date,
        amount=amount,
        shares=shares,
    )
    candidates = (
        db.query(Subscription)
        .filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.investor_code == investor_code,
            Subscription.platform_code == platform_code,
            Subscription.sub_type == sub_type,
            Subscription.apply_date == apply_date,
            Subscription.status.in_(["pending", "confirmed"]),
        )
        .order_by(Subscription.id.asc())
        .all()
    )
    for candidate in candidates:
        key = compute_subscription_dedupe_key(
            portfolio_code=candidate.portfolio_code,
            investor_code=candidate.investor_code,
            platform_code=candidate.platform_code,
            sub_type=candidate.sub_type,
            apply_date=candidate.apply_date,
            amount=candidate.amount,
            shares=candidate.shares,
        )
        if key == target:
            return candidate
    return None
