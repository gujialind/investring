"""录入防重共享工具（#994/#995/#996，Phase B #997 唯一键）。

本模块集中定义「键如何量化/比较/哈希」。Phase A 的可读查询继续保留；
Phase B 另将版本化 SHA-256 写入 ``dedupe_key``，供数据库唯一索引兜底并发。
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Callable, Iterator, NoReturn, Optional, TypeVar

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants.share_change_events import (
    ACTIVE_SHARE_EVENT_STATUSES,
    DIVIDEND_EVENT_TYPES,
    FORCED_ADJUSTMENT_TYPE,
)
from app.models.share_change_event import ShareChangeEvent
from app.models.subscription import Subscription
from app.models.trade import Trade
from app.utils.quantize import quantize_amount, quantize_nav, quantize_shares


T = TypeVar("T")
DEDUPE_INDEXES = {
    "uq_subscription_dedupe_key",
    "uq_share_change_event_dedupe_key",
    "uq_trade_dedupe_key",
}


def _hash_token(value: object) -> object:
    """把自然键值编码成无歧义 JSON 标量；Decimal 保留固定规范文本。"""
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, date):
        return {"__type__": "date", "value": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__type__": "decimal", "value": format(value, "f")}
    raise TypeError(f"unsupported dedupe key component: {type(value).__name__}")


def hash_dedupe_key(namespace: str, natural_key: tuple[object, ...]) -> str:
    """生成版本化稳定哈希；类型命名空间防止三类记录之间串键。"""
    payload = ["ir-dedupe-v1", namespace, *(_hash_token(v) for v in natural_key)]
    canonical = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def subscription_dedupe_hash(**kwargs) -> str:
    return hash_dedupe_key("sub", compute_subscription_dedupe_key(**kwargs))


def share_event_dedupe_hash(**kwargs) -> str:
    return hash_dedupe_key("sce", compute_share_event_dedupe_key(**kwargs))


def cash_transfer_dedupe_hash(**kwargs) -> str:
    return hash_dedupe_key("ct", compute_cash_transfer_dedupe_key(**kwargs))


def _integrity_error_text(exc: IntegrityError) -> str:
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", ()) or ()
    message = str(args[1]) if len(args) > 1 else str(orig or exc)
    return message


def is_dedupe_unique_violation(exc: IntegrityError, index_name: str) -> bool:
    """只识别本单哈希唯一索引的 1062/SQLite UNIQUE 冲突。

    MySQL 以错误码 1062 + 索引名双重限定；SQLite 测试库没有 MySQL errno，
    按实际索引/列名识别。其他唯一约束不得被误转成业务重复。
    """
    if index_name not in DEDUPE_INDEXES:
        raise ValueError(f"not a dedupe index: {index_name}")
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", ()) or ()
    errno = args[0] if args and isinstance(args[0], int) else None
    if errno not in (None, 1062):
        return False
    message = _integrity_error_text(exc)
    if errno == 1062:
        return index_name in message
    # SQLite: "UNIQUE constraint failed: subscription.dedupe_key"。
    table = {
        "uq_subscription_dedupe_key": "subscription",
        "uq_share_change_event_dedupe_key": "share_change_event",
        "uq_trade_dedupe_key": "trade",
    }[index_name]
    return errno is None and f"{table}.dedupe_key" in message


def find_dedupe_key_owner(db: Session, model: type[T], key: str) -> Optional[T]:
    """冲突后的当前读；MySQL 不加锁的一致性读可能看不到已提交赢家。"""
    # savepoint 回滚后，冲突对象仍是 dirty/pending；查询赢家前禁止 autoflush，
    # 否则会把刚失败的 INSERT/UPDATE 再执行一次并覆盖原始重复错误。
    with db.no_autoflush:
        query = db.query(model).filter(model.dedupe_key == key)
        if db.bind is not None and db.bind.dialect.name == "mysql":
            query = query.with_for_update()
        return query.first()


@contextmanager
def dedupe_write_scope(
    db: Session,
    *,
    index_name: str,
    raise_duplicate: Callable[[IntegrityError], NoReturn],
) -> Iterator[None]:
    """在 savepoint 内执行 ORM 变更并 flush，只转换本单唯一冲突。

    必须在 ``add``/``setattr`` **之前**进入作用域：SQLAlchemy 2.1 的
    ``begin_nested()`` 会先 autoflush 既有脏对象，若先改字段再开 savepoint，
    唯一冲突会绕过这里并使整个 Session 进入 PendingRollback。
    """
    sp = None
    try:
        # 显式 begin/commit，不用 `with`：1213 等错误可能已让 MySQL 回滚整个
        # 事务并撤销 savepoint，上下文退出时再 ROLLBACK 会以 1305 掩盖原始
        # 1213，使 router 的死锁重试无法识别。
        sp = db.begin_nested()
        yield
        db.flush()
        sp.commit()
    except IntegrityError as exc:
        if db.get_nested_transaction() is sp:
            sp.rollback()
        if not is_dedupe_unique_violation(exc, index_name):
            raise
        raise_duplicate(exc)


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


def release_cash_transfer_key(db: Session, group: Optional[str]) -> None:
    """整组两腿均 cancelled 时释放现金转移 sell key。

    裸 uuid 组才是平台间转移；``rebal_``/``sub_`` 等派生 CASH 腿从未写 key。
    半取消、缺腿或多腿结构不完整时保持 key，继续按 Phase A 活跃候选处理。
    """
    if not group or group.startswith(("rebal_", "sub_")):
        return
    legs = db.query(Trade).filter(
        Trade.transfer_group == group,
        Trade.product_code == "CASH",
    ).all()
    sells = [leg for leg in legs if leg.trade_type == "sell"]
    buys = [leg for leg in legs if leg.trade_type == "buy"]
    if len(sells) != 1 or len(buys) != 1:
        return
    if all(leg.status == "cancelled" for leg in (sells[0], buys[0])):
        sells[0].dedupe_key = None


def compute_cash_transfer_dedupe_key(
    *,
    portfolio_code: str,
    from_platform: str,
    to_platform: str,
    transfer_date: date,
    amount: Decimal,
) -> tuple[str, str, str, date, Decimal]:
    """现金转移自然键：方向按有序平台对，金额统一量化到分。

    `cross_day` 与 `notes` 不参与：前者只是到账时点，后者多数为空，
    都不能稳定标识同一笔转移。
    """
    return (
        portfolio_code,
        from_platform,
        to_platform,
        transfer_date,
        quantize_amount(amount),
    )


def find_duplicate_cash_transfer(
    db: Session,
    *,
    portfolio_code: str,
    from_platform: str,
    to_platform: str,
    transfer_date: date,
    amount: Decimal,
) -> Optional[tuple[Trade, Trade]]:
    """返回同自然键活跃转移的 ``(sell, buy)`` 双腿。

    候选 sell **包含 cancelled**：必须读到同组 buy 后才能判断整组是否已撤销。
    只有两腿都 cancelled 才放行；sell cancelled + buy 活跃的异常半取消组仍然
    阻塞。结构不完整、方向/金额不匹配，或属于 rebal_/sub_ 组的记录不命中。

    Phase A 仍是先查再插，并发窗口由 #997 的唯一索引兜底。
    """
    target = compute_cash_transfer_dedupe_key(
        portfolio_code=portfolio_code,
        from_platform=from_platform,
        to_platform=to_platform,
        transfer_date=transfer_date,
        amount=amount,
    )
    sells = (
        db.query(Trade)
        .filter(
            Trade.portfolio_code == portfolio_code,
            Trade.product_code == "CASH",
            Trade.market == "",
            Trade.trade_type == "sell",
            Trade.trade_date == transfer_date,
            Trade.platform_code == from_platform,
            Trade.transfer_group.isnot(None),
        )
        .order_by(Trade.id.asc())
        .all()
    )
    sells = [
        sell for sell in sells
        if sell.transfer_group
        and not sell.transfer_group.startswith(("rebal_", "sub_"))
    ]
    group_ids = {sell.transfer_group for sell in sells}
    if not group_ids:
        return None

    legs = (
        db.query(Trade)
        .filter(
            Trade.portfolio_code == portfolio_code,
            Trade.product_code == "CASH",
            Trade.transfer_group.in_(group_ids),
        )
        .order_by(Trade.id.asc())
        .all()
    )
    buys_by_group = {
        leg.transfer_group: leg
        for leg in legs
        if leg.trade_type == "buy" and leg.transfer_group is not None
    }

    for sell in sells:
        # group_ids 已排除 rebal_/sub_；这里只处理可能有 CASH buy 对手腿的组。
        buy = buys_by_group.get(sell.transfer_group)
        if buy is None or buy.platform_code != to_platform:
            continue
        sell_key = compute_cash_transfer_dedupe_key(
            portfolio_code=sell.portfolio_code,
            from_platform=sell.platform_code or "",
            to_platform=buy.platform_code or "",
            transfer_date=sell.trade_date,
            amount=sell.amount or Decimal("0"),
        )
        buy_amount = quantize_amount(buy.amount or Decimal("0"))
        if sell_key != target or buy_amount != target[-1]:
            continue
        if sell.status == "cancelled" and buy.status == "cancelled":
            continue
        return sell, buy
    return None
