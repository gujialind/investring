"""录入防重共享工具（#994 Phase A，扩展 #995 份额事件）。

自然键只在服务层查询、不落唯一约束；本模块集中定义「键如何量化/比较」，
供申赎、份额事件先行使用，后续现金转移在同一文件扩展。

Phase A 只做「先查再插」，并发窗口由 Phase B（#997 唯一索引）兜底。
"""
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.constants.share_change_events import (
    ACTIVE_SHARE_EVENT_STATUSES,
    DIVIDEND_EVENT_TYPES,
    FORCED_ADJUSTMENT_TYPE,
)
from app.models.share_change_event import ShareChangeEvent
from app.models.subscription import Subscription
from app.utils.quantize import quantize_amount, quantize_nav, quantize_shares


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


def _normalize_adjustment_leg(
    value: Optional[Decimal],
    column_quantizer,
    compare_quantizer,
) -> Optional[Decimal]:
    """把强制调整的单腿收口到「列标度 → 比较口径」，零腿统一为 None。

    - 创建路径可能原样写 ``cash_change`` 到 ``Numeric(15,4)``，而读取侧已带列标度；
      两侧都先按列标度量化，再折到分，避免 4 位半进位边界上 target/candidate 分叉。
    - UI 恒提交 ``0``、CLI 省略未填项时为 ``None``；同一「无该腿」必须得到同一键。
    """
    if value is None:
        return None
    normalized = compare_quantizer(column_quantizer(value))
    return None if normalized == 0 else normalized


def share_event_type_group(event_type: str) -> str:
    """把分红三类归一为 `dividend` 事件族，其余类型保持精确类型。

    分红方式（现金/再投资/待定）是同一笔分红的处理选择，不是新事件；
    拆分/合并/送股之间则必须精确区分。
    """
    return "dividend" if event_type in DIVIDEND_EVENT_TYPES else event_type


def compute_share_event_dedupe_key(
    *,
    portfolio_code: str,
    product_code: str,
    market: str,
    event_type: str,
    ex_date: date,
    platform_code: Optional[str] = None,
    shares_change: Optional[Decimal] = None,
    cash_change: Optional[Decimal] = None,
) -> tuple[
    str, str, str, str, date, Optional[str], Optional[Decimal], Optional[Decimal]
]:
    """返回份额事件自然键；仅 `forced_adjustment` 追加份额/金额维度。

    - 分红三类 → `dividend` 族；
    - `forced_adjustment` 同日可有多笔不同调账，份额/金额量化后参与比较；
    - 其余事件类型只用精确类型，不比较金额字段。
    - `platform_code=None`（基金级）原样保留；Phase A 在 Python 侧比较，
      Phase B 落唯一索引时需编码成非 NULL 字符串（MySQL 唯一索引不去重 NULL）。
    """
    group = share_event_type_group(event_type)
    adj_shares: Optional[Decimal] = None
    adj_cash: Optional[Decimal] = None
    if event_type == FORCED_ADJUSTMENT_TYPE:
        adj_shares = _normalize_adjustment_leg(
            shares_change, quantize_shares, quantize_shares
        )
        adj_cash = _normalize_adjustment_leg(cash_change, quantize_nav, quantize_amount)
    return (
        portfolio_code,
        product_code,
        market,
        group,
        ex_date,
        platform_code,
        adj_shares,
        adj_cash,
    )


def find_duplicate_share_event(
    db: Session,
    *,
    portfolio_code: str,
    product_code: str,
    market: str,
    event_type: str,
    ex_date: date,
    platform_code: Optional[str] = None,
    shares_change: Optional[Decimal] = None,
    cash_change: Optional[Decimal] = None,
) -> Optional[ShareChangeEvent]:
    """查找同自然键的 pending/confirmed 父事件；cancelled 与子记录不参与。

    刻意**不按 `event_source` 过滤**：自动检测创建的 `dividend_pending` 必须能被
    手工创建看见（#995/#1003 的共同前提）。查询先按事件族收窄，再在 Python 侧
    用同一键函数比较量化后的 Decimal，避免数据库 Numeric 标度读回差异。
    """
    target = compute_share_event_dedupe_key(
        portfolio_code=portfolio_code,
        product_code=product_code,
        market=market,
        event_type=event_type,
        ex_date=ex_date,
        platform_code=platform_code,
        shares_change=shares_change,
        cash_change=cash_change,
    )
    query = db.query(ShareChangeEvent).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        ShareChangeEvent.product_code == product_code,
        ShareChangeEvent.market == market,
        ShareChangeEvent.ex_date == ex_date,
        ShareChangeEvent.status.in_(ACTIVE_SHARE_EVENT_STATUSES),
        ShareChangeEvent.parent_event_id.is_(None),
    )
    if event_type in DIVIDEND_EVENT_TYPES:
        query = query.filter(ShareChangeEvent.event_type.in_(DIVIDEND_EVENT_TYPES))
    else:
        query = query.filter(ShareChangeEvent.event_type == event_type)
    if platform_code is None:
        query = query.filter(ShareChangeEvent.platform_code.is_(None))
    else:
        query = query.filter(ShareChangeEvent.platform_code == platform_code)

    candidates = query.order_by(ShareChangeEvent.id.asc()).all()
    for candidate in candidates:
        key = compute_share_event_dedupe_key(
            portfolio_code=candidate.portfolio_code,
            product_code=candidate.product_code,
            market=candidate.market,
            event_type=candidate.event_type,
            ex_date=candidate.ex_date,
            platform_code=candidate.platform_code,
            shares_change=candidate.shares_change,
            cash_change=candidate.cash_change,
        )
        if key == target:
            return candidate
    return None
