"""
份额变动事件服务

将份额变动事件的校验、计算、确认拆分、取消/取消确认逻辑从路由层提取，
供 REST API、CLI、快照重算自动确认多处复用（消除 snapshot_service 反向依赖 router）。

service 层只抛领域异常（BusinessError/NotFoundError），不 import fastapi、不 commit。
"""
import logging
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import List, NamedTuple, Optional

from sqlalchemy.orm import Session

from app.models.share_change_event import ShareChangeEvent
from app.models.portfolio import Portfolio
from app.models.platform import Platform
from app.models.product import Product
from app.models.portfolio_position import PortfolioPosition
from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
from app.services.trading_utils import (
    is_trading_day,
    get_latest_snapshot_date,
    exchange_for_market,
    SSE_EXCHANGE,
)
from app.services.exceptions import BusinessError, NotFoundError
from app.services.nav_lookup import get_exact_unit_price
from app.services.null_guard import reject_explicit_nulls
from app.services.dedupe_guard import (
    find_duplicate_share_event,
    find_dedupe_key_owner,
    dedupe_write_scope,
    share_event_dedupe_hash,
)
from app.services.product_service import resolve_product_market
from app.services.reinvest_receivable import reinvest_dividend_amount
from app.services.audit_service import record_audit, _diff_fields
from app.constants.share_change_events import (
    DIVIDEND_EVENT_TYPES,
    FORCED_ADJUSTMENT_TYPE,
    PENDING_DIVIDEND_TYPE,
)
from app.constants.audit_actions import (
    ACTION_CREATE, ACTION_UPDATE, ACTION_CONFIRM, ACTION_UNCONFIRM,
    ACTION_CANCEL, ACTION_DELETE,
    RESOURCE_SHARE_CHANGE_EVENT,
)
from app.utils.business_time import business_today
from app.utils.quantize import quantize_amount, quantize_nav, quantize_shares

logger = logging.getLogger(__name__)

FUND_LEVEL_TYPES = {"share_split", "share_merge", "bonus_share"}
PLATFORM_LEVEL_TYPES = set(DIVIDEND_EVENT_TYPES) | {FORCED_ADJUSTMENT_TYPE}
# 场内（证券登记结算系统）份额只能现金分红，红利再投资只发生在场外登记份额（#744）
REINVEST_ALLOWED_MARKETS = {"CN_OTC", "HK_MUTUAL"}
MSG_DIVIDEND_METHOD_REQUIRED = "该分红事件尚未选择分红方式，请选择现金分红或红利再投资后预览并确认"
PENDING_DIVIDEND_EDIT_FIELDS = {"ex_date", "entitlement_date", "div_cash", "notes"}


@dataclass(frozen=True)
class DividendSelection:
    event_type: str
    cash_pay_date: Optional[date] = None
    share_confirm_date: Optional[date] = None

# 确认与预览共用的拒绝文案（#460 评审：单点定义，杜绝「同码不同消息」两侧漂移）
MSG_POSITION_SNAPSHOT_MISSING = "权益登记日持仓快照不存在"
MSG_FUND_LEVEL_NO_HOLDINGS = "权益登记日无持仓，无需确认"
MSG_REINVEST_ON_EXCHANGE = "场内份额只能现金分红，不支持红利再投资，请改录 cash_dividend"
MSG_REINVEST_NAV_NOT_POSITIVE = "再投资净值必须大于 0；净值未发布可留空，确认时自动取除息日净值"
MSG_DIV_CASH_NOT_POSITIVE = "每份分红金额必须大于 0"
# #765：同日登记/除息现金分红的到账日强制约束（拒绝文案单点，创建/更新/确认候选共用）
MSG_SAME_DAY_CASH_PAY_DATE_REQUIRED = (
    "同日登记/除息的现金分红必须指定晚于除息日的现金到账日"
    "（确认需要除息日快照做基数，到账日缺失或同日会互相等待）"
)
MSG_SAME_DAY_CASH_PAY_DATE_ORDER = "同日登记/除息的现金分红，现金到账日必须严格晚于除息日"
# #771：自动确认跳过「须补录」事件时给出的可操作指引（单点，供 snapshot_service 与测试引用）
MSG_DIV_CASH_BACKFILL_HINT = (
    "该事件的每份分红金额无效（为 0、负值或非数值），确认必然被拒绝；"
    "请在事件编辑页补录正确的 div_cash 后再确认，或改录为取消"
)


class EventFieldResult(NamedTuple):
    """事件变动的计算结果（纯数据，不挂 ORM 对象）。

    「份额类字段统一量化到 2 位、shares_after 与 shares_change 严格自洽」
    这组不变量由 compute_event_fields 单点定义——它只算不写，确认路径负责
    把结果写回事件（含审计 diff 语义），预览路径直接原样返回（issue #424）。
    `dividend_amount` 仅分红类有值（到分的红利金额），只供预览展示、不写回。
    """

    shares_change: Optional[Decimal]
    shares_after: Decimal
    cash_change: Optional[Decimal]
    dividend_amount: Optional[Decimal] = None


def dividend_div_cash_invalid(event_type: str, div_cash: Optional[Decimal]) -> bool:
    """分红类事件的 `div_cash` 是**显式非法值**（#764 的拒绝条件，#771 复用为跳过条件）。

    与 `_validate_dividend_div_cash` 同一判据，单点定义以免两侧漂移：NULL 返回 False——
    该列可空且「省略待人工补录」是既有口径，把缺失也判成非法会让补录前的行无法确认。

    非有限值（NaN/Inf）判为非法且**不抛异常**：有序比较 `Decimal("NaN") <= 0` 抛的是
    `InvalidOperation` 而非返回 False（与 `float('nan') <= 0` 不同），而本函数被
    `auto_confirm_after_snapshot` 在 `_auto_confirm_guarded` 的 savepoint **之外**调用，
    一条冒出的异常会直接掀掉整段自动确认。取数层（`tushare_client._div_cash_or_none`）
    已把上游 NaN 归一为 None，本条是防其他调用方传入的纵深。

    调用方：
    - `_validate_dividend_div_cash`：创建 / 更新 / 确认与预览三处拒绝；
    - `snapshot_service.auto_confirm_after_snapshot`：跳过这类存量脏行并给出补录指引，
      不再每次快照撞一次门禁、刷一条 `auto_confirm_failed`（#771）；
    - `task_runner._detect_dividends`：自动来源的「不建事件」判据（NULL 另由该处加挡）。
    """
    if event_type not in DIVIDEND_EVENT_TYPES or div_cash is None:
        return False
    value = Decimal(str(div_cash))
    return not value.is_finite() or value <= 0


def compute_event_fields(
    event_type: str,
    entitlement_shares: Optional[Decimal],
    *,
    ratio: Optional[Decimal] = None,
    div_cash: Optional[Decimal] = None,
    reinvest_nav: Optional[Decimal] = None,
    shares_change: Optional[Decimal] = None,
    cash_change: Optional[Decimal] = None,
) -> Optional[EventFieldResult]:
    """按 event_type 计算 shares_change/shares_after/cash_change（纯函数，issue #424）。

    确认（confirm_share_change_event / _confirm_fund_level_event）与确认预览
    （compute_share_change_event_preview）共用本实现，「预览 == 确认」由此保证；
    本函数**不修改任何 ORM 对象**，调用方自行决定写回或原样返回。

    规则：
    - cash_dividend：金额口径，`cash_change = quantize_amount(es × div_cash)`
    - reinvest_dividend：唯一「金额 → 份额」的类型——**红利金额先量化到分**，
      再按再投资净值折算份额（与 cash_dividend 同口径，亦与基金公司算法一致：
      先按分确定应得红利，再折算份额，issue #425）
    - share_split / share_merge：先量化 shares_after 再反算 shares_change（乘除产生新份额）
    - bonus_share / reinvest_dividend：先量化 shares_change 再用 es + shares_change 重算 shares_after
    - forced_adjustment：shares_change / cash_change 由用户直接填写，此处只量化；
      两者皆为空时返回 None（「无用户填报的变动量可预览」，确认路径先由
      _validate_adjustment_not_empty 拦截，预览路径同）

    份额类字段统一量化到 2 位（四舍五入），cash_change 是金额同样量化到 2 位（issue #94）。

    分红分支的 `div_cash` 非正即拒（#771 在计算单点兜底，与确认 preamble 同码同消息）：
    人工录入在创建/更新就挡了，但绕过服务层直造的存量行（tushare 检测器 #771 前的旧
    行为、历史缺陷）会带着 `div_cash <= 0` 走到这里，折出负向份额或负向现金。
    """
    if event_type == PENDING_DIVIDEND_TYPE:
        raise BusinessError("DIVIDEND_METHOD_REQUIRED", MSG_DIVIDEND_METHOD_REQUIRED)
    es = entitlement_shares or Decimal("0")
    _validate_dividend_div_cash(event_type, div_cash)
    if event_type == "cash_dividend":
        cash = quantize_amount(es * Decimal(str(div_cash or 0)))
        return EventFieldResult(
            shares_change=Decimal("0"),
            shares_after=es,
            cash_change=cash,
            dividend_amount=cash,
        )
    if event_type == "reinvest_dividend":
        # #744：调用方须先经 resolve_reinvest_nav 解析出正数净值；这里不再有任何回退
        # （原 `or 1` 把 0/NULL 静默当 1.0，按 1.0 折算出偏大的份额）
        if reinvest_nav is None or Decimal(str(reinvest_nav)) <= 0:
            raise BusinessError("INVALID_PARAM", MSG_REINVEST_NAV_NOT_POSITIVE)
        # issue #425：红利金额先量化到分（与 cash_dividend 同口径，亦与基金公司算法一致：
        # 先按「分」确定应得红利，再按再投资净值折算份额）。跳过这一步会把
        # 「金额量化损失（< 0.005 元）」带进份额，跨四舍五入边界时差 0.01 份。
        # #743：口径单点在 reinvest_receivable——除息日记的应收金额必须与这里
        # 折算份额所用的金额逐分相等，否则市值在应收转份额那天出现缺口。
        dividend_amount = reinvest_dividend_amount(es, div_cash)
        new_shares = quantize_shares(dividend_amount / Decimal(str(reinvest_nav)))
        return EventFieldResult(
            shares_change=new_shares,
            shares_after=es + new_shares,
            cash_change=Decimal("0"),
            dividend_amount=dividend_amount,
        )
    if event_type == "share_split":
        shares_after = quantize_shares(es * Decimal(str(ratio or 1)))
        return EventFieldResult(
            shares_change=shares_after - es, shares_after=shares_after, cash_change=Decimal("0")
        )
    if event_type == "share_merge":
        shares_after = quantize_shares(es / Decimal(str(ratio or 1)))
        return EventFieldResult(
            shares_change=shares_after - es, shares_after=shares_after, cash_change=Decimal("0")
        )
    if event_type == "bonus_share":
        new_shares = quantize_shares(es * Decimal(str(ratio or 0)))
        return EventFieldResult(
            shares_change=new_shares,
            shares_after=es + new_shares,
            cash_change=Decimal("0"),
        )
    if event_type == FORCED_ADJUSTMENT_TYPE:
        # issue #263：shares_change / cash_change 是用户直填值（唯一存处）
        if shares_change is None and cash_change is None:
            return None
        # **未填写的一项保持 None，绝不折成 0**（与重构前逐字一致）：快照的事件应用
        # 循环以 `event.shares_change is None` 判定「纯现金调整」并跳过份额段
        # （snapshot_service），若把 None 折成 Decimal("0")，对 CASH 产品的合法纯现金
        # 调整会被现金行守卫误杀为 POSITION_NOT_FOUND。
        return EventFieldResult(
            shares_change=(
                quantize_shares(Decimal(str(shares_change))) if shares_change is not None else None
            ),
            shares_after=es,
            cash_change=(
                quantize_amount(Decimal(str(cash_change))) if cash_change is not None else None
            ),
        )
    # 未知类型：维持重构前「不计算、不写字段」的行为（event_type 是自由字符串，
    # 无创建期白名单；此处新增拒绝会改变既有记录的确认行为），返回 None 由调用方跳过
    return None


ENTITLEMENT_SOURCE_SNAPSHOT = "snapshot"
ENTITLEMENT_SOURCE_MISSING_SNAPSHOT = "missing_snapshot"
ENTITLEMENT_SOURCE_POSITION_NOT_FOUND = "position_not_found"


@dataclass(frozen=True)
class EntitlementSharesResult:
    """登记日权益份额只读查询结果（#999）。

    `source` / `missing_reason` 与只读 API 响应同值；确认/预览适配层
    `resolve_entitlement_shares` 仍按 source 抛既有 BusinessError，
    路由不再靠捕获异常模拟正常响应。
    """

    entitlement_date: date
    as_of: Optional[date]
    entitlement_shares: Optional[Decimal]
    snapshot_found: bool
    position_found: bool
    source: str
    missing_reason: Optional[str]
    position_count: int


def _entitlement_snapshot_exists(
    db: Session, portfolio_code: str, entitlement_date: date
) -> bool:
    """权益登记日持仓快照整体存在性探针（刻意 market 无关，#461）。"""
    return db.query(PortfolioPosition).filter(
        PortfolioPosition.portfolio_code == portfolio_code,
        PortfolioPosition.snapshot_date == entitlement_date,
    ).first() is not None


def _missing_snapshot_result(entitlement_date: date) -> EntitlementSharesResult:
    return EntitlementSharesResult(
        entitlement_date=entitlement_date,
        as_of=None,
        entitlement_shares=None,
        snapshot_found=False,
        position_found=False,
        source=ENTITLEMENT_SOURCE_MISSING_SNAPSHOT,
        missing_reason="MISSING_POSITION_SNAPSHOT",
        position_count=0,
    )


def _snapshot_value_result(
    entitlement_date: date, shares: Decimal, *, position_found: bool, position_count: int
) -> EntitlementSharesResult:
    return EntitlementSharesResult(
        entitlement_date=entitlement_date,
        as_of=entitlement_date,
        entitlement_shares=quantize_shares(shares),
        snapshot_found=True,
        position_found=position_found,
        source=ENTITLEMENT_SOURCE_SNAPSHOT,
        missing_reason=None,
        position_count=position_count,
    )


def _require_entitlement_snapshot(db: Session, event: ShareChangeEvent) -> None:
    """权益登记日持仓快照存在性探针（确认与预览共用单点，MISSING_POSITION_SNAPSHOT）。

    惰性设计：只在持仓查询未命中时由 resolve_entitlement_shares /
    _confirm_fund_level_event 调用——命中路径零额外查询（#460 评审：「探针 +
    重查」的双查询模式让每次预览对同一数据两次往返）。
    刻意 **market 无关**（#461）：判定「该组合该日持仓快照整体是否存在」，
    market 维度的命中由调用方带 market 的过滤查询承担，此处不得加 market。
    """
    if not _entitlement_snapshot_exists(db, event.portfolio_code, event.entitlement_date):
        raise BusinessError("MISSING_POSITION_SNAPSHOT", MSG_POSITION_SNAPSHOT_MISSING)


def query_entitlement_shares(
    db: Session,
    *,
    portfolio_code: str,
    product_code: str,
    market: str,
    entitlement_date: date,
    platform_code: Optional[str] = None,
    event_type: Optional[str] = None,
) -> EntitlementSharesResult:
    """按精确登记日快照计算权益份额（确认/预览与只读端点共用的唯一查询实现，#999）。

    严格使用 `snapshot_date == entitlement_date`，禁止回退最近可用快照。
    平台级/基金级由 `platform_code` 是否为空判定（与 resolve_entitlement_shares
    原分支一致）；`forced_adjustment` 特例仅在显式 platform_code 时生效。
    缺快照优先于 forced 无持仓行（无快照即可证明持仓缺失原因）。
    """
    platform_code = platform_code or None
    if platform_code is None:
        # 基金级事件：market 下各平台 shares > 0 之和
        positions = db.query(PortfolioPosition).filter(
            PortfolioPosition.portfolio_code == portfolio_code,
            PortfolioPosition.product_code == product_code,
            PortfolioPosition.market == market,
            PortfolioPosition.snapshot_date == entitlement_date,
            PortfolioPosition.shares > 0,
        ).all()
        if positions:
            total = sum(
                (Decimal(str(pos.shares or 0)) for pos in positions), Decimal("0")
            )
            return _snapshot_value_result(
                entitlement_date, total, position_found=True, position_count=len(positions)
            )
        if not _entitlement_snapshot_exists(db, portfolio_code, entitlement_date):
            return _missing_snapshot_result(entitlement_date)
        return _snapshot_value_result(
            entitlement_date, Decimal("0"), position_found=False, position_count=0
        )

    # 平台级事件：按 (market, platform_code) 过滤读取（#461：唯一约束含 market，
    # 缺 market 时 LOF 双市场同平台会任取一行、按错误市场的份额计算）
    position = db.query(PortfolioPosition).filter(
        PortfolioPosition.portfolio_code == portfolio_code,
        PortfolioPosition.product_code == product_code,
        PortfolioPosition.market == market,
        PortfolioPosition.platform_code == platform_code,
        PortfolioPosition.snapshot_date == entitlement_date,
    ).first()
    if position:
        return _snapshot_value_result(
            entitlement_date,
            Decimal(str(position.shares or 0)),
            position_found=True,
            position_count=1,
        )
    if not _entitlement_snapshot_exists(db, portfolio_code, entitlement_date):
        return _missing_snapshot_result(entitlement_date)
    if event_type == FORCED_ADJUSTMENT_TYPE:
        return EntitlementSharesResult(
            entitlement_date=entitlement_date,
            as_of=entitlement_date,
            entitlement_shares=None,
            snapshot_found=True,
            position_found=False,
            source=ENTITLEMENT_SOURCE_POSITION_NOT_FOUND,
            missing_reason="POSITION_NOT_FOUND",
            position_count=0,
        )
    return _snapshot_value_result(
        entitlement_date, Decimal("0"), position_found=False, position_count=0
    )


def get_entitlement_shares(
    db: Session,
    *,
    portfolio_code: str,
    product_code: str,
    market: str,
    entitlement_date: date,
    platform_code: Optional[str] = None,
    event_type: Optional[str] = None,
) -> EntitlementSharesResult:
    """新建事件弹窗的登记日权益份额只读查询（#999）。

    仅做资源/分级校验后委托同一查询实现，不写库、不 commit/flush、不触发同步。
    未来日/非交易日无当天快照不做 422，统一返回 missing_snapshot。
    """
    platform_code = platform_code or None
    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise NotFoundError("NOT_FOUND", "组合不存在")
    from app.services.portfolio_service import assert_nav_portfolio  # issue #905 类型闸门
    assert_nav_portfolio(portfolio)

    if not db.query(Product).filter(
        Product.code == product_code, Product.market == market
    ).first():
        details = {"product_code": product_code, "market": market}
        other_markets = sorted(
            row[0] or ""
            for row in db.query(Product.market)
            .filter(Product.code == product_code)
            .all()
        )
        if other_markets:
            details["available_markets"] = other_markets
        raise NotFoundError(
            "NOT_FOUND", f"产品 {product_code}({market}) 不存在", details=details
        )

    if event_type in PLATFORM_LEVEL_TYPES:
        if not platform_code:
            raise BusinessError(
                "PLATFORM_REQUIRED",
                f"{event_type} 为平台级事件，必须指定 platform_code",
            )
    elif event_type in FUND_LEVEL_TYPES:
        if platform_code:
            raise BusinessError(
                "PLATFORM_NOT_ALLOWED",
                f"{event_type} 为基金级事件，不应指定 platform_code",
            )

    return query_entitlement_shares(
        db,
        portfolio_code=portfolio_code,
        product_code=product_code,
        market=market,
        entitlement_date=entitlement_date,
        platform_code=platform_code,
        event_type=event_type,
    )


def resolve_entitlement_shares(db: Session, event: ShareChangeEvent) -> Decimal:
    """读取事件的权益登记日权益份额（确认与预览共用口径，issue #424）。

    快照存在、但按口径无命中持仓行时返回 0——与确认路径现状一致，
    不在此处新增「无持仓即拒绝」的语义（forced_adjustment 的精查是例外，见 Raises）。
    持仓口径均以 `event.market` 为边界（issue #461）：基金级取 `event.market` 下
    各平台 `shares > 0` 之和，平台级按 `(market, platform_code)` 读行——LOF
    一码多市场时不得跨市场聚合或任取一行。

    Raises:
        BusinessError: MISSING_POSITION_SNAPSHOT——权益登记日持仓快照不存在
            （惰性探针，仅持仓查询未命中时触发，与确认路径同码同消息）；
            POSITION_NOT_FOUND——forced_adjustment 在权益登记日无
            (产品, market, 平台) 持仓行（issue #278：LOF market 误填提前快失败；
            探针先于精查，快照缺失时优先报 MISSING_POSITION_SNAPSHOT）
    """
    result = query_entitlement_shares(
        db,
        portfolio_code=event.portfolio_code,
        product_code=event.product_code,
        market=event.market,
        entitlement_date=event.entitlement_date,
        platform_code=event.platform_code,
        event_type=event.event_type,
    )
    if result.source == ENTITLEMENT_SOURCE_MISSING_SNAPSHOT:
        raise BusinessError("MISSING_POSITION_SNAPSHOT", MSG_POSITION_SNAPSHOT_MISSING)
    if result.source == ENTITLEMENT_SOURCE_POSITION_NOT_FOUND:
        raise BusinessError(
            "POSITION_NOT_FOUND",
            f"权益登记日 {event.entitlement_date} 无对应持仓 "
            f"{event.product_code}({event.market}) 平台 {event.platform_code}，"
            f"请核对产品/市场/平台",
        )
    assert result.entitlement_shares is not None
    return result.entitlement_shares


def resolve_reinvest_nav(db: Session, event: ShareChangeEvent) -> Optional[Decimal]:
    """解析红利再投资净值（确认与预览共用单点，#744）。

    数据源净值优先：恒取 `price_record` 中 `ex_date` 当日净值（与场外调仓确认的
    严格取价同口径，不向前回退）；事件上的 `reinvest_nav` 非空时只作一致性校验，
    两侧经 `quantize_nav` 归一后精确比较，不覆盖数据源值。非 reinvest 返回 None。
    0/负数的存量脏值已由 `_validate_confirm_preconditions` 先行拒绝。

    Raises:
        BusinessError: MISSING_NAV——除息日净值未同步；
            PRICE_NAV_MISMATCH——手填净值与除息日净值不一致
    """
    if event.event_type != "reinvest_dividend":
        return None
    source_nav = get_exact_unit_price(db, event.product_code, event.market, event.ex_date)
    if source_nav is None:
        raise BusinessError(
            "MISSING_NAV",
            f"产品{event.product_code}在除息日{event.ex_date}的净值尚未同步，无法计算红利再投资份额",
            details={
                "event_id": event.id,
                "product_code": event.product_code,
                "market": event.market,
                "nav_date": event.ex_date.isoformat(),
            },
        )
    source_nav = quantize_nav(source_nav)
    if event.reinvest_nav is not None:
        input_nav = quantize_nav(event.reinvest_nav)
        if input_nav != source_nav:
            raise BusinessError(
                "PRICE_NAV_MISMATCH",
                f"再投资净值({input_nav})与除息日{event.ex_date}净值({source_nav})不一致，"
                f"请核对后修改，或清空再投资净值直接取数据源净值",
                details={
                    "event_id": event.id,
                    "nav_date": event.ex_date.isoformat(),
                    "input_nav": float(input_nav),
                    "source_nav": float(source_nav),
                },
            )
    return source_nav


def apply_event_fields(event: ShareChangeEvent) -> None:
    """把 compute_event_fields 的结果写回事件对象（唯一写回点，issue #424）。

    仅确认路径调用——写回是**刻意**的：`record_audit` 的 diff（`_diff_fields`）读事件
    当前字段，值必须落在对象上才进得了审计载荷与库；预览路径不得调用本函数，
    否则 pending 对象被改后列表行会显示未落库的预览值（#424 引入预览时的核心约束）。

    forced_adjustment 双空时 compute_event_fields 返回 None，此时不写回任何字段
    （确认路径的前置校验已先拦截双空）。

    **forced_adjustment 的两项语义**（与重构前逐字一致，#263/#424）：
    - `shares_change` / `cash_change` 为空时**不写回**（保持 None）——快照的事件应用循环
      以 `event.shares_change is None` 判定「纯现金调整」并跳过份额段，折成 0 会让
      对 CASH 产品的合法纯现金调整被现金行守卫误杀（snapshot_service）；
    - `shares_after` 恒不写回：它是用户直填的「调整后余额」（与 shares_change 同为用户
      输入、unconfirm 同样不清空），照「es + shares_change」推导既会覆盖用户输入，
      也会让纯现金调整凭空获得一个 shares_after。
    """
    result = compute_event_fields(
        event.event_type,
        event.entitlement_shares,
        ratio=event.ratio,
        div_cash=event.div_cash,
        reinvest_nav=event.reinvest_nav,
        shares_change=event.shares_change,
        cash_change=event.cash_change,
    )
    if result is None:
        return
    if result.shares_change is not None:
        event.shares_change = result.shares_change
    if event.event_type != FORCED_ADJUSTMENT_TYPE:
        event.shares_after = result.shares_after
    if result.cash_change is not None:
        event.cash_change = result.cash_change


def _prepare_confirmation_event(
    db: Session, event: ShareChangeEvent, selection: Optional[DividendSelection]
) -> ShareChangeEvent:
    if event.status != "pending":
        raise BusinessError("INVALID_STATUS", "仅 pending 状态可确认")
    candidate = ShareChangeEvent(**{
        column.key: getattr(event, column.key)
        for column in ShareChangeEvent.__table__.columns
    })
    if selection is not None:
        if (
            event.event_type not in DIVIDEND_EVENT_TYPES
            or event.parent_event_id is not None
            or not event.platform_code
            or selection.event_type not in {"cash_dividend", "reinvest_dividend"}
        ):
            raise BusinessError("INVALID_PARAM", "仅独立平台级分红事件可选择现金分红或红利再投资")
        if event.event_type == PENDING_DIVIDEND_TYPE:
            _validate_pending_dividend_shape(event)
            if event.div_cash is None:
                raise BusinessError(
                    "INVALID_PARAM", "待定分红须补录正数的每份分红金额后再确认",
                    details={"field": "div_cash"},
                )
        updates = {
            "event_type": selection.event_type,
            "cash_pay_date": selection.cash_pay_date,
            "share_confirm_date": selection.share_confirm_date,
            "reinvest_nav": (
                event.reinvest_nav
                if event.event_type == selection.event_type == "reinvest_dividend"
                else None
            ),
        }
        _, changes = _diff_fields(event, updates)
        # #766：同日 pending 的派生在途正由本次确认消化（确认写库金额与派生同源，
        # 不改变已生成快照），故确认/预览对它跳过应收守卫；改/取消/删除仍被拦。
        _is_same_day_pending = (
            event.event_type == PENDING_DIVIDEND_TYPE
            and event.entitlement_date == event.ex_date
        )
        if changes and not _is_same_day_pending:
            _require_receivable_not_snapshotted(db, event)
        # #784：确认/预览候选的日期校验按事件落库市场日历（HK_MUTUAL→HKEX，其余→SSE）
        # 确认日校验先于到账日（与创建同序）：类型不匹配的字段错优先报
        _validate_share_confirm_date(
            db, selection.event_type, event.ex_date, selection.share_confirm_date,
            exchange=exchange_for_market(event.market),
        )
        # #765：候选为同日登记/除息的现金分红时，到账日强制约束按事件现值登记日判
        _validate_cash_pay_date(
            selection.event_type, event.ex_date, selection.cash_pay_date,
            event.entitlement_date,
        )
        if set(changes) & {"event_type", "cash_pay_date", "share_confirm_date"}:
            _validate_event_dates(
                db, event.portfolio_code, selection.event_type,
                event.ex_date, event.entitlement_date,
                selection.share_confirm_date,
                exchange=exchange_for_market(event.market),
                # #766：同日 pending 的除息日快照由闸门特判放行、正是确认的基数
                # 快照，「晚于最新快照日」的创建期规则不该拦对它的确认。
                allow_snapshot_overlap=_is_same_day_pending,
            )
        for field, value in updates.items():
            setattr(candidate, field, value)
        for field in ("entitlement_shares", "shares_before", "shares_change", "shares_after", "cash_change"):
            setattr(candidate, field, None)
    _validate_confirm_preconditions(db, candidate)
    return candidate


def compute_share_change_event_preview(
    db: Session, event: ShareChangeEvent, *, selection: Optional[DividendSelection] = None
) -> dict:
    """确认前预览事件变动量（纯计算，不落库），与真实确认共用同一实现（issue #424）。

    只做查询与计算：**不修改 event 对象、不 flush/commit、不产审计**。confirm 路径
    写回落库，本函数把同一份计算结果原样返回，据此保证「预览 == 确认」。

    Returns:
        {"event_type": str, "cash_effective_date": date, "share_effective_date": date,
         "entitlement_shares": Decimal, "shares_change": Decimal|None,
         "shares_after": Decimal|None, "cash_change": Decimal|None,
         "div_cash": Decimal|None, "dividend_amount": Decimal|None,
         "reinvest_nav": Decimal|None, "nav_date": date|None}
        —— 前三键（#775）是**本次候选**的类型与实际生效日（无候选时即记录现值），
        读取方不得拿列表旧类型解释计算值；
        —— forced_adjustment 双空时三个变动字段为 None（与确认同一拒绝口径）；
        forced_adjustment 的 shares_after 恒为 None——确认路径不把该字段纳入计算写回
        （见 apply_event_fields），预览照实回 None，不编造确认不会产生的值；
        div_cash / dividend_amount 仅分红类有值，reinvest_nav / nav_date 仅 reinvest
        有值（#744：取 resolve_reinvest_nav 的解析值，即确认将回写的值）

    Raises:
        BusinessError: INVALID_STATUS——非 pending（与确认同一条消息）；
            DIVIDEND_METHOD_REQUIRED——待定分红未提供候选（与确认同码同消息）；
            EMPTY_ADJUSTMENT / SHARES_CHANGE_ON_CASH_PRODUCT / INVALID_PARAM /
            MISSING_POSITION_SNAPSHOT / POSITION_NOT_FOUND / MISSING_NAV /
            PRICE_NAV_MISMATCH——全部与确认路径同源同码同消息
    """
    event = _prepare_confirmation_event(db, event, selection)

    entitlement_shares = resolve_entitlement_shares(db, event)
    if event.platform_code is None and entitlement_shares == 0:
        # 基金级事件在权益登记日无任何 shares > 0 持仓时确认会失败
        # （_confirm_fund_level_event 抛 ValueError → MISSING_POSITION_SNAPSHOT）。
        # 预览若照常返回 0/0.00 就是「假预览」：看着能确认、点下去才炸。
        # 文案与确认路径共用同一常量（#460 评审：原两侧同码不同消息）
        raise BusinessError("MISSING_POSITION_SNAPSHOT", MSG_FUND_LEVEL_NO_HOLDINGS)
    reinvest_nav = resolve_reinvest_nav(db, event)
    result = compute_event_fields(
        event.event_type,
        entitlement_shares,
        ratio=event.ratio,
        div_cash=event.div_cash,
        reinvest_nav=reinvest_nav,
        shares_change=event.shares_change,
        cash_change=event.cash_change,
    )
    is_forced_adjustment = event.event_type == FORCED_ADJUSTMENT_TYPE
    is_dividend = event.event_type in ("cash_dividend", "reinvest_dividend")

    # 刻意不复刻创建期的平台覆盖校验（check_platform_coverage）：那是「录入完整性」
    # 规则而非状态门，塞进只读预览会与确认路径行为分叉（#424）
    return {
        "event_type": event.event_type,
        "cash_effective_date": event.cash_effective_date,
        "share_effective_date": event.share_effective_date,
        "entitlement_shares": entitlement_shares,
        "shares_change": result.shares_change if result else None,
        "shares_after": (
            None if (result is None or is_forced_adjustment) else result.shares_after
        ),
        "cash_change": result.cash_change if result else None,
        "div_cash": event.div_cash if is_dividend else None,
        "dividend_amount": result.dividend_amount if result else None,
        "reinvest_nav": reinvest_nav,
        "nav_date": event.ex_date if reinvest_nav is not None else None,
    }


# issue #279：现金型/在途虚拟产品（product_type 口径，种子/迁移 0006），
# 份额变动不得作用于非净值型资产（cash_amount IS NOT NULL 行）
CASH_LIKE_PRODUCT_TYPES = {"CASH", "IN_TRANSIT"}
# 确认时结构上必然产生份额变动的事件类型（compute_event_fields 由基数/比例推导，
# 与用户是否显式填写 shares_change 无关）
STRUCTURAL_SHARE_TYPES = {"share_split", "share_merge", "bonus_share", "reinvest_dividend"}


def _validate_adjustment_not_empty(
    event_type: str,
    shares_change: Optional[Decimal],
    cash_change: Optional[Decimal],
) -> None:
    """issue #279：forced_adjustment 必须至少填写一项，否则确认后零效果且无告警。"""
    if event_type == FORCED_ADJUSTMENT_TYPE and shares_change is None and cash_change is None:
        raise BusinessError(
            "EMPTY_ADJUSTMENT",
            "forced_adjustment 必须至少填写 shares_change / cash_change 之一",
        )


def _validate_product_allows_shares_change(
    db: Session,
    product_code: Optional[str],
    market: Optional[str],
    event_type: str,
    shares_change: Optional[Decimal],
) -> None:
    """issue #279：现金型/在途产品不得承载份额变动。

    STRUCTURAL_SHARE_TYPES 无条件拒绝（确认时必产生份额变动）；
    其余类型（含 forced_adjustment）在显式填写 shares_change 时拒绝。
    产品不存在时放行（维持既有行为，不引入新的存在性校验）。
    """
    if product_code is None:
        return
    query = db.query(Product).filter(Product.code == product_code)
    if market is not None:
        query = query.filter(Product.market == market)
    product_types = {row.product_type for row in query.all()}
    if not (product_types & CASH_LIKE_PRODUCT_TYPES):
        return
    if event_type in STRUCTURAL_SHARE_TYPES or shares_change is not None:
        raise BusinessError(
            "SHARES_CHANGE_ON_CASH_PRODUCT",
            f"{product_code} 为现金型/在途虚拟产品，不接受份额变动",
        )


def _validate_reinvest_input(
    event_type: str, market: Optional[str], reinvest_nav: Optional[Decimal]
) -> None:
    """#744：红利再投资仅限场外登记份额；再投资净值可留空，显式值必须为正。

    创建、更新（合并后值）、确认三处同口径；其他类型不校验——前端历史上对所有
    类型都提交 `reinvest_nav: 0`，对非 reinvest 拒绝会误伤正常录入。
    """
    if event_type != "reinvest_dividend":
        return
    if market not in REINVEST_ALLOWED_MARKETS:
        raise BusinessError(
            "INVALID_PARAM", MSG_REINVEST_ON_EXCHANGE,
            details={"field": "market", "value": market},
        )
    if reinvest_nav is not None and Decimal(str(reinvest_nav)) <= 0:
        raise BusinessError(
            "INVALID_PARAM", MSG_REINVEST_NAV_NOT_POSITIVE,
            details={"field": "reinvest_nav", "value": float(reinvest_nav)},
        )


def _validate_dividend_div_cash(event_type: str, div_cash: Optional[Decimal]) -> None:
    """#764：分红类事件的每份分红金额，显式值必须为正（判据见 `dividend_div_cash_invalid`）。

    创建、更新（合并后值）、确认与预览共用，`compute_event_fields` 在计算单点再兜一次
    （#771）。`0` 会落一条「0 份额 / 0 现金」的空事件污染列表与统计，负数会让
    compute_event_fields 折出负向份额（再投资）或负向现金（现金分红），成本摊薄与
    收益方向随之反转。

    省略（None）保持既有行为：`div_cash` 是可空列，人工录入允许「先建事件、金额待补」，
    在确认侧拒绝缺失值会把「补录后可确认」变成确认失败。（历史上 tushare 分红检测也
    靠这条放行缺失值——#771 起检测器不再建缺失/非正金额的事件，该后门已封。）

    非分红类不校验：前端历史上对所有类型都提交 `div_cash: 0`（同 reinvest_nav），
    对拆分/合并/送股/强制调整拒绝会误伤正常录入。
    """
    if dividend_div_cash_invalid(event_type, div_cash):
        raise BusinessError(
            "INVALID_PARAM", MSG_DIV_CASH_NOT_POSITIVE,
            details={"field": "div_cash", "value": float(div_cash)},
        )


def _validate_pending_dividend_shape(event: ShareChangeEvent) -> None:
    if event.event_type != PENDING_DIVIDEND_TYPE:
        return
    for field in (
        "cash_pay_date", "share_confirm_date", "reinvest_nav", "ratio",
        "entitlement_shares", "shares_before", "shares_change", "shares_after",
        "cash_change", "cash_product_code", "parent_event_id",
    ):
        if getattr(event, field) is not None:
            raise BusinessError(
                "INVALID_PARAM", "待定分红不能填写方式专属字段或计算值，请在确认时选择分红方式",
                details={"field": field},
            )


def _validate_confirm_preconditions(db: Session, event: ShareChangeEvent) -> None:
    """确认与确认预览共用的前置校验序列（#424；#460 评审抽公共 preamble）。

    「预览 == 确认」要求两条路径的前置拒绝同序、同码、同消息——新增/调整确认
    前置时改此一处，两路径同时生效，杜绝静默分叉。含：状态门 + #279 双校验
    （forced_adjustment 双空、现金型产品份额变动；确认侧兜底防存量脏数据或
    绕过创建/更新入口直造的记录）。权益登记日快照存在性探针不在此——它内聚在
    resolve_entitlement_shares / _confirm_fund_level_event 的未命中分支
    （惰性探针，命中零额外查询，见 _require_entitlement_snapshot）。
    """
    if event.status != "pending":
        raise BusinessError("INVALID_STATUS", "仅 pending 状态可确认")
    if event.event_type == PENDING_DIVIDEND_TYPE:
        raise BusinessError("DIVIDEND_METHOD_REQUIRED", MSG_DIVIDEND_METHOD_REQUIRED)
    _validate_adjustment_not_empty(
        event.event_type, event.shares_change, event.cash_change
    )
    _validate_product_allows_shares_change(
        db, event.product_code, event.market, event.event_type, event.shares_change
    )
    _validate_reinvest_input(event.event_type, event.market, event.reinvest_nav)
    _validate_dividend_div_cash(event.event_type, event.div_cash)


def check_platform_coverage(
    db: Session,
    *,
    portfolio_code: str,
    product_code: str,
    market: str,
    entitlement_date: date,
    ex_date: date,
    platform_code: Optional[str],
) -> List[str]:
    """检查同 `(product_code, market)`、同 ex_date 的平台级事件是否覆盖
    该市场下所有有持仓的平台。返回未覆盖的平台列表（空列表表示全覆盖）。

    issue #461：两侧查询都以 market 为边界——LOF 一码多市场时，另一市场的
    持仓不应被要求覆盖（假阳性 422），另一市场已录事件也不得算作已覆盖（假阴性）。
    """
    positions = db.query(PortfolioPosition.platform_code).filter(
        PortfolioPosition.portfolio_code == portfolio_code,
        PortfolioPosition.product_code == product_code,
        PortfolioPosition.market == market,
        PortfolioPosition.snapshot_date == entitlement_date,
        PortfolioPosition.shares > 0,
    ).distinct().all()
    held_platforms = {p[0] for p in positions if p[0]}

    existing = db.query(ShareChangeEvent.platform_code).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        ShareChangeEvent.product_code == product_code,
        ShareChangeEvent.market == market,
        ShareChangeEvent.ex_date == ex_date,
        ShareChangeEvent.status != "cancelled",
        ShareChangeEvent.platform_code.isnot(None),
    ).distinct().all()
    covered = {p[0] for p in existing if p[0]}
    if platform_code:
        covered.add(platform_code)

    return list(held_platforms - covered)


def _confirm_fund_level_event(db: Session, event: ShareChangeEvent) -> None:
    """基金级事件确认：在 `event.market` 范围内按平台拆子记录。
    供 confirm_share_change_event 和 auto_confirm_after_snapshot 共用。

    issue #461：持仓查询必须带 market——LOF 一码多市场时两市场持仓是独立行，
    跨市场摊派会让子记录 market/platform 错位（快照按 (产品, market, 平台)
    精确匹配 → 同平台份额错摊、跨平台 POSITION_NOT_FOUND）。
    """
    all_positions = db.query(PortfolioPosition).filter(
        PortfolioPosition.portfolio_code == event.portfolio_code,
        PortfolioPosition.product_code == event.product_code,
        PortfolioPosition.market == event.market,
        PortfolioPosition.snapshot_date == event.entitlement_date,
        PortfolioPosition.shares > 0,
    ).all()

    if not all_positions:
        # 惰性探针：快照缺失报 MISSING_POSITION_SNAPSHOT（BusinessError 直传，
        # 不经 ValueError 包装）；快照存在才是「无持仓」——文案与预览共用常量
        _require_entitlement_snapshot(db, event)
        raise ValueError(MSG_FUND_LEVEL_NO_HOLDINGS)

    total_shares = Decimal("0")
    now = datetime.now()
    # #37 savepoint：子记录拆分失败回滚 savepoint，不影响外层事务
    sp = db.connection().begin_nested()
    try:
        for pos in all_positions:
            platform_shares = Decimal(str(pos.shares or 0))
            total_shares += platform_shares
            child = ShareChangeEvent(
                portfolio_code=event.portfolio_code,
                product_code=event.product_code,
                market=event.market,
                event_type=event.event_type,
                ex_date=event.ex_date,
                entitlement_date=event.entitlement_date,
                platform_code=pos.platform_code,
                event_source=event.event_source,
                parent_event_id=event.id,
                entitlement_shares=platform_shares,
                shares_before=platform_shares,
                ratio=event.ratio,
                div_cash=event.div_cash,
                reinvest_nav=event.reinvest_nav,
                status="confirmed",
                confirmed_at=now,
            )
            apply_event_fields(child)
            db.add(child)
        db.flush()
        sp.commit()
    except Exception:
        sp.rollback()
        raise

    # 父记录设汇总值
    event.entitlement_shares = total_shares
    event.shares_before = total_shares
    apply_event_fields(event)
    event.status = "confirmed"
    event.confirmed_at = now


def _validate_event_dates(
    db: Session,
    portfolio_code: str,
    event_type: str,
    ex_date: date,
    entitlement_date: date,
    share_confirm_date: Optional[date] = None,
    *,
    exchange: str = SSE_EXCHANGE,
    allow_snapshot_overlap: bool = False,
) -> None:
    """校验事件日期：均为交易日、除息日不早于权益登记日、晚于最新快照日。

    创建与更新（pending 改日期）共用，保证两条路径校验一致。

    #784：交易日判定按**产品市场日历**——HK_MUTUAL 事件经调用方传
    `exchange_for_market(market)` 走 HKEX，其余市场（含缺省）走 SSE，与
    #777 单点映射及 trade_service 同构。「晚于最新快照日」与日历无关，不动。

    #743：设了 `share_confirm_date`（再投资份额确认日）时允许
    `entitlement_date == ex_date`——场外分红普遍「权益登记日 = 除息日」，份额在
    确认日才到账，除息日只记应收。

    #765：`cash_dividend` 同样允许同日——现金分红不动份额，现金按
    `cash_effective_date`（`cash_pay_date` 回退 `ex_date`）生效；同日形态
    必须携带严格晚于除息日的 `cash_pay_date`（否则「确认要基数快照、快照要闸门
    放行」互等死锁），该约束在 `_validate_cash_pay_date` 按合并后终值把关。
    其余类型（拆分/合并/送股/强制调整）未设确认日时保持严格 `>` 与原文案。

    #766：`dividend_pending` 同日已由检测器支持（`entitlement_date == ex_date`），
    除息日快照由闸门特判放行、正是确认的基数快照——故确认路径（带 selection
    转换类型）对本函数传 `allow_snapshot_overlap=True`，豁免「除息日必须晚于
    最新快照日」一条（交易日与日期序校验保留；确认金额与派生在途同源、不改变
    已生成快照，漂移由 `_require_receivable_not_snapshotted` 对改/取消/删除
    收口，与 update 路径 #743 的「日期实际变更才重跑创建期校验」同口径）。
    创建路径不传该豁免：登记历史同日公告时若快照已存在，仍须先删快照。
    """
    # 权益登记日必须是交易日（exchange 日历）
    if not is_trading_day(db, entitlement_date, exchange=exchange):
        raise BusinessError("INVALID_ENTITLEMENT_DATE", "权益登记日不是交易日")
    # 除息日必须是交易日（exchange 日历）
    if not is_trading_day(db, ex_date, exchange=exchange):
        raise BusinessError("INVALID_EX_DATE", "除息日不是交易日")
    same_day_allowed = share_confirm_date is not None or event_type == "cash_dividend"
    if same_day_allowed:
        if ex_date < entitlement_date:
            raise BusinessError(
                "INVALID_DATE_ORDER",
                "除息日不能早于权益登记日（ex_date >= entitlement_date）",
            )
    elif ex_date <= entitlement_date:
        raise BusinessError(
            "INVALID_DATE_ORDER",
            "除息日必须严格大于权益登记日（ex_date > entitlement_date）",
        )
    # 除息日必须晚于最新快照日（#766 确认路径豁免，见 docstring）
    if not allow_snapshot_overlap:
        latest_snapshot = get_latest_snapshot_date(db, portfolio_code)
        if latest_snapshot and ex_date <= latest_snapshot:
            raise BusinessError(
                "DATE_BEFORE_SNAPSHOT",
                f"除息日必须晚于最新快照日（{latest_snapshot}）",
            )


def _validate_share_confirm_date(
    db: Session,
    event_type: str,
    ex_date: date,
    share_confirm_date: Optional[date],
    *,
    exchange: str = SSE_EXCHANGE,
) -> None:
    """#743：再投资份额确认日只允许 reinvest_dividend，须为交易日且晚于除息日。

    与 `_validate_cash_pay_date` 同族（一个是现金到账日、一个是份额到账日）；
    区别在于确认日**必须是交易日**——份额到账日同时是快照的份额应用日与
    auto_confirm 的判键，落在非交易日会让份额永远等不到那张快照。

    #784：交易日判定按**产品市场日历**（exchange 由调用方经
    `exchange_for_market` 传入，缺省 SSE），与双日期校验链同口径。
    """
    if share_confirm_date is None:
        return
    if event_type != "reinvest_dividend":
        raise BusinessError("INVALID_PARAM", "仅红利再投资可设置 share_confirm_date")
    if not is_trading_day(db, share_confirm_date, exchange=exchange):
        raise BusinessError("INVALID_SHARE_CONFIRM_DATE", "再投资份额确认日不是交易日")
    if share_confirm_date <= ex_date:
        raise BusinessError("INVALID_DATE_ORDER", "再投资份额确认日必须晚于除息日")


def _require_receivable_not_snapshotted(db: Session, event: ShareChangeEvent) -> None:
    """#743/#765：pending 的派生应收/在途一旦进入快照即冻结事件的改/取消/删除。

    应收与在途都是**派生值**（生成快照时现算，不落库），所以事件在
    `ex_date <= 最新快照日` 之后被改动会让已生成的快照与事件口径漂移，而系统
    无从察觉。与 confirmed 事件的 `SNAPSHOT_DEPENDENCY` 同一处置：先删 `ex_date`
    及之后的快照（级联会把事件退回 pending），再改。

    覆盖三类形态：
    - #743 设了 `share_confirm_date` 的 pending 再投资（应收 `ex_date <= D <
      share_confirm_date`）；
    - #765 pending 现金分红（在途 `ex_date <= D < cash_pay_date`，pending 与
      confirmed 都由 reinvest_receivable 派生/落库口径计入快照）。不带到账日的
      现金分红没有在途区间，pending 闸门自 ex_date 阻断快照，本守卫对其天然
      不可达（`ex_date <= 最新快照日` 与闸门阻断互斥）。
    - #766 同日 dividend_pending（`entitlement_date == ex_date`）：临时派生
      现金在途（`ex_date <= D` 无上界），除息日快照由闸门特判放行，派生金额
      已可能烘焙进快照——改 div_cash/取消/删除必须经本守卫冻结；确认/预览路径
      在调用点对它跳过（确认即消化在途，金额同源不改变已生成快照）。非同日
      pending 不派生在途且闸门自 ex_date 阻断快照，与本守卫天然互斥。

    只约束 pending——confirmed 事件已由 unconfirm 的快照保护把关。调用方按
    **实际变更的字段**豁免：仅改 notes、或整对象重提交而值未变（编辑弹窗常态）
    都不影响口径，不触发本守卫。
    """
    if event.status != "pending":
        return
    _is_same_day_pending = (
        event.event_type == PENDING_DIVIDEND_TYPE
        and event.entitlement_date == event.ex_date
    )
    if (
        event.share_confirm_date is None
        and event.event_type != "cash_dividend"
        and not _is_same_day_pending
    ):
        return
    latest_snapshot = get_latest_snapshot_date(db, event.portfolio_code)
    if not latest_snapshot or event.ex_date > latest_snapshot:
        return
    if event.event_type in ("cash_dividend", PENDING_DIVIDEND_TYPE):
        message = (
            f"该事件的分红在途已计入 {event.ex_date} 及之后的快照，"
            f"请先删除 {event.ex_date} 及之后的快照"
        )
    else:
        message = (
            f"该事件的再投资应收已计入 {event.ex_date} 及之后的快照，"
            f"请先删除 {event.ex_date} 及之后的快照"
        )
    raise BusinessError(
        "SNAPSHOT_DEPENDENCY",
        message,
        details={"from_date": event.ex_date.isoformat()},
    )


def _validate_cash_pay_date(
    event_type: str,
    ex_date: date,
    cash_pay_date: Optional[date],
    entitlement_date: Optional[date] = None,
) -> None:
    """现金到账日校验（#522；#765 增同日形态强制约束）。

    `entitlement_date` 由调用方按**合并后终值**传入（创建即入参、更新/确认候选取
    合并值）；缺省 None 时跳过同日判定（仅用于不掌握登记日的历史调用形态，
    当前无此类调用方）。

    #765：同日登记/除息（`entitlement_date == ex_date`）的现金分红必须携带
    **严格晚于除息日**的 `cash_pay_date`——确认需要读登记日（= 除息日）快照做
    基数，而该快照的生成又被 pending 闸门按 `cash_effective_date` 把关；到账日
    缺失或等于除息日会让「确认要快照、快照要确认」互等死锁。到账日晚于除息日时
    闸门放行 D..P-1 的快照，pending 期由派生在途补足市值（reinvest_receivable）。
    """
    if event_type != "cash_dividend":
        if cash_pay_date is not None:
            raise BusinessError("INVALID_PARAM", "仅现金分红可设置 cash_pay_date")
        return
    same_day = entitlement_date is not None and entitlement_date == ex_date
    if same_day and cash_pay_date is None:
        raise BusinessError(
            "INVALID_PARAM", MSG_SAME_DAY_CASH_PAY_DATE_REQUIRED,
            details={"field": "cash_pay_date"},
        )
    if cash_pay_date is None:
        return
    if cash_pay_date < ex_date:
        raise BusinessError("INVALID_DATE_ORDER", "现金到账日不能早于除息日")
    if same_day and cash_pay_date == ex_date:
        raise BusinessError("INVALID_DATE_ORDER", MSG_SAME_DAY_CASH_PAY_DATE_ORDER)


def create_share_change_event(
    db: Session,
    *,
    portfolio_code: str,
    event_type: str,
    ex_date: date,
    entitlement_date: date,
    cash_pay_date: Optional[date] = None,
    share_confirm_date: Optional[date] = None,
    product_code: Optional[str] = None,
    market: Optional[str] = None,
    platform_code: Optional[str] = None,
    entitlement_shares: Optional[Decimal] = None,
    shares_before: Optional[Decimal] = None,
    shares_change: Optional[Decimal] = None,
    shares_after: Optional[Decimal] = None,
    cash_change: Optional[Decimal] = None,
    cash_product_code: Optional[str] = None,
    div_cash: Optional[Decimal] = None,
    reinvest_nav: Optional[Decimal] = None,
    ratio: Optional[Decimal] = None,
    event_source: str = "manual",
    tushare_event_id: Optional[str] = None,
    notes: Optional[str] = None,
    force_cover: bool = False,
    allow_duplicate: bool = False,
) -> ShareChangeEvent:
    """创建份额变动事件（含全部校验与平台分级约束），供 REST 与 CLI 共用。不 commit。

    防重（#995 Phase A）：全部既有校验通过后、`db.add` 前按自然键查
    pending/confirmed 父事件；命中且未传 `allow_duplicate` 时抛
    `DUPLICATE_SHARE_EVENT`。分红三类归一为同一事件族，且不按 `event_source`
    过滤——自动检测落的 `dividend_pending` 同样能挡住手工重复录入。
    """
    # #343（口径同 #258 market 归一）：空串入参归一为 None——平台级仍由
    # PLATFORM_REQUIRED 拦截，基金级空串落库 NULL 而非触发平台外键违约 500
    platform_code = platform_code or None
    if not product_code:
        raise BusinessError("PRODUCT_REQUIRED", "份额变动事件必须指定 product_code")

    # #784（口径同 trade_service create_trade #83/#777，见其 :1155-1158 注释）：
    # 组合存在性与 market 解析提前到日期校验之前——HK_MUTUAL 的日期须在 HKEX
    # 日历上校验，校验需要先知道 market。错误优先级相应变化：组合不存在 /
    # market 省略时产品不存在或歧义 先于 INVALID_*_DATE；(code, market) 行精查
    # 保留在日期校验之后（与 trade_service :1164 位置同构，market 显式+行缺失
    # 仍日期错误先报）。T6 逐条钉住。
    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise NotFoundError("NOT_FOUND", "组合不存在")
    from app.services.portfolio_service import assert_nav_portfolio  # issue #905 类型闸门
    assert_nav_portfolio(portfolio)

    # issue #258（口径同 #83 调仓创建）：market 省略/空串时按产品唯一市场补全；
    # 一码多市场（LOF）报 MARKET_AMBIGUOUS；产品不存在报 PRODUCT_NOT_FOUND
    product_code, market = resolve_product_market(db, product_code, market)

    _validate_event_dates(
        db, portfolio_code, event_type, ex_date, entitlement_date, share_confirm_date,
        exchange=exchange_for_market(market),
    )
    # 确认日校验先于到账日：cash_dividend 误带 share_confirm_date 时优先报
    # 「仅红利再投资可设置」（更具体的字段错），再报同日到账日缺失
    _validate_share_confirm_date(
        db, event_type, ex_date, share_confirm_date,
        exchange=exchange_for_market(market),
    )
    _validate_cash_pay_date(event_type, ex_date, cash_pay_date, entitlement_date)

    # 显式 (code, market) 组合不存在报 NOT_FOUND——杜绝复合外键违约 500
    if not db.query(Product).filter(
        Product.code == product_code, Product.market == market
    ).first():
        details = {"product_code": product_code, "market": market}
        other_markets = sorted(
            row[0] or ""
            for row in db.query(Product.market)
            .filter(Product.code == product_code)
            .all()
        )
        if other_markets:
            details["available_markets"] = other_markets
        raise NotFoundError(
            "NOT_FOUND", f"产品 {product_code}({market}) 不存在", details=details
        )

    # issue #279：双空强制调整与现金型产品份额变动在创建期拦截（REST/CLI 共用）
    _validate_adjustment_not_empty(event_type, shares_change, cash_change)
    _validate_product_allows_shares_change(db, product_code, market, event_type, shares_change)
    _validate_reinvest_input(event_type, market, reinvest_nav)
    _validate_dividend_div_cash(event_type, div_cash)

    # 分级校验：平台级必填 platform_code，基金级禁止指定
    if event_type in PLATFORM_LEVEL_TYPES:
        if not platform_code:
            raise BusinessError(
                "PLATFORM_REQUIRED",
                f"{event_type} 为平台级事件，必须指定 platform_code",
            )
        platform = db.query(Platform).filter(Platform.code == platform_code).first()
        if not platform:
            raise NotFoundError("PLATFORM_NOT_FOUND", f"平台 {platform_code} 不存在")
        # 全覆盖校验（默认阻断，force_cover 降为 warning）
        uncovered = check_platform_coverage(
            db, portfolio_code=portfolio_code, product_code=product_code,
            market=market,
            entitlement_date=entitlement_date, ex_date=ex_date, platform_code=platform_code,
        )
        if uncovered:
            if not force_cover:
                raise BusinessError(
                    "PLATFORM_NOT_COVERED",
                    f"平台覆盖不全，未覆盖平台: {uncovered}，可传 force_cover=true 降级为 warning",
                )
            logger.warning(f"平台覆盖不全（force_cover），未覆盖平台: {uncovered}")
    elif event_type in FUND_LEVEL_TYPES:
        if platform_code:
            raise BusinessError(
                "PLATFORM_NOT_ALLOWED",
                f"{event_type} 为基金级事件，不应指定 platform_code",
            )

    new_event = ShareChangeEvent(
        portfolio_code=portfolio_code,
        product_code=product_code,
        market=market,
        event_type=event_type,
        ex_date=ex_date,
        entitlement_date=entitlement_date,
        cash_pay_date=cash_pay_date,
        share_confirm_date=share_confirm_date,
        platform_code=platform_code,
        # 用户直填的份额类字段统一量化到 2 位（cash_change 是金额不量化）
        entitlement_shares=quantize_shares(entitlement_shares),
        shares_before=quantize_shares(shares_before),
        shares_change=quantize_shares(shares_change),
        shares_after=quantize_shares(shares_after),
        cash_change=cash_change,
        cash_product_code=cash_product_code,
        div_cash=div_cash,
        reinvest_nav=reinvest_nav,
        ratio=ratio,
        event_source=event_source,
        tushare_event_id=tushare_event_id,
        notes=notes,
        status="pending",
    )
    _validate_pending_dividend_shape(new_event)
    if not allow_duplicate:
        existing = find_duplicate_share_event(
            db,
            portfolio_code=portfolio_code,
            product_code=product_code,
            market=market,
            event_type=event_type,
            ex_date=ex_date,
            platform_code=platform_code,
            shares_change=new_event.shares_change,
            cash_change=new_event.cash_change,
        )
        if existing:
            # 摘要与建议由调用端按 details 结构化渲染；message 保持通用，
            # 避免 REST/CLI 专用参数（allow_duplicate）泄漏给 Web 用户。
            raise BusinessError(
                "DUPLICATE_SHARE_EVENT",
                "已存在相同参数的份额变动事件，可能是上次提交已成功；请先核对已有记录后再提交。",
                details={
                    "existing_id": existing.id,
                    "existing_status": existing.status,
                    "existing_event_type": existing.event_type,
                    "portfolio_code": portfolio_code,
                    "product_code": product_code,
                    "market": market,
                    "ex_date": ex_date.isoformat(),
                    "platform_code": platform_code,
                },
            )
    dedupe_key = None
    if not allow_duplicate and new_event.parent_event_id is None:
        dedupe_key = share_event_dedupe_hash(
            portfolio_code=portfolio_code,
            product_code=product_code,
            market=market,
            event_type=event_type,
            ex_date=ex_date,
            platform_code=platform_code,
            shares_change=new_event.shares_change,
            cash_change=new_event.cash_change,
        )
    def raise_db_duplicate(_exc) -> None:
        existing = find_dedupe_key_owner(db, ShareChangeEvent, dedupe_key)
        raise BusinessError(
            "DUPLICATE_SHARE_EVENT",
            "已存在相同参数的份额变动事件，可能是上次提交已成功；请先核对已有记录后再提交。",
            details={
                "existing_id": existing.id if existing else None,
                "existing_status": existing.status if existing else None,
                "existing_event_type": existing.event_type if existing else None,
                "portfolio_code": portfolio_code,
                "product_code": product_code,
                "market": market,
                "ex_date": ex_date.isoformat(),
                "platform_code": platform_code,
                **({} if existing is not None else {"dedupe_key": dedupe_key}),
            },
        )

    if dedupe_key is None:
        new_event.dedupe_key = None
        db.add(new_event)
        db.flush()
    else:
        with dedupe_write_scope(
            db,
            index_name="uq_share_change_event_dedupe_key",
            raise_duplicate=raise_db_duplicate,
        ):
            new_event.dedupe_key = dedupe_key
            db.add(new_event)

    record_audit(
        db,
        action=ACTION_CREATE,
        resource_type=RESOURCE_SHARE_CHANGE_EVENT,
        resource_id=str(new_event.id),
        resource_name=f"{portfolio_code}/{product_code}/{event_type}",
        new_value={
            "portfolio_code": portfolio_code,
            "product_code": product_code,
            "market": market,
            "event_type": event_type,
            "ex_date": ex_date,
            "entitlement_date": entitlement_date,
            "cash_pay_date": cash_pay_date,
            "share_confirm_date": share_confirm_date,
            "platform_code": platform_code,
            "shares_change": new_event.shares_change,
            "cash_change": new_event.cash_change,
            "status": "pending",
        },
    )

    return new_event


def update_share_change_event(
    db: Session, event: ShareChangeEvent, updates: dict
) -> ShareChangeEvent:
    """更新份额变动事件（仅 pending 可改），供 REST 与 CLI 共用。不 commit。

    - confirmed 拒绝直改（含基金级子记录，子记录恒为 confirmed），
      须先 unconfirm，经快照保护（SNAPSHOT_DEPENDENCY）把关
    - 日期变更时用合并后生效值重跑创建时的双日期校验
    """
    if event.status == "confirmed":
        raise BusinessError(
            "CANNOT_MODIFY_CONFIRMED",
            "已确认的份额变动事件不可直接修改，请先取消确认后再修改",
        )

    if event.event_type == PENDING_DIVIDEND_TYPE and set(updates) - PENDING_DIVIDEND_EDIT_FIELDS:
        raise BusinessError(
            "INVALID_PARAM", "待定分红只能编辑登记日、除息日、每份分红和备注，请在确认时选择分红方式",
        )

    # 显式 null 收口（#579 口径 A，与 #573 同口径）：ex_date / entitlement_date 是
    # NOT NULL 列，显式 null 此前直落下方 setattr 循环 → IntegrityError 500（靠列
    # 约束兜底，#573 形态），现统一 422 拒绝。其余可更新字段均为可空列且响应
    # Optional，null = 清空是 setattr 循环的既有语义，进 allow 显式化；清空后的
    # 双空终态仍由下方 #279 合并校验兜底（EMPTY_ADJUSTMENT 等）。
    reject_explicit_nulls(
        updates,
        allow={
            "shares_before", "shares_change", "shares_after", "cash_change",
            "div_cash", "reinvest_nav", "ratio", "notes", "cash_pay_date",
            "share_confirm_date",
        },
    )

    # #743：pending 事件的应收可能已被快照消费，改口径前先冻结。判据是**实际变更的
    # 字段**（`_diff_fields`，与下方「无实际变更不留痕」同一口径）而非请求的键集合：
    # 编辑弹窗恒发 ex_date / entitlement_date / share_confirm_date（后者要支持清空），
    # 按键集合判会让「仅改 notes 豁免」在 UI 上永远不可达，只有 CLI 单发 --notes 走得到。
    old_values, new_values = _diff_fields(event, updates)
    if set(new_values) - {"notes"}:
        _require_receivable_not_snapshotted(db, event)

    effective_ex_date = updates.get("ex_date", event.ex_date)
    effective_share_confirm_date = updates.get(
        "share_confirm_date", event.share_confirm_date
    )
    # 日期**实际变更**时才重跑创建期的双日期校验（与上方守卫同一判据）。按键集合判会
    # 让编辑弹窗恒发的原值撞上 DATE_BEFORE_SNAPSHOT——#743 的应收窗口使「pending 且
    # `ex_date <=` 最新快照日」成为合法常驻状态，该状态下的漂移由上方守卫负责，不该由
    # 「除息日必须晚于最新快照日」这条创建期规则重复拦截。
    effective_entitlement_date = updates.get(
        "entitlement_date", event.entitlement_date
    )
    if set(new_values) & {"ex_date", "entitlement_date", "share_confirm_date"}:
        _validate_event_dates(
            db, event.portfolio_code, event.event_type,
            effective_ex_date, effective_entitlement_date,
            effective_share_confirm_date,
            exchange=exchange_for_market(event.market),
        )
    # 确认日校验先于到账日（与创建同序）
    _validate_share_confirm_date(
        db, event.event_type, effective_ex_date, effective_share_confirm_date,
        exchange=exchange_for_market(event.market),
    )
    # #765：到账日按合并后终值校验——同日形态清空到账日（清除型字段显式 null）
    # 会重新落入死锁形态，必须与创建同口径拒绝
    _validate_cash_pay_date(
        event.event_type, effective_ex_date,
        updates.get("cash_pay_date", event.cash_pay_date),
        effective_entitlement_date,
    )

    # issue #279：按合并后值校验（event_type/product_code 不可改，恒取事件现值），
    # 封死 PUT 改成双空或为现金型产品补填份额变动的绕过路径
    merged_shares_change = updates.get("shares_change", event.shares_change)
    merged_cash_change = updates.get("cash_change", event.cash_change)
    _validate_adjustment_not_empty(
        event.event_type, merged_shares_change, merged_cash_change
    )
    _validate_product_allows_shares_change(
        db, event.product_code, event.market, event.event_type, merged_shares_change
    )
    _validate_reinvest_input(
        event.event_type, event.market, updates.get("reinvest_nav", event.reinvest_nav)
    )
    _validate_dividend_div_cash(
        event.event_type, updates.get("div_cash", event.div_cash)
    )

    was_keyed = event.dedupe_key is not None and event.parent_event_id is None

    def raise_update_duplicate(_exc) -> None:
        existing = find_dedupe_key_owner(db, ShareChangeEvent, attempted_key)
        raise BusinessError(
            "DUPLICATE_SHARE_EVENT",
            "修改后的份额变动参数与已有记录重复，请核对后调整。",
            details={
                "existing_id": existing.id if existing else None,
                "existing_status": existing.status if existing else None,
                "existing_event_type": existing.event_type if existing else None,
                "portfolio_code": event.portfolio_code,
                "product_code": event.product_code,
                "market": event.market,
                "ex_date": event.ex_date.isoformat(),
                "platform_code": event.platform_code,
            },
        )

    # #997：仅维护已托管的顶层事件 key；NULL 行不自动升级。savepoint 必须
    # 在 setattr 前开启，避免 begin_nested 的 autoflush 绕过冲突转换。
    write_scope = (
        dedupe_write_scope(
            db,
            index_name="uq_share_change_event_dedupe_key",
            raise_duplicate=raise_update_duplicate,
        )
        if was_keyed
        else nullcontext()
    )
    with write_scope:
        for field, value in updates.items():
            setattr(event, field, value)
        if was_keyed:
            attempted_key = share_event_dedupe_hash(
                portfolio_code=event.portfolio_code,
                product_code=event.product_code,
                market=event.market,
                event_type=event.event_type,
                ex_date=event.ex_date,
                platform_code=event.platform_code,
                shares_change=event.shares_change,
                cash_change=event.cash_change,
            )
            event.dedupe_key = attempted_key

    # 无实际变更不留痕：PUT 整对象重提交是编辑表单常态，否则每次保存都灌一条
    # old/new 皆 NULL 的空载荷行（零取证价值），同「空删除不留痕」口径
    if old_values or new_values:
        record_audit(
            db,
            action=ACTION_UPDATE,
            resource_type=RESOURCE_SHARE_CHANGE_EVENT,
            resource_id=str(event.id),
            resource_name=f"{event.portfolio_code}/{event.product_code}/{event.event_type}",
            old_value=old_values or None,
            new_value=new_values or None,
        )

    return event


def _resolve_reinvest_nav_for_confirm(
    db: Session, event: ShareChangeEvent, sync_nav: bool
) -> Optional[Decimal]:
    """确认侧净值解析：sync_nav=True 时命中 MISSING_NAV 自动回填除息日起的净值并重试一次（#744，同 #90）。"""
    try:
        return resolve_reinvest_nav(db, event)
    except BusinessError as e:
        if not (sync_nav and e.code == "MISSING_NAV"):
            raise
        missing = e
    from app.services.market_data_service import sync_price_data

    try:
        result = sync_price_data(
            db, event.product_code, event.market, event.ex_date, business_today()
        )
        failure = None if result.get("success") else result.get("message")
    except Exception as sync_err:
        failure = str(sync_err)
    if failure is not None:
        raise BusinessError(
            "MISSING_NAV", f"{missing.message}；自动同步净值失败: {failure}",
            details=missing.details,
        )
    return resolve_reinvest_nav(db, event)


def confirm_share_change_event(
    db: Session, event: ShareChangeEvent, *, sync_nav: bool = False,
    selection: Optional[DividendSelection] = None,
) -> ShareChangeEvent:
    """校验、计算成功后才写回分红方式与账务结果；事务由调用方持有。"""
    candidate = _prepare_confirmation_event(db, event, selection)
    old_reinvest_nav = event.reinvest_nav
    old_selection, new_selection = {}, {}

    if event.platform_code is None:
        try:
            _confirm_fund_level_event(db, event)
        except ValueError as e:
            raise BusinessError("MISSING_POSITION_SNAPSHOT", str(e))
    else:
        entitlement_shares = resolve_entitlement_shares(db, candidate)
        reinvest_nav = _resolve_reinvest_nav_for_confirm(db, candidate, sync_nav)
        candidate.entitlement_shares = entitlement_shares
        candidate.shares_before = entitlement_shares
        if reinvest_nav is not None:
            candidate.reinvest_nav = reinvest_nav
        apply_event_fields(candidate)
        if selection is not None:
            old_selection, new_selection = _diff_fields(event, {
                field: getattr(candidate, field)
                for field in ("event_type", "cash_pay_date", "share_confirm_date", "reinvest_nav")
            })
        for field in (
            "event_type", "cash_pay_date", "share_confirm_date", "reinvest_nav",
            "entitlement_shares", "shares_before", "shares_change", "shares_after", "cash_change",
        ):
            setattr(event, field, getattr(candidate, field))
        event.status = "confirmed"
        event.confirmed_at = datetime.now()

    old_value = {"status": "pending", **old_selection}
    new_value = {
        "status": "confirmed",
        "entitlement_shares": event.entitlement_shares,
        "shares_before": event.shares_before,
        "shares_change": event.shares_change,
        "shares_after": event.shares_after,
        "cash_change": event.cash_change,
        **new_selection,
    }
    if event.event_type == "reinvest_dividend":
        old_value["reinvest_nav"] = old_reinvest_nav
        new_value["reinvest_nav"] = event.reinvest_nav
    record_audit(
        db,
        action=ACTION_CONFIRM,
        resource_type=RESOURCE_SHARE_CHANGE_EVENT,
        resource_id=str(event.id),
        resource_name=f"{event.portfolio_code}/{event.product_code}/{event.event_type}",
        old_value=old_value,
        new_value=new_value,
    )

    return event


def cancel_share_change_event(db: Session, event: ShareChangeEvent) -> ShareChangeEvent:
    """取消份额变动事件（仅 pending）。不 commit。"""
    if event.status != "pending":
        raise BusinessError("INVALID_STATUS", "仅 pending 状态可取消")
    _require_receivable_not_snapshotted(db, event)
    event.status = "cancelled"
    event.dedupe_key = None

    record_audit(
        db,
        action=ACTION_CANCEL,
        resource_type=RESOURCE_SHARE_CHANGE_EVENT,
        resource_id=str(event.id),
        resource_name=f"{event.portfolio_code}/{event.product_code}/{event.event_type}",
        old_value={"status": "pending"},
        new_value={"status": "cancelled"},
    )

    return event


def unconfirm_share_change_event(db: Session, event: ShareChangeEvent) -> ShareChangeEvent:
    """取消确认份额变动事件（快照保护 + 子记录级联 + 清空计算字段）。不 commit。

    - 仅 confirmed 状态可 unconfirm
    - 子记录（parent_event_id 非空）单独 unconfirm 拒绝
    - ex_date 及之后已有快照则拒绝
    - 基金级父记录级联删除所有子记录
    """
    if event.status != "confirmed":
        raise BusinessError("INVALID_STATUS", "仅 confirmed 状态可取消确认")

    # 子记录不允许单独 unconfirm
    if event.parent_event_id is not None:
        raise BusinessError(
            "CANNOT_UNCONFIRM_CHILD",
            "基金级事件的子记录不允许单独取消确认，请对父记录执行 unconfirm",
        )

    # 快照保护：ex_date 及之后已有快照则拒绝
    snapshots_after = db.query(PortfolioValueSnapshot).filter(
        PortfolioValueSnapshot.portfolio_code == event.portfolio_code,
        PortfolioValueSnapshot.snapshot_date >= event.ex_date,
    ).count()
    if snapshots_after > 0:
        raise BusinessError(
            "SNAPSHOT_DEPENDENCY",
            f"该事件已被快照纳入（{event.ex_date} 及之后有 {snapshots_after} 张快照），"
            f"请先删除 {event.ex_date} 及之后的快照",
        )

    if event.platform_code is None:
        # 基金级父记录：级联删除所有子记录
        db.query(ShareChangeEvent).filter(
            ShareChangeEvent.parent_event_id == event.id
        ).delete(synchronize_session=False)

    # 置 pending 并清空确认时回写的计算字段
    event.status = "pending"
    event.confirmed_at = None
    event.entitlement_shares = None
    event.shares_before = None
    # issue #263：forced_adjustment 的 shares_change/shares_after/cash_change 是
    # 用户直填值（唯一存处），unconfirm 不得清空，否则重新确认时静默丢失调整量；
    # 其余类型的这些字段为确认时计算值，照常清空
    if event.event_type != FORCED_ADJUSTMENT_TYPE:
        event.shares_change = None
        event.shares_after = None
        event.cash_change = None

    record_audit(
        db,
        action=ACTION_UNCONFIRM,
        resource_type=RESOURCE_SHARE_CHANGE_EVENT,
        resource_id=str(event.id),
        resource_name=f"{event.portfolio_code}/{event.product_code}/{event.event_type}",
        old_value={"status": "confirmed"},
        new_value={"status": "pending"},
    )

    return event


def delete_share_change_event(db: Session, event: ShareChangeEvent) -> None:
    """删除份额变动事件（级联删除子记录）。不 commit。"""
    _require_receivable_not_snapshotted(db, event)
    record_audit(
        db,
        action=ACTION_DELETE,
        resource_type=RESOURCE_SHARE_CHANGE_EVENT,
        resource_id=str(event.id),
        resource_name=f"{event.portfolio_code}/{event.product_code}/{event.event_type}",
        old_value={
            "status": event.status,
            "event_type": event.event_type,
            "ex_date": event.ex_date,
            "entitlement_date": event.entitlement_date,
            "share_confirm_date": event.share_confirm_date,
            "shares_change": event.shares_change,
            "cash_change": event.cash_change,
        },
    )

    db.query(ShareChangeEvent).filter(
        ShareChangeEvent.parent_event_id == event.id
    ).delete(synchronize_session=False)

    db.delete(event)
