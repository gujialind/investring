"""
快照生成服务

提供组合快照的生成、重算和校验功能。
三张快照表按固定顺序生成：portfolio_position → portfolio_value_snapshot → investor_holding

注意：catch_up_snapshots / generate_next_snapshot 属编排层函数（issue #84），
采用逐日 checkpoint commit/rollback，是 backend/AGENTS.md「分层目录与职责」节「service 不 commit」
的编排层例外（与 task_runner._generate_snapshots_for_date 语义一致）：
多日回补中已完成的日子须保留，失败日仅回滚当日。
"""
import bisect
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Callable, Dict, Any, List, NamedTuple, Optional, Tuple

from sqlalchemy.orm import Session, aliased
from sqlalchemy import func, and_, or_, delete
from sqlalchemy.exc import DBAPIError, PendingRollbackError

from app.models import (
    Portfolio, PortfolioPosition, PortfolioValueSnapshot, InvestorHolding,
    Trade, Subscription, ShareChangeEvent, PriceRecord, Product,
    TradingCalendar, Investor
)
from app.services.trading_utils import (
    SSE_EXCHANGE,
    exchange_for_market,
    is_trading_day as _trading_utils_is_trading_day,
    list_trading_days,
    try_get_next_trading_day,
    get_latest_snapshot_date,
)
from app.services.exceptions import BusinessError, NotFoundError
from app.services import nav_price_exception_service
from app.services.reinvest_receivable import (
    list_cash_dividend_in_transit,
    list_reinvest_receivables,
)
from app.services.subscription_service import unconfirm_single_subscription
from app.services.audit_service import record_audit
from app.constants.audit_actions import (
    ACTION_GENERATE, ACTION_RECALCULATE, ACTION_DELETE, ACTION_CASCADE_UNCONFIRM,
    RESOURCE_SNAPSHOT, RESOURCE_SHARE_CHANGE_EVENT,
)
from app.constants.share_change_events import (
    CAPITAL_FREE_SHARE_EVENT_TYPES,
    CASH_EFFECT_EVENT_TYPES,
    PENDING_DIVIDEND_TYPE,
)
from app.models.manual_market_value import ManualMarketValue
from app.utils.business_time import business_today, business_yesterday
from app.utils.quantize import quantize_nav, quantize_shares

logger = logging.getLogger(__name__)

IN_TRANSIT_PRODUCTS = {
    "buy": "IN_TRANSIT_BUY",
    "sell": "IN_TRANSIT_SELL",
    "dividend": "IN_TRANSIT_DIVIDEND",
}


def _error_info(e: Exception) -> Dict[str, Any]:
    """异常 → 结构化错误条目（#305）：BusinessError 保留 code 与 details，
    其余异常以类型名作 code，客户端可按码分支。"""
    if isinstance(e, BusinessError):
        info: Dict[str, Any] = {"code": e.code, "message": e.message}
        if e.details:
            info["details"] = e.details
        return info
    return {"code": type(e).__name__, "message": str(e)}


def _compute_in_transit_amounts(
    db: Session,
    portfolio_code: str,
    snapshot_date: date,
    live_positions: Optional[Dict[tuple, dict]] = None,
) -> Dict[Tuple[str, str], Decimal]:
    """绝对计算各平台各方向的在途资金金额。

    Returns: dict[(platform_code, direction)] = amount（正数）
        direction: "buy" | "sell" | "dividend"

    规则（#493 起为**单腿确认**口径，兼容两腿 confirmed 的历史窗口）：

    ① 基金调仓（配对方向显式限定：买入组 = 基金 buy + CASH sell、
       卖出组 = 基金 sell + CASH buy；cancelled 腿一律排除）
       - 买入在途：CASH sell confirmed 且现金日 <= D，且基金 buy 尚未在 D 日
         及之前生效（pending，或 confirmed 但 C > D）→ 计 CASH 腿金额；
       - 卖出在途：基金 sell confirmed 且 C <= D，且 CASH buy 尚未生效
         （pending，或 confirmed 但到账日 A > D）→ 计 CASH 腿金额。
    ② 现金转移（cross_day）：CASH sell 已确认，CASH buy 仍 **pending**
       （#493 收紧：cancelled 不算在途，避免组内一腿 cancelled 被挂在途）。
    买入和卖出在途均为正数，金额按**现金腿平台**归属。
    ③ 现金分红按 ex_date <= D < cash_pay_date 计在途，归属事件平台；#765 起
       pending 与 confirmed 都计（pending 派生、confirmed 用落库 cash_change，
       单点 `reinvest_receivable.list_cash_dividend_in_transit`），无 cash_pay_date
       的形态没有在途区间、照旧由 pending 闸门按 ex_date 阻断——**例外**：#766
       的同日 dividend_pending（ex_date == entitlement_date）虽无 cash_pay_date，
       仍按 `ex_date <= D` 的无上界窗口派生在途、且除息日快照由闸门特判放行
       （否则「确认需除息日基数快照 ↔ 闸门阻断除息日快照」互相等待）。
    ④ 红利再投资应收（#743）按 `ex_date <= D < share_confirm_date` 计入同一
       `dividend` 方向：语义由「分红在途」统一承载，不新增虚拟产品。金额是
       **派生值**（基数 × div_cash 现算），pending 与 confirmed 都计——同日
       登记/除息的事件在 D 快照生成时往往仍 pending，落库口径会让这笔应收
       永远缺席 D 快照。基数取法与 `live_positions` 的必要性见
       `reinvest_receivable.list_reinvest_receivables`。
    """
    result: Dict[Tuple[str, str], Decimal] = {}
    CashLeg = aliased(Trade)
    FundLeg = aliased(Trade)

    # --- ① 基金调仓在途 ---

    # 买入在途: CASH sell confirmed 且 confirm_date<=D，基金 buy 未在 D 日生效
    buy_transit_fund = db.query(
        CashLeg.platform_code,
        func.sum(CashLeg.amount)
    ).join(
        FundLeg,
        and_(
            CashLeg.transfer_group == FundLeg.transfer_group,
            CashLeg.id != FundLeg.id,
            FundLeg.product_code != "CASH",
            FundLeg.trade_type == "buy",
        )
    ).filter(
        CashLeg.portfolio_code == portfolio_code,
        CashLeg.product_code == "CASH",
        CashLeg.trade_type == "sell",
        CashLeg.status == "confirmed",
        CashLeg.confirm_date <= snapshot_date,
        or_(
            FundLeg.status == "pending",
            and_(
                FundLeg.status == "confirmed",
                FundLeg.confirm_date > snapshot_date,
            ),
        ),
    ).group_by(CashLeg.platform_code).all()

    for platform_code, amount in buy_transit_fund:
        if amount and amount > 0:
            result[(platform_code, "buy")] = Decimal(str(amount))

    # 卖出在途: 基金 sell confirmed 且 confirm_date<=D，CASH buy 未在 D 日生效
    sell_transit_fund = db.query(
        CashLeg.platform_code,
        func.sum(CashLeg.amount)
    ).join(
        FundLeg,
        and_(
            CashLeg.transfer_group == FundLeg.transfer_group,
            CashLeg.id != FundLeg.id,
            FundLeg.product_code != "CASH",
            FundLeg.trade_type == "sell",
        )
    ).filter(
        CashLeg.portfolio_code == portfolio_code,
        CashLeg.product_code == "CASH",
        CashLeg.trade_type == "buy",
        # #493：卖出到账腿在确认时即 confirmed（可携带未来 confirm_date），
        # 故不能只认 pending；cancelled 明确排除
        CashLeg.status.in_(["pending", "confirmed"]),
        or_(
            CashLeg.status == "pending",
            CashLeg.confirm_date > snapshot_date,
        ),
        FundLeg.status == "confirmed",
        FundLeg.confirm_date <= snapshot_date,
    ).group_by(CashLeg.platform_code).all()

    for platform_code, amount in sell_transit_fund:
        if amount and amount > 0:
            result[(platform_code, "sell")] = Decimal(str(amount))

    # --- ② 现金转移在途（cross_day：CASH sell confirmed, CASH buy pending）---
    CashSell = aliased(Trade)
    CashBuy = aliased(Trade)

    cash_transfer_transit = db.query(
        CashBuy.platform_code,
        func.sum(CashBuy.amount)
    ).join(
        CashSell,
        and_(
            CashBuy.transfer_group == CashSell.transfer_group,
            CashBuy.id != CashSell.id,
        )
    ).filter(
        CashBuy.portfolio_code == portfolio_code,
        CashBuy.product_code == "CASH",
        CashBuy.trade_type == "buy",
        CashSell.product_code == "CASH",
        CashSell.trade_type == "sell",
        CashSell.status == "confirmed",
        CashSell.confirm_date <= snapshot_date,
        # #493：收紧为 pending（原 != confirmed 会把 cancelled 转入腿也算成在途）
        CashBuy.status == "pending",
    ).group_by(CashBuy.platform_code).all()

    for platform_code, amount in cash_transfer_transit:
        if amount and amount > 0:
            result[(platform_code, "buy")] = (
                result.get((platform_code, "buy"), Decimal("0")) + Decimal(str(amount))
            )

    # --- ③ 现金分红在途（#765 统一派生口径，单点在 reinvest_receivable）---
    # ex_date <= D < cash_pay_date 计入在途，归属事件平台；pending 按
    # 「登记日基数 × div_cash」现算（同日登记/除息形态优先 live_positions），
    # confirmed 用落库 cash_change——两值公式同源，确认时点不影响快照数值，
    # pending 闸门因此得以按 cash_effective_date 放行 D..P-1 的快照生成。
    for in_transit_row in list_cash_dividend_in_transit(
        db, portfolio_code, snapshot_date, live_positions=live_positions
    ):
        key = (in_transit_row.platform_code, "dividend")
        result[key] = result.get(key, Decimal("0")) + in_transit_row.amount

    # --- ④ 红利再投资应收（#743，与现金分红在途同列 dividend 方向）---
    for receivable in list_reinvest_receivables(
        db, portfolio_code, snapshot_date, live_positions=live_positions
    ):
        key = (receivable.platform_code, "dividend")
        result[key] = result.get(key, Decimal("0")) + receivable.amount

    return result


def _validate_no_silent_history_gap(
    db: Session, portfolio_code: str, target_date: date
) -> None:
    """零快照组合的单日生成守卫（issue #180）。

    无前序快照时 `_generate_portfolio_position` 的 start_apply_date 退化为
    target_date，只累加目标日当天交易；目标日之前已到账的确认交易会被静默
    漏掉（首张快照「失忆」，现金/持仓凭空消失）。故零快照且存在
    confirm_date < target_date 的确认申赎/交易时拒绝单日生成，必须用
    recalculate 从最早 confirm_date 逐日重建（每天 start_apply_date = 当天，
    历史到账在各自 confirm_date 当日被捕获）。目标日即最早到账日的真正
    首次生成（confirm_date == target_date 不受影响）与无持仓跳过路径保持。
    重算路径（check_continuity=False）从最早 confirm_date 起逐日重建，不经此守卫。
    confirm_date 为 NULL 的异常数据回退按 apply_date/trade_date 判断，
    与 `_check_pending_transactions` 的兜底口径对齐（防静默绕过守卫）。
    """
    has_snapshot = (
        db.query(PortfolioValueSnapshot.id)
        .filter(PortfolioValueSnapshot.portfolio_code == portfolio_code)
        .first()
    )
    if has_snapshot:
        return
    earlier_sub = (
        db.query(Subscription.id)
        .filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.status == "confirmed",
            or_(
                Subscription.confirm_date < target_date,
                and_(
                    Subscription.confirm_date.is_(None),
                    Subscription.apply_date < target_date,
                ),
            ),
        )
        .first()
    )
    earlier_trade = (
        db.query(Trade.id)
        .filter(
            Trade.portfolio_code == portfolio_code,
            Trade.status == "confirmed",
            or_(
                Trade.confirm_date < target_date,
                and_(
                    Trade.confirm_date.is_(None),
                    Trade.trade_date < target_date,
                ),
            ),
        )
        .first()
    )
    if earlier_sub or earlier_trade:
        raise BusinessError(
            code="SNAPSHOT_REQUIRES_RECALCULATE",
            message=(
                f"组合在 {target_date} 之前存在已确认交易但尚无快照，"
                f"单日生成会漏掉早期到账记录；"
                f"请用 recalculate 从最早交易日逐日重建"
            ),
        )


def generate_daily_snapshots(
    db: Session,
    portfolio_code: str,
    target_date: date,
    check_continuity: bool = True,
) -> Dict[str, Any]:
    """
    生成指定组合在指定日期的三张快照表
    
    Args:
        db: 数据库会话
        portfolio_code: 组合代码
        target_date: 目标日期
        check_continuity: 是否强制快照连续性校验（重算路径逐日重建时须 bypass）
        
    Returns:
        生成结果
        
    Raises:
        ValueError: 当依赖数据不完整或校验失败时
        BusinessError: SNAPSHOT_NOT_CONTINUOUS——目标日与已有快照不连续

    Note:
        本函数不 commit/rollback（backend/AGENTS.md「分层目录与职责」节，事务边界交调用方），
        仅 flush 保证同一事务内后续读取（如重算次日循环、auto_confirm）可见。
    """
    # 1. 前置校验
    _validate_portfolio(db, portfolio_code)
    _validate_trading_day(db, target_date)
    if check_continuity:
        _validate_snapshot_continuity(db, portfolio_code, target_date)
        # 零快照 + 目标日前有已确认交易 → 拒绝单日生成（issue #180，防首快照失忆）
        _validate_no_silent_history_gap(db, portfolio_code, target_date)

    # issue #495：生成前自动确认到期 pending 申赎（auto_confirm_before_snapshot）。
    # 闸门放宽后允许补录「申请日 == 最新快照日」的申赎（confirm_date == target），
    # 须在下方 pending 校验前消化，否则被 _check_pending_transactions 阻断，
    # 而生成后 auto_confirm 只在快照落地后运行，无任何流程先确认它（死锁）。
    auto_confirm_before_snapshot(db, portfolio_code, target_date)

    if failed_checks := [
        v for v in validate_snapshot_dependencies(db, portfolio_code, target_date)
        if v["status"] == "failed"
    ]:
        error_messages = "; ".join([v["message"] for v in failed_checks])
        # issue #96：纯净值缺失失败抛领域错误码 MISSING_NAV（与 trade 确认侧一致）；
        # 混合失败（如 pending 交易 + 缺净值）保持 ValueError -> VALIDATION_FAILED 不变
        if all(v["check_type"] == "price_data" for v in failed_checks):
            # #1198：例外已确认但沿用陈旧度超限的结构化明细随 details 上抛，
            # 与「未登记例外」区分（不新增错误码）
            rejected = [
                item
                for v in failed_checks
                for item in (v.get("details") or {}).get("carry_forward_rejected", [])
            ]
            # #1198 PR2：全量结构化缺价明细随同一 details 上抛，快照任务编排层据此登记候选
            missing_detail = [
                item
                for v in failed_checks
                for item in (v.get("details") or {}).get("missing_detail", [])
            ]
            missing = [
                item
                for v in failed_checks
                for item in (v.get("details") or {}).get("missing", [])
            ]
            # 与 `_generate_portfolio_position` 的抛出路径**键集合一致**（L2 S1）：两条路径的
            # details 形状必须相同，否则消费方要按路径分支才能读 portfolio_code / target_date。
            # 路径本身仍由 message 区分（预校验「依赖数据校验失败」/ 生成「快照生成失败」）。
            details: Dict[str, Any] = {
                "portfolio_code": portfolio_code,
                "target_date": target_date.isoformat(),
                "missing": missing,
                "missing_detail": missing_detail,
            }
            if rejected:
                details["carry_forward_rejected"] = rejected
            raise BusinessError(
                code="MISSING_NAV",
                message=f"依赖数据校验失败: {error_messages}",
                details=details,
            )
        raise ValueError(f"依赖数据校验失败: {error_messages}")
    
    # 2. 删除已有快照（如果存在）
    _delete_existing_snapshots(db, portfolio_code, target_date)
    
    # 3. 生成持仓快照（负现金命中即抛 NEGATIVE_CASH 阻断，#203）
    positions, warnings = _generate_portfolio_position(db, portfolio_code, target_date)
    
    # 无持仓时跳过快照生成（组合尚无资产，如首次申购确认前）
    if not positions:
        db.flush()
        logger.info(
            f"快照跳过: portfolio={portfolio_code}, date={target_date}, "
            f"原因=无持仓"
        )
        return {
            "success": True,
            "message": "跳过：组合无持仓",
            "portfolio_code": portfolio_code,
            "snapshot_date": target_date,
            "total_value": 0,
            "total_shares": 0,
            "unit_price": 0,
            "warnings": None,
        }
    
    db.add_all(positions)
    
    # 4. 生成市值快照
    value_snapshot = _generate_portfolio_value_snapshot(
        db, portfolio_code, target_date, positions
    )
    db.add(value_snapshot)
    
    # 5. 生成投资人快照
    holdings = _generate_investor_holding(
        db, portfolio_code, target_date, value_snapshot
    )
    db.add_all(holdings)
    
    db.flush()
    
    logger.info(
        f"快照生成成功: portfolio={portfolio_code}, date={target_date}, "
        f"positions={len(positions)}, investors={len(holdings)}"
    )

    record_audit(
        db,
        action=ACTION_GENERATE,
        resource_type=RESOURCE_SNAPSHOT,
        resource_id=target_date.isoformat(),
        resource_name=portfolio_code,
        new_value={
            # #421：构造点已按列标度落 Decimal，这里原样交给审计层的 default=str，
            # 载荷即保标度字符串（如 "1100.0000"），与其他埋点口径一致
            "total_value": value_snapshot.total_value,
            "total_shares": value_snapshot.total_shares,
            "unit_price": value_snapshot.unit_price,
            "positions": len(positions),
            "investors": len(holdings),
        },
    )

    return {
        "success": True,
        "message": "快照生成成功",
        "portfolio_code": portfolio_code,
        "snapshot_date": target_date,
        # API 返回刻意保留 float()：前端 JSON 数字契约，与审计载荷口径无关
        "total_value": float(value_snapshot.total_value),
        "total_shares": float(value_snapshot.total_shares),
        "unit_price": float(value_snapshot.unit_price),
        "warnings": warnings or None,
    }


def _resolve_recalculate_portfolios(db: Session, portfolio_code: Optional[str]) -> List[Portfolio]:
    """重算目标组合：显式 code 只校验存在性（不查 active，与执行侧一致）；None/空串 → 全部 active 净值型。

    必须保留 `if portfolio_code:` 真值判断：改成 `is not None` 会让管理员会话传空串
    从「全部 active」变成 422 VALIDATION_FAILED，属静默行为回归（#855）。

    issue #905：台账型（kind='ledger'）不进净值重算链——全量重算按 kind=='nav' 过滤；
    显式传台账型 code 由 assert_nav_portfolio 响亮拒绝（422 PORTFOLIO_KIND_NOT_ALLOWED），
    不让领域异常降级成 200+errors 拖垮同批净值型组合的重算（与 task_runner 自动快照同口径）。
    """
    if portfolio_code:
        portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
        if not portfolio:
            raise ValueError(f"组合 {portfolio_code} 不存在")
        from app.services.portfolio_service import assert_nav_portfolio
        assert_nav_portfolio(portfolio)
        return [portfolio]
    return db.query(Portfolio).filter(
        Portfolio.status == "active", Portfolio.kind == "nav"
    ).all()


def _effective_recalculate_end(db: Session, portfolio_code: str, end_date: date) -> date:
    """实际重算终点：end_date 之后仍有快照时扩展到最新快照日（纯计算，日志留在执行侧）。"""
    latest_snapshot_date = db.query(func.max(PortfolioValueSnapshot.snapshot_date)).filter(
        PortfolioValueSnapshot.portfolio_code == portfolio_code
    ).scalar()
    if latest_snapshot_date and latest_snapshot_date > end_date:
        return latest_snapshot_date
    return end_date


def preview_recalculate_range(
    db: Session,
    portfolio_code: Optional[str],
    start_date: date,
    end_date: date,
) -> Dict[str, Any]:
    """重算影响面预览（纯 SELECT、不改写快照与账务数据、不预校验 NAV）。

    含 snapshot:ops 的代理 Key 在认证阶段会顺延 expires_at（由依赖层提交），
    那是凭证字段而非业务数据；本函数不改写快照与账务数据。
    trading_days 为区间内已同步交易日张数（工作量上界），不是成功承诺。
    组合不存在与执行侧同抛 ValueError（router 映射为 422 VALIDATION_FAILED）。
    """
    portfolios = _resolve_recalculate_portfolios(db, portfolio_code)
    effective_ends = [
        (portfolio.code, _effective_recalculate_end(db, portfolio.code, end_date))
        for portfolio in portfolios
    ]
    # 一次查询覆盖全部组合，再按各组合 effective_end 用 bisect 切分计数
    trading_days = (
        list_trading_days(db, start_date, max(end for _, end in effective_ends))
        if effective_ends else []
    )
    entries = []
    for code, effective_end in effective_ends:
        lo = bisect.bisect_left(trading_days, start_date)
        hi = bisect.bisect_right(trading_days, effective_end)
        entries.append({
            "portfolio_code": code,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "effective_end_date": effective_end.isoformat(),
            "trading_days": max(hi - lo, 0),
        })
    return {
        "portfolios": entries,
        "total_trading_days": sum(entry["trading_days"] for entry in entries),
    }


def recalculate_snapshots(
    db: Session,
    portfolio_code: Optional[str],
    start_date: date,
    end_date: date,
) -> Dict[str, Any]:
    """
    重算指定时间区间的快照

    流程（每个交易日 D）：
    1. 校验依赖数据
    2. 删除旧快照（自动级联回退依赖该快照的申购/赎回）
    3. 重新生成快照
    4. 自动确认 apply_date<=D 的 pending 申购/赎回

    注意：若 end_date 之后存在快照，会自动扩展重算区间至最新快照日，
    因为 D 日快照被重算后，依赖它的 D+1 日及以后的快照也必须重新生成。

    Args:
        db: 数据库会话
        portfolio_code: 组合代码（None表示所有活跃组合）
        start_date: 起始日期
        end_date: 结束日期（若之后有快照会自动扩展）

    Returns:
        重算结果

    Note:
        本函数全程不 commit/rollback（issue #58，backend/AGENTS.md「分层目录与职责」节）：
        删旧快照、级联回退、重建、auto_confirm 全部停留在同一事务内，
        由调用方在无 errors 时统一 commit、有 errors 时统一 rollback，
        对外表现为「要么完整成功，要么无变化」。
    """
    # 获取需要处理的组合列表（显式 code 只校验存在性；None/空串 = 全部 active）
    portfolios = _resolve_recalculate_portfolios(db, portfolio_code)

    results = []

    for portfolio in portfolios:
        # 检查 end_date 之后是否存在快照，若有则自动扩展 end_date
        # 因为 D 日快照被重算后，D+1 日快照依赖 D 日数据，也必须重新生成
        effective_end_date = _effective_recalculate_end(db, portfolio.code, end_date)
        if effective_end_date > end_date:
            logger.info(
                f"组合 {portfolio.code}: end_date({end_date}) 后存在快照"
                f"(最新={effective_end_date})，自动扩展重算区间"
            )

        result = {
            "portfolio_code": portfolio.code,
            # 实际改写终点（总是写出；未扩展时 = 请求 end_date），供审计追溯
            "effective_end_date": effective_end_date.isoformat(),
            "processed_dates": [],
            "total_processed": 0,
            "auto_confirmed": [],
            "cascaded_unconfirmed": [],
            "errors": [],
            "warnings": [],
        }

        if effective_end_date > end_date:
            result["end_date_extended_to"] = effective_end_date.isoformat()

        # 整区间预校验（issue #58 增强）：在删除任何快照前一次性校验全部交易日的
        # 静态依赖，NAV 缺失在任何写操作前被拦住，降低回滚压力。
        # 静态/动态检查项的归类统一由 validate_snapshot_dependencies 的
        # static_only 参数定义（单一口径）；循环内逐日全量校验保留。
        precheck_failures = []
        precheck_date = start_date
        while precheck_date <= effective_end_date:
            if _is_trading_day(db, precheck_date):
                static_failed = [
                    v for v in validate_snapshot_dependencies(
                        db, portfolio.code, precheck_date, static_only=True
                    )
                    if v["status"] == "failed"
                ]
                for v in static_failed:
                    precheck_failures.append(
                        f"{precheck_date.isoformat()}: {v['message']}"
                    )
            precheck_date += timedelta(days=1)
        if precheck_failures:
            raise ValueError(
                f"组合 {portfolio.code} 预校验失败，未删除任何快照: "
                + " | ".join(precheck_failures)
            )

        current_date = start_date
        while current_date <= effective_end_date:
            try:
                # 检查是否为交易日
                if not _is_trading_day(db, current_date):
                    current_date += timedelta(days=1)
                    continue

                # 校验依赖数据
                validations = validate_snapshot_dependencies(
                    db, portfolio.code, current_date
                )
                failed = [v for v in validations if v["status"] == "failed"]
                if failed:
                    error_msg = "; ".join([v["message"] for v in failed])
                    result["errors"].append({
                        "date": current_date.isoformat(),
                        "error": f"校验失败: {error_msg}",
                        "code": "VALIDATION_FAILED",
                    })
                    # #35: 单日校验失败即停止，避免后续日基于缺失数据生成错误快照
                    break

                # 删除旧快照并级联回退依赖该快照的申购/赎回
                delete_info = _delete_existing_snapshots(db, portfolio.code, current_date)
                if delete_info["cascaded_subscriptions"]:
                    result["cascaded_unconfirmed"].extend(
                        delete_info["cascaded_subscriptions"]
                    )

                # 先生成快照（作为自动确认的 NAV 依赖）
                # 重算逐日重建，当前日之后的旧快照仍存在，须 bypass 连续性校验
                snapshot_result = generate_daily_snapshots(
                    db, portfolio.code, current_date, check_continuity=False,
                )
                # 累积每日告警（如 event_zeroed_position；负现金已改走 NEGATIVE_CASH 硬阻断，#203）
                if snapshot_result.get("warnings"):
                    result["warnings"].extend(snapshot_result["warnings"])

                # 自动确认 apply_date<=current_date 的 pending 申购/赎回
                auto_results = auto_confirm_after_snapshot(
                    db, portfolio.code, current_date
                )
                if auto_results:
                    result["auto_confirmed"].extend(auto_results)
                    # 申赎统一 T+1 确认，刚确认的申赎 confirm_date = D+1 > D
                    # 不会被 D 日的 investor_holding 包含，无需局部刷新

                # session 已废（#419 兜底路径）：外层事务不可恢复，不能继续逐日——
                # 下一日只会抛出掩埋根因的 PendingRollbackError。把终止根因记进
                # errors 触发调用方整体 rollback（响应仍为 200 + errors）。
                aborted = next(
                    (r for r in auto_results if r.get("code") == "SESSION_ABORTED"),
                    None,
                )
                if aborted:
                    result["errors"].append({
                        "date": current_date.isoformat(),
                        "error": aborted.get("error"),
                        "code": "SESSION_ABORTED",
                    })
                    logger.error(
                        f"重算中止（session 失效）: portfolio={portfolio.code}, "
                        f"date={current_date}, error={aborted.get('error')}"
                    )
                    break

                result["processed_dates"].append(current_date.isoformat())
                result["total_processed"] += 1

            except Exception as e:
                # 不在此 rollback：回滚交调用方（errors 非空时统一回滚整个事务）
                err = _error_info(e)
                result["errors"].append({
                    "date": current_date.isoformat(),
                    "error": err["message"],
                    "code": err["code"],
                    **({"details": err["details"]} if "details" in err else {}),
                })
                logger.error(
                    f"重算失败: portfolio={portfolio.code}, date={current_date}, "
                    f"code={err['code']}, error={err['message']}"
                )
                # #35: 单日异常即停止，避免后续日基于缺失数据继续
                break

            current_date += timedelta(days=1)

        results.append(result)

    record_audit(
        db,
        action=ACTION_RECALCULATE,
        resource_type=RESOURCE_SNAPSHOT,
        resource_id=f"{start_date.isoformat()}..{end_date.isoformat()}",
        resource_name=portfolio_code or "ALL",
        old_value={
            "start_date": start_date,
            "end_date": end_date,
        },
        new_value={
            "portfolios": [
                {
                    "portfolio_code": r["portfolio_code"],
                    "effective_end_date": r["effective_end_date"],
                    "processed_dates": r["processed_dates"],
                    "auto_confirmed": len(r["auto_confirmed"]),
                    "cascaded_unconfirmed": len(r["cascaded_unconfirmed"]),
                    "errors": len(r["errors"]),
                }
                for r in results
            ],
        },
    )

    return {
        "success": True,
        "message": f"重算完成，共处理{len(portfolios)}个组合",
        "results": results
    }


def catch_up_snapshots(
    db: Session,
    portfolio_code: str,
    to_date: date,
) -> Dict[str, Any]:
    """
    从最新快照日的下一交易日起，逐交易日追平快照至 to_date（含）。

    每日 generate_daily_snapshots + auto_confirm_after_snapshot + commit
    （编排层 checkpoint，backend/AGENTS.md「分层目录与职责」节的例外）；单日失败 rollback 当日并停止，
    已成功的日子保留，结果附 failed_date 与 error。

    Raises:
        NotFoundError: PORTFOLIO_NOT_FOUND——组合不存在
        BusinessError: NO_SNAPSHOT_BASELINE——组合尚无快照基线；
            CALENDAR_NOT_SYNCED——交易日历缺少最新快照日之后的交易日
    """
    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise NotFoundError(
            code="PORTFOLIO_NOT_FOUND", message=f"组合 {portfolio_code} 不存在"
        )

    latest = get_latest_snapshot_date(db, portfolio_code)
    if latest is None:
        raise BusinessError(
            code="NO_SNAPSHOT_BASELINE",
            message="组合尚无快照基线，请用 recalculate 从最早交易日逐日重建",
        )

    # 幂等：已追平（或 to_date 早于最新快照日）直接返回，零副作用
    if latest >= to_date:
        return {
            "portfolio_code": portfolio_code,
            "to_date": to_date.isoformat(),
            "generated_count": 0,
            "generated_dates": [],
            "latest_snapshot_date": latest.isoformat(),
            "message": "已追平",
        }

    result: Dict[str, Any] = {
        "portfolio_code": portfolio_code,
        "to_date": to_date.isoformat(),
        "generated_count": 0,
        "generated_dates": [],
        "warnings": [],
        "auto_confirmed": [],
    }

    current = try_get_next_trading_day(db, latest, days=1)
    # 入口即日历到头：无基线可推进，属参数级拒绝（保留定制消息，与 helper 抛错文案区分）
    if current is None:
        raise BusinessError(
            code="CALENDAR_NOT_SYNCED",
            message=f"交易日历中找不到 {latest} 之后的交易日，请先同步交易日历",
        )

    calendar_exhausted = False
    while current and current <= to_date:
        try:
            gen_result = generate_daily_snapshots(db, portfolio_code, current)
            # #305：逐日告警补 date 键后透传（如 event_zeroed_position）
            for w in gen_result.get("warnings") or []:
                result["warnings"].append({**w, "date": current.isoformat()})
            auto_results = auto_confirm_after_snapshot(db, portfolio_code, current)
            result["auto_confirmed"].extend(auto_results)
            # 逐日 checkpoint commit：已完成日立即落库
            db.commit()
            result["generated_dates"].append(current.isoformat())
            result["generated_count"] += 1
        except Exception as e:
            db.rollback()
            err = _error_info(e)
            result["failed_date"] = current.isoformat()
            result["error"] = err["message"]
            result["error_code"] = err["code"]
            if "details" in err:
                result["error_details"] = err["details"]
            logger.error(
                f"追平快照失败: portfolio={portfolio_code}, date={current}, "
                f"code={err['code']}, error={err['message']}"
            )
            break
        # 日历到头是合法终止条件（to_date 越过最后开市日时按部分成功交付，#591）
        nxt = try_get_next_trading_day(db, current, days=1)
        if nxt is None:
            calendar_exhausted = True
            logger.warning(
                f"追平提前终止（日历耗尽）: portfolio={portfolio_code}, "
                f"最后生成日={current}"
            )
            break
        current = nxt

    final_latest = get_latest_snapshot_date(db, portfolio_code)
    result["latest_snapshot_date"] = final_latest.isoformat() if final_latest else None
    result["warnings"] = result["warnings"] or None
    result["auto_confirmed"] = result["auto_confirmed"] or None
    if "failed_date" in result:
        result["message"] = (
            f"追平中断于 {result['failed_date']}，已生成 {result['generated_count']} 日快照"
        )
    elif calendar_exhausted:
        # 不得宣称「追平完成」——to_date 并未达成，是日历覆盖到头
        result["message"] = (
            f"交易日历已到头，追平提前终止：已生成 {result['generated_count']} 日快照"
        )
        result["warnings"] = (result["warnings"] or []) + [{
            "type": "calendar_exhausted",
            "last_generated_date": result["generated_dates"][-1]
            if result["generated_dates"] else None,
        }]
    else:
        result["message"] = f"追平完成，共生成 {result['generated_count']} 日快照"
    return result


def generate_next_snapshot(
    db: Session,
    portfolio_code: str,
) -> Dict[str, Any]:
    """
    生成最新快照日的下一个交易日快照（单日顺延）。

    生成 + auto_confirm 后即 commit（编排层 checkpoint，backend/AGENTS.md「分层目录与职责」节的例外）。

    Raises:
        NotFoundError: PORTFOLIO_NOT_FOUND——组合不存在
        BusinessError: NO_SNAPSHOT_BASELINE——组合尚无快照基线；
            CALENDAR_NOT_SYNCED——交易日历缺少最新快照日之后的交易日
    """
    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise NotFoundError(
            code="PORTFOLIO_NOT_FOUND", message=f"组合 {portfolio_code} 不存在"
        )

    latest = get_latest_snapshot_date(db, portfolio_code)
    if latest is None:
        raise BusinessError(
            code="NO_SNAPSHOT_BASELINE",
            message="组合尚无快照基线，请用 recalculate 从最早交易日逐日重建",
        )

    next_day = try_get_next_trading_day(db, latest, days=1)
    if next_day is None:
        raise BusinessError(
            code="CALENDAR_NOT_SYNCED",
            message=f"交易日历中找不到 {latest} 之后的交易日，请先同步交易日历",
        )

    gen_result = generate_daily_snapshots(db, portfolio_code, next_day)
    auto_results = auto_confirm_after_snapshot(db, portfolio_code, next_day)
    db.commit()

    return {
        "success": True,
        "message": gen_result["message"],
        "portfolio_code": portfolio_code,
        "generated_date": next_day.isoformat(),
        "total_value": gen_result["total_value"],
        "total_shares": gen_result["total_shares"],
        "unit_price": gen_result["unit_price"],
        "warnings": gen_result.get("warnings"),
        "auto_confirmed": auto_results or None,
    }


def list_portfolio_snapshots(
    db: Session,
    portfolio_code: str,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    limit: int = 500,
) -> Dict[str, Any]:
    """快照历史列表：snapshot_date 倒序，可选闭区间过滤（#146）。

    start_date > end_date → BusinessError INVALID_DATE_RANGE(422)
    （与 market_data_service.get_nav_coverage 同模式）。
    返回 {"items": [PortfolioValueSnapshot...], "total": int}，
    total 为 limit 截断前的过滤后计数（total > len(items) 即被截断）。
    不 commit、不抛 HTTPException（分层约定见 backend/AGENTS.md「分层目录与职责」节）。
    """
    if start_date and end_date and start_date > end_date:
        raise BusinessError(
            "INVALID_DATE_RANGE",
            f"start_date ({start_date}) 不能晚于 end_date ({end_date})",
            http_status=422,
        )

    query = db.query(PortfolioValueSnapshot).filter(
        PortfolioValueSnapshot.portfolio_code == portfolio_code
    )
    if start_date:
        query = query.filter(PortfolioValueSnapshot.snapshot_date >= start_date)
    if end_date:
        query = query.filter(PortfolioValueSnapshot.snapshot_date <= end_date)

    total = query.count()
    items = query.order_by(
        PortfolioValueSnapshot.snapshot_date.desc()
    ).limit(limit).all()
    return {"items": items, "total": total}


def compute_missing_snapshot_dates(
    db: Session,
    portfolio_code: str,
    first_date: date,
    last_date: date,
) -> List[date]:
    """首末快照日闭区间内 is_open=true 但无快照的交易日（升序）（#146）。

    集合差模式同 get_nav_coverage：trading_calendar 区间交易日集 − 区间快照日期集。
    语义边界：只统计 [first, last] 区间内部空洞；最新快照日之后尚未生成的日子
    不算 missing（属 catch-up 语义），首日之前同理。
    """
    trading_days = {
        row[0]
        for row in db.query(TradingCalendar.calendar_date).filter(
            TradingCalendar.calendar_date >= first_date,
            TradingCalendar.calendar_date <= last_date,
            TradingCalendar.is_open.is_(True),
            # 快照日序列是 SSE 口径；双日历后必须按 exchange 过滤，否则 HKEX 行混入（#777）
            TradingCalendar.exchange == SSE_EXCHANGE,
        ).all()
    }
    snapshot_days = {
        row[0]
        for row in db.query(PortfolioValueSnapshot.snapshot_date).filter(
            PortfolioValueSnapshot.portfolio_code == portfolio_code,
            PortfolioValueSnapshot.snapshot_date >= first_date,
            PortfolioValueSnapshot.snapshot_date <= last_date,
        ).all()
    }
    return sorted(trading_days - snapshot_days)


def compute_catchup_pending_dates(
    db: Session,
    latest_snapshot_date: Optional[date],
) -> List[date]:
    """最新快照日之后至业务昨日应生成而未生成的 SSE 交易日（升序，#906）。

    与 compute_missing_snapshot_dates 的内部空洞互补：trailing gap 属 catch-up
    语义、不算 missing（#146），本函数把这段缺口量化为读侧「停更」信号——
    修复 A 挡住的正是最新快照日之后的推进，missing_dates 检测不到。
    区间 (latest_snapshot_date, business_yesterday()]，无快照基线
    （latest=None）返回空，与 missing_dates「无基线为空」同构；
    台账型与非 active（closed 刻意停更）排除由调用方（status 端点）负责。
    只读交易日历、不需要组合 scoped 数据，故不带 portfolio_code 参数
    （L2 r1：死参数漂移）。
    """
    if latest_snapshot_date is None:
        return []
    yesterday = business_yesterday()
    if yesterday <= latest_snapshot_date:
        return []
    return [
        row[0]
        for row in db.query(TradingCalendar.calendar_date).filter(
            TradingCalendar.calendar_date > latest_snapshot_date,
            TradingCalendar.calendar_date <= yesterday,
            TradingCalendar.is_open.is_(True),
            # 快照日序列是 SSE 口径（与 compute_missing_snapshot_dates 同，#777）
            TradingCalendar.exchange == SSE_EXCHANGE,
        ).order_by(TradingCalendar.calendar_date.asc()).all()
    ]


def validate_snapshot_dependencies(
    db: Session,
    portfolio_code: str,
    target_date: date,
    static_only: bool = False
) -> List[Dict[str, Any]]:
    """
    校验生成快照所需的依赖数据
    
    Args:
        db: 数据库会话
        portfolio_code: 组合代码
        target_date: 目标日期
        static_only: 仅执行静态检查项（交易日、净值完整性），用于 recalculate
            的整区间预校验（issue #58）。pending 申赎/事件会被重算循环内的
            auto_confirm 逐日消化，属于重算的正常输入，纳入预校验会误杀
            合法重算，故归为动态项排除。检查项的静态/动态归类以本函数为
            单一事实来源，新增检查项时须在此处显式归类。
        
    Returns:
        校验结果列表
    """
    checks = []
    
    # 1. 检查交易日（静态）
    checks.append(_check_trading_day(db, target_date))
    
    # 2. 检查pending交易（动态：会被重算循环内 auto_confirm 消化）
    if not static_only:
        checks.append(_check_pending_transactions(db, portfolio_code, target_date))
    
    # 3. 检查净值数据完整性（静态）
    checks.append(_check_price_data_completeness(db, portfolio_code, target_date))
    
    # 4. 检查分红事件状态（动态：会被重算循环内 auto_confirm 消化）
    if not static_only:
        checks.append(_check_share_change_events(db, portfolio_code, target_date))
    
    return checks


# ==================== 内部辅助函数 ====================

def _validate_portfolio(db: Session, portfolio_code: str):
    """校验组合是否存在且为active状态"""
    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise ValueError(f"组合 {portfolio_code} 不存在")
    # issue #905 类型闸门：台账型不进快照链（抛领域码，router 原样上抛）
    from app.services.portfolio_service import assert_nav_portfolio
    assert_nav_portfolio(portfolio)
    if portfolio.status != "active":
        raise ValueError(f"组合 {portfolio_code} 未激活，当前状态: {portfolio.status}")


def _validate_trading_day(db: Session, target_date: date):
    """校验目标日期是否为交易日"""
    if not _is_trading_day(db, target_date):
        raise ValueError(f"{target_date} 不是交易日，无法生成快照")


def _is_trading_day(db: Session, target_date: date) -> bool:
    """检查指定日期是否为交易日（委托给 trading_utils）"""
    return _trading_utils_is_trading_day(db, target_date)


def _validate_snapshot_continuity(db: Session, portfolio_code: str, target_date: date):
    """
    校验快照连续性（[快照规则](../../../docs/reference/business-constraints.md#rule-snapshot)）：
    - 无快照时（首次生成）不限制；
    - target_date == 最新快照日：允许（重建最新一日，无空洞、无下游依赖）；
    - target_date == 最新快照日的下一个交易日：允许（正常顺延）；
    - 其他情况（跳过交易日、或重建其后仍有快照的中间日）拒绝。
    """
    latest = db.query(func.max(PortfolioValueSnapshot.snapshot_date)).filter(
        PortfolioValueSnapshot.portfolio_code == portfolio_code
    ).scalar()
    if latest is None or target_date == latest:
        return
    expected = try_get_next_trading_day(db, latest, days=1)
    if expected is None:
        # 日历耗尽不是「不连续」：报 SNAPSHOT_NOT_CONTINUOUS 会指名一个并不存在的
        # 期望日（旧回退返回 latest 本身）。如实归因到日历缺失。
        raise BusinessError(
            code="CALENDAR_NOT_SYNCED",
            message=f"交易日历中找不到最新快照日 {latest} 之后的交易日，请先同步交易日历",
        )
    if target_date == expected:
        return
    if target_date < latest:
        message = (
            f"{target_date} 早于最新快照日 {latest}，不允许单独重建中间快照，"
            f"请使用重算接口（recalculate）"
        )
    else:
        message = (
            f"快照必须按交易日连续生成：最新快照日为 {latest}，"
            f"下一个应生成 {expected}，不允许跳过生成 {target_date}"
        )
    raise BusinessError(code="SNAPSHOT_NOT_CONTINUOUS", message=message)


def _cascade_unconfirm_subscriptions(
    db: Session, portfolio_code: str, snapshot_date: date
) -> List[Dict[str, Any]]:
    """
    级联回退依赖指定日期快照的申购/赎回。

    查找所有 status='confirmed' 且 apply_date == snapshot_date 的记录，
    因为它们使用了该快照的 NAV 进行确认，快照被删后必须回退。
    同时删除关联的 CASH trade（transfer_group = "sub_{id}"）。

    任一笔回退失败即向上抛出、整体中止（#203）：级联先于快照删除执行，
    失败时不删任何快照，对齐重算「要么完整成功、要么无变化」口径。
    旧实现以 except Exception 吞错继续，曾致「快照已删但申购仍 confirmed」
    孤儿记录（issue #203）。

    Returns:
        被回退的记录信息列表
    """
    confirmed_subs = (
        db.query(Subscription)
        .filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.apply_date == snapshot_date,
            Subscription.status == "confirmed",
        )
        .all()
    )

    unconfirmed_list = []
    # 不另写审计：回退委派给 unconfirm_single_subscription，其内部已逐条留 unconfirm 痕，
    # 再叠 cascade_unconfirm 即对同一事实重复记账（对比事件级联为就地改字段，须自带埋点）
    for sub in confirmed_subs:
        unconfirm_single_subscription(db, sub, check_snapshot=False, auto_flush=False)
        unconfirmed_list.append({
            "id": sub.id,
            "sub_type": sub.sub_type,
            "confirm_date": snapshot_date.isoformat(),
            "action": "unconfirmed",
        })
        logger.info(
            f"级联取消确认: subscription_id={sub.id}, "
            f"portfolio={portfolio_code}, snapshot_date={snapshot_date}"
        )

    return unconfirmed_list


def _cascade_unconfirm_share_change_events(
    db: Session, portfolio_code: str, snapshot_date: date
) -> List[Dict[str, Any]]:
    """
    级联回退依赖指定日期持仓快照的 confirmed 事件。
    仅回退 entitlement_date == snapshot_date 的事件——其确认数据
    （entitlement_shares）来自被删除的 entitlement_date 持仓快照，故需回退。
    ex_date == snapshot_date 但 entitlement_date < snapshot_date 的事件，
    其依赖的持仓快照未删除，数据仍有效，保持 confirmed（重新生成快照时被重新应用）。
    只处理父/独立记录（parent_event_id IS NULL），子记录被物理删除。
    """
    events = db.query(ShareChangeEvent).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        ShareChangeEvent.status == "confirmed",
        ShareChangeEvent.parent_event_id.is_(None),  # 只处理父/独立记录
        ShareChangeEvent.entitlement_date == snapshot_date,  # 只回退持仓快照被删的
    ).all()

    result = []
    for event in events:
        # 父记录：先物理删除所有子记录（确保 regen 重确认不重复拆分）
        children_deleted = db.query(ShareChangeEvent).filter(
            ShareChangeEvent.parent_event_id == event.id
        ).delete(synchronize_session=False)

        # 回退前的确认数据（就地清空，无 service 委派，故须在此留痕）
        _audit_old = {
            "status": event.status,
            "entitlement_shares": event.entitlement_shares,
            "shares_before": event.shares_before,
            "shares_change": event.shares_change,
            "shares_after": event.shares_after,
            "cash_change": event.cash_change,
        }

        # 然后回退父记录本身
        event.status = "pending"
        event.confirmed_at = None
        event.entitlement_shares = None
        event.shares_before = None
        # issue #263：forced_adjustment 的 shares_change/shares_after/cash_change 是
        # 用户直填值（唯一存处），回退不得清空，否则重算重确认时静默丢失调整量；
        # 其余类型的这些字段为确认时计算值，照常清空
        if event.event_type != "forced_adjustment":
            event.shares_change = None
            event.shares_after = None
            event.cash_change = None
        result.append({"id": event.id, "action": "unconfirmed"})
        logger.info(
            f"级联取消确认事件: event_id={event.id}, "
            f"portfolio={portfolio_code}, snapshot_date={snapshot_date}"
        )

        record_audit(
            db,
            action=ACTION_CASCADE_UNCONFIRM,
            resource_type=RESOURCE_SHARE_CHANGE_EVENT,
            resource_id=str(event.id),
            resource_name=f"{portfolio_code}/{event.event_type}",
            old_value=_audit_old,
            new_value={
                "status": "pending",
                "reason": "snapshot_deleted",
                "snapshot_date": snapshot_date,
                "deleted_children": children_deleted,
            },
        )

    return result


def _delete_existing_snapshots(
    db: Session, portfolio_code: str, target_date: date
) -> Dict[str, Any]:
    """
    删除指定日期的三张快照表记录。

    删除前先级联回退依赖该快照的已确认申购/赎回。
    """
    # 先级联回退依赖该快照的申购（含 CASH trade）
    cascaded = _cascade_unconfirm_subscriptions(db, portfolio_code, target_date)
    # 级联回退依赖该快照的事件
    cascaded_events = _cascade_unconfirm_share_change_events(db, portfolio_code, target_date)
    # #40 改进4：级联回退详情日志
    logger.info(
        f"级联回退: portfolio={portfolio_code}, date={target_date}, "
        f"subscriptions={len(cascaded)}, events={len(cascaded_events)}"
    )

    # #40 改进2：用 db.execute(delete()) 绕过 instance-level before_delete listener
    # （bulk SQL delete 不触发 mapper event，明确表达内部快照删除意图）
    pp_deleted = db.execute(
        delete(PortfolioPosition).where(
            PortfolioPosition.portfolio_code == portfolio_code,
            PortfolioPosition.snapshot_date == target_date,
        )
    ).rowcount
    
    nav_deleted = db.execute(
        delete(PortfolioValueSnapshot).where(
            PortfolioValueSnapshot.portfolio_code == portfolio_code,
            PortfolioValueSnapshot.snapshot_date == target_date,
        )
    ).rowcount

    ih_deleted = db.execute(
        delete(InvestorHolding).where(
            InvestorHolding.portfolio_code == portfolio_code,
            InvestorHolding.snapshot_date == target_date,
        )
    ).rowcount

    # generate_daily_snapshots 每次都先调本函数；空删除不留痕，否则淹没审计日志
    if pp_deleted or nav_deleted or ih_deleted or cascaded or cascaded_events:
        record_audit(
            db,
            action=ACTION_DELETE,
            resource_type=RESOURCE_SNAPSHOT,
            resource_id=target_date.isoformat(),
            resource_name=portfolio_code,
            old_value={
                "deleted": {
                    "portfolio_position": pp_deleted,
                    "portfolio_value_snapshot": nav_deleted,
                    "investor_holding": ih_deleted,
                },
                "cascaded_subscriptions": [c["id"] for c in cascaded],
                "cascaded_events": [e["id"] for e in cascaded_events],
            },
        )

    return {
        "cascaded_subscriptions": cascaded,
        "cascaded_events": cascaded_events,
        "deleted": {
            "portfolio_position": pp_deleted,
            "portfolio_value_snapshot": nav_deleted,
            "investor_holding": ih_deleted,
        },
    }


def _generate_portfolio_position(
    db: Session,
    portfolio_code: str,
    target_date: date
) -> Tuple[List[PortfolioPosition], List[Dict[str, Any]]]:
    """
    生成持仓快照
    
    逻辑：
    1. 获取前一日快照作为基准
    2. 应用期间内所有已确认交易
    3. 获取目标日价格计算市值
    4. 计算冻结字段

    Returns:
        (positions, warnings) 元组。warnings 为非阻断告警列表：
        - event_zeroed_position（issue #278）：份额变动事件应用后持仓份额 ≤ 0。

    Raises:
        BusinessError: NEGATIVE_CASH（issue #203，原 #71 告警升级）——CASH 条目
        cash_amount < 0 时阻断生成，快照不得落库负现金。
        BusinessError: POSITION_NOT_FOUND（issue #278），两种情形均不得静默、
        须先修正事件再生成——
        ① 份额变动事件指向不存在的持仓行；
        ② 份额变动事件作用于现金行（cash_amount IS NOT NULL 的行，行存在但
           不得承载份额变动）。
    """
    # 获取前一日最新快照日期
    prev_snapshot = db.query(func.max(PortfolioPosition.snapshot_date)).filter(
        PortfolioPosition.portfolio_code == portfolio_code,
        PortfolioPosition.snapshot_date < target_date
    ).scalar()
    
    # 初始化持仓字典（从前一日快照）
    positions = {}
    if prev_snapshot:
        prev_positions = db.query(PortfolioPosition).filter(
            PortfolioPosition.portfolio_code == portfolio_code,
            PortfolioPosition.snapshot_date == prev_snapshot
        ).all()
        
        for pos in prev_positions:
            # #93: IN_TRANSIT 行不继承（每日独立计算）
            if pos.product_code in IN_TRANSIT_PRODUCTS.values():
                continue
            if pos.product_code == "CASH":
                key = ("CASH", "", pos.platform_code)
                positions[key] = {
                    "shares": None,
                    "cash_amount": Decimal(str(pos.cash_amount or 0)),
                    "cost_price": None,
                }
                continue
            key = (pos.product_code, pos.market, pos.platform_code)
            positions[key] = {
                "shares": Decimal(str(pos.shares or 0)),
                "cash_amount": Decimal(str(pos.cash_amount or 0)) if pos.cash_amount is not None else None,
                # 按 is not None 判定：0 成本价是合法状态（基数已全部收回），
                # 按真值折叠会让隔日重建把 0 读成 NULL、持有收益退化为未知
                "cost_price": Decimal(str(pos.cost_price)) if pos.cost_price is not None else None,
            }
    
    # 应用期间内的已确认交易（从prev_snapshot次日到target_date）
    start_apply_date = prev_snapshot + timedelta(days=1) if prev_snapshot else target_date
    
    # 处理买入交易
    buy_trades = db.query(Trade).filter(
        Trade.portfolio_code == portfolio_code,
        Trade.trade_type == "buy",
        Trade.status == "confirmed",
        Trade.confirm_date >= start_apply_date,
        Trade.confirm_date <= target_date
    ).all()
    
    for trade in buy_trades:
        if trade.product_code == "CASH":
            cash_key = ("CASH", "", trade.platform_code)
            if cash_key not in positions:
                positions[cash_key] = {"shares": None, "cash_amount": Decimal("0"), "cost_price": None}
            positions[cash_key]["cash_amount"] += Decimal(str(trade.amount or 0))
            continue
        key = (trade.product_code, trade.market, trade.platform_code)
        if key not in positions:
            positions[key] = {
                "shares": Decimal("0"),
                "cash_amount": None,
                "cost_price": None,
            }

        new_shares = Decimal(str(trade.shares or 0))
        new_price = Decimal(str(trade.price or 0))
        old_shares = positions[key]["shares"]
        old_cost = positions[key]["cost_price"] or Decimal("0")

        # 加权平均成本价在产生点 quantize_nav，不把 4 位收口外包给方言默认行为（#691；
        # 分叉机制与完整论据见下方无本金额事件摊薄点的注释）。else 分支的 new_price
        # 来自 Trade.price = Numeric(10,4)，恒不超过 4 位，无需量化。
        if old_shares > 0:
            positions[key]["cost_price"] = quantize_nav(
                (old_shares * old_cost + new_shares * new_price) / (old_shares + new_shares)
            )
        else:
            positions[key]["cost_price"] = new_price

        positions[key]["shares"] += new_shares
    
    # 处理卖出交易
    sell_trades = db.query(Trade).filter(
        Trade.portfolio_code == portfolio_code,
        Trade.trade_type == "sell",
        Trade.status == "confirmed",
        Trade.confirm_date >= start_apply_date,
        Trade.confirm_date <= target_date
    ).all()
    
    for trade in sell_trades:
        if trade.product_code == "CASH":
            cash_key = ("CASH", "", trade.platform_code)
            if cash_key not in positions:
                positions[cash_key] = {"shares": None, "cash_amount": Decimal("0"), "cost_price": None}
            positions[cash_key]["cash_amount"] -= Decimal(str(trade.amount or 0))
            continue
        key = (trade.product_code, trade.market, trade.platform_code)
        if key in positions:
            positions[key]["shares"] -= Decimal(str(trade.shares or 0))

    # 应用份额变动事件（窗口内 confirmed）
    # 只读取 platform_code IS NOT NULL 的子记录/平台级记录，跳过基金级父记录
    # 按 entitlement_date 升序处理
    # 窗口约束：share_effective_date >= start_apply_date 避免重复累加已经在前一日
    # 快照中反映的事件。#743：判键由 ex_date 改为 share_effective_date（再投资设了
    # share_confirm_date 时取之，否则回落 ex_date），份额与 #673 成本摊薄随之移到
    # 份额到账日——同日登记/除息的事件在除息日只产生应收、不改份额。
    confirmed_events = db.query(ShareChangeEvent).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        ShareChangeEvent.status == "confirmed",
        ShareChangeEvent.share_effective_date >= start_apply_date,
        ShareChangeEvent.share_effective_date <= target_date,
        ShareChangeEvent.platform_code.isnot(None),  # 跳过基金级父记录
    ).order_by(ShareChangeEvent.entitlement_date.asc()).all()

    cash_events = db.query(ShareChangeEvent).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        ShareChangeEvent.status == "confirmed",
        ShareChangeEvent.platform_code.isnot(None),
        ShareChangeEvent.event_type.in_(CASH_EFFECT_EVENT_TYPES),
        ShareChangeEvent.cash_effective_date >= start_apply_date,
        ShareChangeEvent.cash_effective_date <= target_date,
        ShareChangeEvent.cash_change != 0,
    ).all()
    for event in cash_events:
        cash_key = ("CASH", "", event.platform_code)
        if cash_key not in positions:
            positions[cash_key] = {"shares": None, "cash_amount": Decimal("0"), "cost_price": None}
        positions[cash_key]["cash_amount"] += Decimal(str(event.cash_change))

    warnings: List[Dict[str, Any]] = []

    for event in confirmed_events:
        if event.event_type == "cash_dividend":
            continue

        # 纯现金调整（无份额变动）不进份额应用段——如对 CASH 产品的合法现金修正
        # （#279 放行），其 fund_key 恰好命中现金行，若无此守卫会被现金行守卫误杀
        if event.shares_change is None:
            continue

        # 按平台精确匹配持仓
        fund_key = (event.product_code, event.market, event.platform_code)

        if fund_key not in positions:
            # issue #278：事件指向不存在的持仓行（如 LOF market 误填、平台无持仓）
            # 不得静默新建 0 份额行——那会让变动静默丢失或产出 market_value=None 幽灵行，
            # 硬拒绝、由调用方回滚，须先修正（unconfirm→改产品/市场/平台→重确认）事件
            raise BusinessError(
                code="POSITION_NOT_FOUND",
                message=(
                    f"份额变动事件指向不存在的持仓: {event.product_code}({event.market}) "
                    f"平台 {event.platform_code}（事件 id={event.id}, ex_date={event.ex_date}），"
                    f"请先取消确认并修正事件后重新生成快照"
                ),
                details={
                    "event_id": event.id,
                    "product_code": event.product_code,
                    "market": event.market,
                    "platform_code": event.platform_code,
                    "target_date": target_date.isoformat(),
                },
            )

        if positions[fund_key]["cash_amount"] is not None:
            # issue #278：份额事件不得作用于现金行（cash_amount IS NOT NULL 行，
            # 如 CASH 产品 market="" 恰好命中），否则份额会在构建阶段被静默丢弃
            raise BusinessError(
                code="POSITION_NOT_FOUND",
                message=(
                    f"份额变动事件不得作用于现金行: {event.product_code}({event.market}) "
                    f"平台 {event.platform_code}（事件 id={event.id}）"
                ),
                details={
                    "event_id": event.id,
                    "product_code": event.product_code,
                    "market": event.market,
                    "platform_code": event.platform_code,
                    "target_date": target_date.isoformat(),
                },
            )

        old_shares = Decimal(str(positions[fund_key]["shares"] or 0))

        # 使用确认时预计算的 shares_change（不重算）
        if event.shares_change is not None:
            new_shares = old_shares + Decimal(str(event.shares_change))
            positions[fund_key]["shares"] = new_shares

            # 无本金额事件摊薄成本价（#673）：这类事件的份额变动不携带外部资金进出，
            # 成本基数（shares × cost_price）必须守恒，否则免成本份额被按原成本价计入
            # 本金，holding_profit 系统性低估（口径见 CAPITAL_FREE_SHARE_EVENT_TYPES）。
            # 三条守卫各管一件事：cost_price 为 NULL 的历史行无基数可守恒；
            # new_shares <= 0 是**除数**（零除），交给下面的打空告警路径；
            # old_shares 只豁免负份额脏数据，**为 0 必须放行**——同窗口先卖光再来
            # 白得份额时基数本就是 0，摊出 0 成本价才守恒，挡住它会让白得份额贴上
            # 卖出前的旧单价（即 #673 的症状本身）。0 成本价是可表示的合法状态，
            # 写库与次日读回都按 is not None 判定，不得按真值折叠成 NULL。
            # 用 quantize_nav 而非 .quantize()、也不裸交给数据库收口：① 本模块在
            # test_quantize.py 的 _FINANCIAL_GUARD_MODULES 内，直接量化即红；② .quantize()
            # 缺省 HALF_EVEN，与 MySQL Numeric(10,4) 的 half-away-from-zero 在第 5 位恰为 5
            # 时结果不同（#428）；③ 不量化则由各方言自行收口，而 MySQL 在 INSERT 时按
            # DECIMAL(10,4) 舍入、SQLite 不强制列标度故存成二进制 float 于读回时收口，
            # float 表示误差会让同一值两侧落不同结果（45 个边界值实测分叉 26 个，机制与
            # 实例见 #691）。在产生点量化则两侧必然同值。
            old_cost = positions[fund_key]["cost_price"]
            if (
                event.event_type in CAPITAL_FREE_SHARE_EVENT_TYPES
                and old_cost is not None
                and old_shares >= 0
                and new_shares > 0
            ):
                positions[fund_key]["cost_price"] = quantize_nav(
                    old_shares * old_cost / new_shares
                )

            if new_shares <= 0:
                # issue #278：负向调整打空持仓行——清零是合法场景（如调仓清零后补录调整），
                # 但不得静默消失，仿 #71 负现金产出可观测 warning（不阻断生成）
                warnings.append({
                    "type": "event_zeroed_position",
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "product_code": event.product_code,
                    "market": event.market,
                    "platform_code": event.platform_code,
                    "shares_after": float(new_shares),
                    "snapshot_date": target_date.isoformat(),
                })
                logger.warning(
                    f"份额变动事件打空持仓行: portfolio={portfolio_code}, "
                    f"event_id={event.id}, {event.product_code}({event.market}) "
                    f"平台 {event.platform_code}, 应用后份额={new_shares}, date={target_date}"
                )

    # CASH 持仓：应用 manual_market_value 绝对覆盖（日期精确匹配）
    # 现金行判定：cash_amount 非 NULL（CHECK 约束保证 shares/cash_amount 恰有其一，#128）
    for key, pos_data in list(positions.items()):
        if pos_data.get("cash_amount") is not None:
            _, _, plat_code = key
            manual = db.query(ManualMarketValue).filter(
                ManualMarketValue.portfolio_code == portfolio_code,
                ManualMarketValue.platform_code == plat_code,
                ManualMarketValue.product_code == "CASH",
                ManualMarketValue.value_date == target_date,
            ).first()
            if manual:
                pos_data["cash_amount"] = Decimal(str(manual.market_value))

    # #743：把生成中的内存持仓交给在途计算——同日登记/除息的再投资事件，其基数
    # 正是本日尚未落库的持仓份额（pending 时 entitlement_shares 为空，读库必落空）
    in_transit = _compute_in_transit_amounts(
        db, portfolio_code, target_date, live_positions=positions
    )
    for (platform_code, direction), amount in in_transit.items():
        product_code = IN_TRANSIT_PRODUCTS[direction]
        key = (product_code, "", platform_code)
        positions[key] = {
            "shares": None,
            "cash_amount": amount,  # 始终正数
            "cost_price": None,
        }

    # 构建最终的持仓快照对象
    result_positions = []
    # issue #96：严格净值匹配，缺失产品收集后统一抛 MISSING_NAV
    missing_nav: List[str] = []
    # #1198：例外已确认但沿用陈旧度超限的结构化明细，进 MISSING_NAV details
    carry_forward_rejected: List[Dict[str, Any]] = []
    # #1198 PR2：全量结构化缺价明细（待办可见与候选登记共用），与 missing 字符串列表并行
    missing_detail: List[Dict[str, Any]] = []
    for (product_code, market, platform_code), pos_data in positions.items():
        # 跳过零持仓（现金允许为0但不跳过，保留现金持仓记录）
        is_cash = pos_data["cash_amount"] is not None
        is_in_transit = product_code in IN_TRANSIT_PRODUCTS.values()
        if not is_cash:
            if pos_data["shares"] is not None and pos_data["shares"] <= 0 and (pos_data.get("cash_amount") or Decimal("0")) <= 0:
                continue  # 跳过零持仓
        
        # 获取产品价格
        product = db.query(Product).filter(
            Product.code == product_code,
            Product.market == market
        ).first()
        
        unit_price = None
        market_value = None
        actual_price_date = None
        carried_forward = False

        if is_cash:
            # 现金/在途资产：市值即金额
            market_value = pos_data["cash_amount"]
        elif product:
            # 严格净值匹配（#96/#178 起，#228 起改由 nav_lag_days 驱动）：
            # nav_lag_days=0 严格取 target_date 当日价；=N>0 严格取前第 N 个交易日净值
            # （场外 QDII / 互认基金 N=1），禁止向前回退。is_qdii 不参与取价判断。
            # #1198 起经统一解析层：仅已确认的产品级非披露日例外允许沿用最近已入库净值。
            resolution = _resolve_snapshot_nav_price(db, product, target_date)

            if resolution.failure is None:
                unit_price = resolution.unit_price
                actual_price_date = resolution.actual_price_date
                carried_forward = resolution.carried_forward
                # 市值同为产生点量化（#691 并入）：2 位份额 × 4 位净值最长按 6 位落库，
                # 交给方言收口会与 cost_price 同样分叉。逐行收口后 total_value 从「求和
                # 后一次舍入」变为「Σ 行市值」，与读侧按行聚合的口径一致。
                market_value = quantize_nav(pos_data["shares"] * unit_price)
            else:
                missing_nav.append(
                    f"{product_code}({market}) "
                    f"[{resolution.nav_rule}={resolution.nominal_date}]"
                )
                missing_detail.append(
                    _build_missing_nav_detail(
                        db, product, target_date, resolution, portfolio_code
                    )
                )
                if resolution.failure.get("reason") == "stale":
                    carry_forward_rejected.append(resolution.failure)
        else:
            # #906：悬空产品码（product 行缺失）视同缺价，并入 MISSING_NAV 响亮失败。
            # 不得静默留 None 市值——汇总侧对 None 按 0 累加，会产出系统性偏小且
            # 无告警的净值（#701「『缺价』只有一种形态」同族）。抛出点在 db.add_all
            # 之前，调用方整体回滚，不留半截快照。
            missing_nav.append(f"{product_code}({market}) [产品行缺失]")
            missing_detail.append(
                _product_missing_detail(portfolio_code, target_date, product_code, market)
            )

        # 计算冻结份额（pending卖出）
        if is_in_transit:
            frozen_shares = Decimal("0")
        else:
            frozen_shares = _calculate_frozen_shares(db, portfolio_code, product_code, market, target_date)
        # 计算冻结金额（pending CASH sells，仅 CASH 持仓行；#40 改进1）
        if is_in_transit:
            frozen_amount = Decimal("0")
        elif is_cash:
            frozen_amount = _calculate_frozen_amount(db, portfolio_code, platform_code, target_date)
        else:
            frozen_amount = Decimal("0")
        
        position = PortfolioPosition(
            portfolio_code=portfolio_code,
            platform_code=platform_code,
            product_code=product_code,
            market=market,
            shares=float(pos_data["shares"]) if pos_data["shares"] and not is_cash else None,
            cash_amount=float(pos_data["cash_amount"]) if is_cash and pos_data["cash_amount"] is not None else None,
            frozen_shares=float(frozen_shares) if frozen_shares > 0 else 0,
            frozen_amount=float(frozen_amount) if frozen_amount > 0 else 0,
            cost_price=float(pos_data["cost_price"]) if pos_data["cost_price"] is not None else None,
            unit_price=float(unit_price) if unit_price else None,
            market_value=float(market_value) if market_value is not None else None,
            actual_price_date=actual_price_date,
            carried_forward=carried_forward,
            snapshot_date=target_date
        )
        result_positions.append(position)
    
    # issue #96：任一持仓缺少所需净值即拒绝生成（抛出点在 db.add_all 之前，
    # REST/CLI/重算路径均由调用方整体回滚，不产生半截快照）
    if missing_nav:
        details = {
            "portfolio_code": portfolio_code,
            "target_date": target_date.isoformat(),
            "missing": missing_nav,
            "missing_detail": missing_detail,
        }
        if carry_forward_rejected:
            details["carry_forward_rejected"] = carry_forward_rejected
        raise BusinessError(
            code="MISSING_NAV",
            message=f"快照生成失败，以下持仓缺少所需净值: {'; '.join(missing_nav)}",
            details=details,
        )

    # issue #203（原 #71）：负现金从告警升级为阻断——快照不得落库负现金。
    # 现金充足性由消费点保证（赎回确认 INSUFFICIENT_CASH 等），生成期命中即数据
    # 异常，拒绝生成交由调用方修正；raise 点在 db.add_all 之前，调用方整体回滚。
    # 存量负现金脏数据经 status 端点 negative_cash_platforms 暴露（运维处置）。
    negative_cash_rows = [
        pos for pos in result_positions
        if pos.product_code == "CASH"
        and pos.cash_amount is not None
        and Decimal(str(pos.cash_amount)) < 0
    ]
    if negative_cash_rows:
        negative_detail = [
            {"platform_code": pos.platform_code, "cash_amount": float(pos.cash_amount)}
            for pos in negative_cash_rows
        ]
        logger.error(
            f"负现金阻断快照生成: portfolio={portfolio_code}, date={target_date}, "
            f"platforms={[(d['platform_code'], d['cash_amount']) for d in negative_detail]}"
        )
        raise BusinessError(
            code="NEGATIVE_CASH",
            message=(
                f"快照生成失败：{target_date} 平台现金为负"
                + "".join(
                    f"（{d['platform_code']}：{d['cash_amount']}）" for d in negative_detail
                )
                + "，请先修正现金流水（取消消耗该现金的下游交易/赎回）后重试"
            ),
            details={
                "portfolio_code": portfolio_code,
                "target_date": target_date.isoformat(),
                "negative_cash": negative_detail,
            },
        )

    return result_positions, warnings


def _generate_portfolio_value_snapshot(
    db: Session,
    portfolio_code: str,
    target_date: date,
    positions: List[PortfolioPosition]
) -> PortfolioValueSnapshot:
    """
    生成组合市值快照
    
    逻辑：
    1. 计算总市值 = Σ(持仓市值) + 现金余额
    2. 获取总份额
    3. 计算净值 = total_value / total_shares
    """
    # 计算总市值
    total_value = Decimal("0")
    for pos in positions:
        if pos.market_value is not None:
            total_value += Decimal(str(pos.market_value))
        elif pos.cash_amount is not None:
            total_value += Decimal(str(pos.cash_amount))
    
    # 获取总份额：前序快照 + 窗口内申赎变动（与 _generate_portfolio_position 增量法一致）
    prev_pvs_date = db.query(func.max(PortfolioValueSnapshot.snapshot_date)).filter(
        PortfolioValueSnapshot.portfolio_code == portfolio_code,
        PortfolioValueSnapshot.snapshot_date < target_date
    ).scalar()

    prev_pvs = None
    if prev_pvs_date:
        prev_pvs = db.query(PortfolioValueSnapshot).filter(
            PortfolioValueSnapshot.portfolio_code == portfolio_code,
            PortfolioValueSnapshot.snapshot_date == prev_pvs_date
        ).first()
        total_shares = Decimal(str(prev_pvs.total_shares or 0))

        # 窗口内申购确认份额（前序快照次日 ~ 目标日）
        confirm_start = prev_pvs_date + timedelta(days=1)
        subscribe_shares = db.query(func.sum(Subscription.shares)).filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.sub_type == "subscribe",
            Subscription.status == "confirmed",
            Subscription.confirm_date >= confirm_start,
            Subscription.confirm_date <= target_date
        ).scalar()
        redeem_shares = db.query(func.sum(Subscription.shares)).filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.sub_type == "redeem",
            Subscription.status == "confirmed",
            Subscription.confirm_date >= confirm_start,
            Subscription.confirm_date <= target_date
        ).scalar()

        total_shares += Decimal(str(subscribe_shares or 0)) - Decimal(str(redeem_shares or 0))
    else:
        # 首次快照：无前序快照，使用市值作为初始份额（NAV=1.0，份额=金额）
        # 份额产生点：量化到 2 位，与首次申购确认份额（amount/1.0 量化）口径一致
        # 极小值边界：若 total_value 在 (0, 0.01) 区间，量化后 total_shares=0.00，
        # 后续走 total_shares<=0 分支 unit_price 固定 1.0000 作为兜底，属预期设计
        total_shares = quantize_shares(total_value) if total_value > 0 else Decimal("1")
    
    # 计算净值
    if total_shares > 0:
        unit_price = total_value / total_shares
    else:
        unit_price = Decimal("1.0000")
    
    # 计算冻结份额（pending赎回）
    frozen_shares = _calculate_portfolio_frozen_shares(db, portfolio_code, target_date)
    
    # 计算净值涨跌幅（#40 改进1，复用已查到的 prev_pvs）
    if prev_pvs and prev_pvs.unit_price and prev_pvs.unit_price > 0:
        unit_price_change_pct = (unit_price - Decimal(str(prev_pvs.unit_price))) / Decimal(str(prev_pvs.unit_price))
    else:
        unit_price_change_pct = Decimal("0")
    
    # #93: 在途资金合计
    in_transit_total = sum(
        Decimal(str(pos.cash_amount)) for pos in positions
        if pos.product_code in IN_TRANSIT_PRODUCTS.values() and pos.cash_amount
    )

    # #421：按列标度量化为 Decimal 而非 float()——审计载荷经 default=str 落保标度
    # 字符串（float 会丢标度、且 0.1 类值落 JSON 会带二进制误差），与 DB 读回类型一致
    # #428：4 位口径改用 quantize_nav（显式 ROUND_HALF_UP）——此前各自写
    # Decimal("0.0001") 且不传 rounding=，实际是 Decimal 缺省的 HALF_EVEN
    snapshot = PortfolioValueSnapshot(
        portfolio_code=portfolio_code,
        snapshot_date=target_date,
        total_value=quantize_nav(total_value),
        total_shares=quantize_shares(total_shares),
        unit_price=quantize_nav(unit_price),
        unit_price_change_pct=quantize_nav(unit_price_change_pct),
        frozen_shares=quantize_shares(frozen_shares),
        in_transit_total=quantize_nav(in_transit_total),
    )
    
    return snapshot


def _generate_investor_holding(
    db: Session,
    portfolio_code: str,
    target_date: date,
    value_snapshot: PortfolioValueSnapshot
) -> List[InvestorHolding]:
    """
    生成投资人份额快照
    
    逻辑：
    1. 获取前一日各投资人份额
    2. 应用期间内的申购/赎回确认
    3. 计算冻结份额
    """
    # 获取前一日最新快照日期
    prev_snapshot_date = db.query(func.max(InvestorHolding.snapshot_date)).filter(
        InvestorHolding.portfolio_code == portfolio_code,
        InvestorHolding.snapshot_date < target_date
    ).scalar()
    
    # 获取所有投资人
    investors = db.query(Investor).all()
    
    result_holdings = []
    
    for investor in investors:
        # 获取前一日份额
        prev_shares = Decimal("0")
        prev_cost = Decimal("0")
        
        if prev_snapshot_date:
            prev_holding = db.query(InvestorHolding).filter(
                InvestorHolding.portfolio_code == portfolio_code,
                InvestorHolding.investor_code == investor.code,
                InvestorHolding.snapshot_date == prev_snapshot_date
            ).first()
            
            if prev_holding:
                prev_shares = Decimal(str(prev_holding.shares or 0))
                prev_cost = Decimal(str(prev_holding.cost_per_share or 0))
        
        # 应用期间内的申购/赎回
        start_apply_date = prev_snapshot_date + timedelta(days=1) if prev_snapshot_date else target_date
        
        # 申购
        subscribes = db.query(Subscription).filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.investor_code == investor.code,
            Subscription.sub_type == "subscribe",
            Subscription.status == "confirmed",
            Subscription.confirm_date >= start_apply_date,
            Subscription.confirm_date <= target_date
        ).all()
        
        for sub in subscribes:
            new_shares = Decimal(str(sub.shares or 0))
            new_price = Decimal(str(sub.unit_price or 0))
            
            # 加权平均成本
            if prev_shares > 0:
                prev_cost = (prev_shares * prev_cost + new_shares * new_price) / (prev_shares + new_shares)
            else:
                prev_cost = new_price
            
            prev_shares += new_shares
        
        # 赎回
        redeems = db.query(Subscription).filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.investor_code == investor.code,
            Subscription.sub_type == "redeem",
            Subscription.status == "confirmed",
            Subscription.confirm_date >= start_apply_date,
            Subscription.confirm_date <= target_date
        ).all()
        
        for sub in redeems:
            redeem_shares = Decimal(str(sub.shares or 0))
            prev_shares -= redeem_shares
        
        # 只保留有份额的投资人
        if prev_shares <= 0:
            continue
        
        # 计算冻结份额（pending赎回）
        frozen_shares = _calculate_investor_frozen_shares(
            db, portfolio_code, investor.code, target_date
        )
        
        # 派生字段（#40 改进1）：三列在产生点收口，不把 4 位舍入外包给方言（#696；
        # 分叉机制见 docs/rules/rule-precision.md「列标度不是收口点」）。total_cost 用
        # 落库口径的 cost_q 派生，行内自洽 total_cost == quantize_nav(份额×成本价)
        # （模型注释即此语义）；profit 为两个精确 4 位值之差，本身精确 4 位，无需再量化。
        cost_q = quantize_nav(prev_cost) if prev_cost > 0 else Decimal("0")
        market_value = quantize_nav(prev_shares * Decimal(str(value_snapshot.unit_price)))
        total_cost = quantize_nav(prev_shares * cost_q)
        profit = market_value - total_cost
        
        holding = InvestorHolding(
            portfolio_code=portfolio_code,
            investor_code=investor.code,
            snapshot_date=target_date,
            shares=float(prev_shares),
            frozen_shares=float(frozen_shares) if frozen_shares > 0 else 0,
            # #428：4 位口径经 quantize_nav（显式 HALF_UP），且不再 float()——#421 已把
            # 另一个构造点从 float 改回保标度 Decimal，此处同口径（列是 Numeric(10,4)）
            cost_per_share=cost_q if prev_cost > 0 else 0,
            # #696：三列同 #428 口径写标度 Decimal，MySQL 侧参数变精确字面量、
            # SQLite 侧行为不变（列是 Numeric(15,4)）
            market_value=market_value,
            total_cost=total_cost,
            profit=profit,
        )
        result_holdings.append(holding)
    
    return result_holdings


def _session_aborted(db: Session) -> bool:
    """探测 session 是否已进入「须先 rollback 才能再用」的状态（#419 兜底）。

    ORM flush 失败会把根因挂到 `SessionTransaction._rollback_exception`，此后任何
    需要 ACTIVE 态的操作都抛 `PendingRollbackError`——唯一解药是 `Session.rollback()`，
    逐条继续只会产出一串误导性条目。`Session.is_active` 是这条状态的公开读法
    （尚未开启事务时为 True，session 会 autobegin，故不会误判）。
    """
    return not db.is_active


def _auto_confirm_guarded(
    db: Session, entry: Dict[str, Any], confirm_fn: Callable[[], Any]
) -> bool:
    """单条自动确认包 session 级 savepoint 执行（#305，机制修正见 #419）。

    - BusinessError / DB 层失败（IntegrityError 等）：savepoint 内回滚，ORM 事务状态
      复位、外层事务保持可用，条目记 auto_confirm_failed 与 code/details，循环继续；
    - session 已废（连接级失效、`PendingRollbackError`、失败后仍不可用）或 savepoint
      回滚不掉（外层事务状态不可信）：条目记根因（code=SESSION_ABORTED）后返回 False，
      调用方终止本段——杜绝后续条目逐条产生误导性 PendingRollbackError。

    成功时回填 entry action=auto_confirmed/status=success。
    """
    # 进入前先探测可用性（#419 附带①）：session 已废时 begin_nested 自身就会抛，
    # 且此后每条都只会得到同一条 PendingRollbackError，直接终止本段。
    if _session_aborted(db):
        entry["action"] = "auto_confirm_failed"
        entry["code"] = "SESSION_ABORTED"
        entry["error"] = "session 已失效，终止本段自动确认"
        return False
    savepoint_broken = False
    sp = None
    try:
        # 必须是 **session 级** `db.begin_nested()` 而非 `db.connection().begin_nested()`：
        # 被守护的是 ORM 写入路径，flush 失败走 ORM 错误处理链——SQLAlchemy 会把根因挂到
        # 父 SessionTransaction 并回滚 session 持有的整个 DBAPI 事务，连接级 savepoint
        # 的回滚碰不到这两者（#419 实测：外层已 flush 的成果当场清零、下一条在守护之外
        # 就抛 PendingRollbackError）。session 级 savepoint 只回滚到自身、恢复 ORM 快照
        # 并把状态复位为 ACTIVE。
        # 显式 begin_nested/commit/rollback，不用 `with`：flush 失败时 SQLAlchemy 已自行
        # 回滚并关闭该 nested 事务，而 `with` 期间它仍是 session 的 _trans_context_manager，
        # conftest 的 after_transaction_end 监听器再 begin_nested() 会撞上
        # 「Can't operate on closed transaction inside context manager」把真实根因掩盖（实测）。
        sp = db.begin_nested()
        confirm_fn()
        db.flush()  # 强制约束错误在 savepoint 内暴露
        sp.commit()
    except Exception as e:
        # 只在 savepoint 仍是当前 nested 事务时回滚：flush 失败那条路 SQLAlchemy 已经
        # 回滚并关闭了它，再 rollback 只会抛 InvalidRequestError 掩盖真实根因。
        if sp is not None and db.get_nested_transaction() is sp:
            try:
                sp.rollback()
            except Exception:
                # 回滚不掉 = 段内改动可能半留半撤，外层事务状态不可信，终止本段
                savepoint_broken = True
                logger.error(
                    "auto_confirm savepoint 回滚失败，外层事务状态不可信，终止本段",
                    exc_info=True,
                    extra={"entry_type": entry.get("type"), "error": str(e)},
                )
        info = _error_info(e)
        entry["action"] = "auto_confirm_failed"
        entry["error"] = info["message"]
        entry["code"] = info["code"]
        if "details" in info:
            entry["details"] = info["details"]
        if (
            savepoint_broken
            or isinstance(e, PendingRollbackError)
            or (isinstance(e, DBAPIError) and e.connection_invalidated)
            or _session_aborted(db)
        ):
            entry["code"] = "SESSION_ABORTED"
            return False
        return True
    entry["action"] = "auto_confirmed"
    entry["status"] = "success"
    return True


def auto_confirm_before_snapshot(
    db: Session,
    portfolio_code: str,
    target_date: date,
) -> List[Dict[str, Any]]:
    """
    快照生成前自动确认「到期」的 pending 申购/赎回（issue #495 配套机制）。

    背景：申赎创建闸门由「申请日晚于最新快照日」放宽为「确认日晚于最新快照日」后，
    允许在 D 日快照已生成后补录 apply_date == D 的申赎（confirm_date = D+1 = 生成
    target）。该笔在生成 D+1 快照时会被 `_check_pending_transactions` 按
    `confirm_date <= target` 阻断，而 `auto_confirm_after_snapshot` 只在快照落地后
    运行、按 apply_date 匹配，没有任何流程会先确认它 → 死锁。故在依赖校验前先
    确认本窗口内到期的 pending。

    确认窗口：`latest_snapshot_date < confirm_date <= target_date`，须已有快照基线
    （无基线组合不在此消化，维持「先手动确认首笔申购」的原语义，#179/#180 首窗
    判定路径不变）。新闸门下窗口内即「confirm_date == target」批次，其净值取自
    apply_date 已存在的快照（apply_date == latest），确认后正好落入快照增量
    窗口 [latest+1, target]，不漏记不重记。

    `confirm_date <= latest_snapshot_date` 的历史/异常 pending 不在窗口内，仍由
    `_check_pending_transactions` 阻断、须人工处理（防静默漏记，#180 家族）。

    按 apply_date 升序确认（对齐 `auto_confirm_after_snapshot`，保证 is_first 判定
    正确）；单笔 savepoint 隔离、失败记 auto_confirm_failed 后继续（#305 口径），
    未确认成功的仍 pending、照旧被 pending 校验阻断，不静默放行。

    skip_cash_check 对齐生成后 auto_confirm 口径：批量自动确认不做消费点校验，
    负现金仍由生成期 `NEGATIVE_CASH` 阻断（#203 两道防线不破）。

    重算路径（recalculate_snapshots）安全性：重算逐日重放时 `get_latest_snapshot_date`
    为区间最新日（>= target），窗口为空，本函数天然 no-op；级联回退单
    （apply_date == 当日、confirm_date = 次日） confirm_date > target 亦不在窗口，
    仍由生成后 auto_confirm 按序消化。

    可观测性取舍：结果仅落服务日志、不进生成响应（catch-up / generate-next / 调度
    均不新增字段），与 `auto_confirm_after_snapshot` 结果透传响应/任务日志的口径
    有意不同——本机制只服务依赖校验前置、消除死锁，其窗口在连续性约束下退化为
    「confirm_date == target」单批次，消费方价值低；透传需动响应契约
    （openapi / response_fields 连带），成本不匹配。若未来出现消费方，再按 after
    的口径补透传。

    Args:
        db: 数据库会话
        portfolio_code: 组合代码
        target_date: 目标快照日期

    Returns:
        确认结果列表（auto_confirmed / auto_confirm_failed 条目）
    """
    from app.services.subscription_service import confirm_single_subscription

    latest = get_latest_snapshot_date(db, portfolio_code)
    if latest is None:
        return []

    pending_subs = (
        db.query(Subscription)
        .filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.status == "pending",
            Subscription.confirm_date.isnot(None),
            Subscription.confirm_date > latest,
            Subscription.confirm_date <= target_date,
        )
        .order_by(Subscription.apply_date.asc())
        .all()
    )

    results = []
    for sub in pending_subs:
        sub_id = sub.id
        entry: Dict[str, Any] = {
            "id": sub_id,
            "sub_type": sub.sub_type,
            "apply_date": sub.apply_date.isoformat() if sub.apply_date else None,
        }
        if not _auto_confirm_guarded(
            db, entry, lambda s=sub: confirm_single_subscription(
                db, s, auto_flush=True, skip_cash_check=True
            )
        ):
            results.append(entry)
            logger.error(
                f"生成前自动确认段中断（session 失效）: portfolio={portfolio_code}, "
                f"subscription_id={sub_id}, error={entry.get('error')}"
            )
            return results
        results.append(entry)
        if entry["action"] == "auto_confirmed":
            logger.info(
                f"生成前自动确认: subscription_id={sub_id}, "
                f"apply_date={sub.apply_date}, confirm_date={sub.confirm_date}, "
                f"target={target_date}"
            )
        else:
            logger.warning(
                f"生成前自动确认失败: subscription_id={sub_id}, "
                f"code={entry.get('code')}, error={entry.get('error')}"
            )

    return results


def auto_confirm_after_snapshot(
    db: Session,
    portfolio_code: str,
    snapshot_date: date
) -> List[Dict[str, Any]]:
    """
    快照生成后自动确认 apply_date<=snapshot_date 的 pending 申购/赎回。

    包含 apply_date < snapshot_date 的记录（可能因级联回退而重新变为 pending）。
    按 apply_date 升序确认，确保 is_first 判断正确。
    此时 snapshot_date 的快照已存在，NAV 可获取。
    单笔失败不影响整批，失败记录到结果中。

    乱序补录的早期申购可能抛 CONFIRM_BEFORE_STARTED（issue #179 闸门），
    被捕获为 auto_confirm_failed、不阻断整批，需手动按序处理。

    #305：单条确认包 savepoint 隔离——DB 级失败（IntegrityError 等）不毒化
    session、循环继续；session 不可恢复（连接级失效、PendingRollbackError、
    savepoint 回滚自身失败）记一条根因（code=SESSION_ABORTED）后终止本段。
    savepoint 必须是 session 级的（`db.begin_nested()`），机制理由见
    `_auto_confirm_guarded` 与 #419。
    失败条目携带 code 与 details（BusinessError 透传）。

    #771：`div_cash` 显式非正的分红事件**不进入确认**，直接记一条
    `action=auto_confirm_skipped` 并带补录指引——这类行确认必被 #764 门禁拒绝，
    每次尝试只会刷 WARNING 且事件永久 pending（尝试频率见 `pending_events` 查询：
    非现金分红按 `share_effective_date` 精确匹配、现金分红按 #765 范围谓词，
    重算/追平每经过相应生效日窗口重试一次）；
    跳过不计入 auto_confirm_failed，由人工补录金额后再确认。

    #765：现金分红的判键由 `share_effective_date` 等值改为范围谓词（详见查询处
    注释）；基数快照缺失（HK 半开形态）同样走 `auto_confirm_skipped` 通道
    （code=MISSING_POSITION_SNAPSHOT），不计失败、经人工确认消化。

    #747 到期守卫：`next_confirm_date > business_today()` 时直接返回（申赎段已跑完）。
    周六提前生成周五快照时，下一交易日是周一而业务今天仍是周六——不挡住的话，
    周一才到期的事件/跨天转移会在周六被提前确认。跨天/事件两段同用一个判据；
    申赎段（`apply_date <= snapshot_date`）与执行时刻无关，不受守卫影响。
    周一 07:30 的快照任务（target 周日回退周五）此时判据放行，承担补确认窗口。

    Args:
        db: 数据库会话
        portfolio_code: 组合代码
        snapshot_date: 快照日期

    Returns:
        确认结果列表
    """
    from app.services.subscription_service import confirm_single_subscription

    pending_subs = (
        db.query(Subscription)
        .filter(
            Subscription.portfolio_code == portfolio_code,
            Subscription.apply_date <= snapshot_date,
            Subscription.status == "pending",
        )
        .order_by(Subscription.apply_date.asc())
        .all()
    )

    results = []
    for sub in pending_subs:
        sub_id = sub.id
        sub_type = sub.sub_type
        entry: Dict[str, Any] = {
            "id": sub_id,
            "sub_type": sub_type,
            "apply_date": snapshot_date.isoformat(),
        }
        # skip_cash_check：重算按日序重放，当日现金流入交易可能尚未重确认，
        # 赎回现金实时校验会误杀（对齐调仓 auto_confirm skip_available_check，#203）
        if not _auto_confirm_guarded(
            db, entry, lambda s=sub: confirm_single_subscription(
                db, s, auto_flush=True, skip_cash_check=True
            )
        ):
            results.append(entry)
            logger.error(
                f"自动确认段中断（session 失效）: portfolio={portfolio_code}, "
                f"subscription_id={sub_id}, error={entry.get('error')}"
            )
            return results
        results.append(entry)
        if entry["action"] == "auto_confirmed":
            logger.info(
                f"自动确认: subscription_id={sub_id}, "
                f"portfolio={portfolio_code}, apply_date={snapshot_date}"
            )
        else:
            logger.warning(
                f"自动确认失败: subscription_id={sub_id}, "
                f"code={entry.get('code')}, error={entry.get('error')}"
            )

    # #33: auto_confirm(D) 确认 confirm_date == next_trading_day(D) 的事件/跨天转移，
    # 配合逐日循环生成快照，使 confirm_date==C 的记录在快照 C 中体现。
    next_confirm_date = try_get_next_trading_day(db, snapshot_date, days=1)
    # 日历到头（D 之后无交易日）：跳过下面的跨天/事件两段。这是**演绎**不是降级——
    # Trade.confirm_date 与 ShareChangeEvent 日期创建期均被校验为日历交易日
    # （NON_TRADING_DAY / INVALID_EX_DATE，is_trading_day 对覆盖外日期返回 False）。
    # #784 后 HK_MUTUAL 事件按 HKEX 日历校验，其 share_effective_date 可能落在
    # SSE 日序列外：这类事件本就永不匹配下面的 SSE 精确匹配（匹配键是 SSE 下一
    # 交易日），由 pending 闸门（share_effective_date <= target_date）阻断快照
    # 生成、经人工确认消化——「跳过」与其行为一致，不构成静默丢失。#765 的现金
    # 分红范围谓词不依赖 SSE 等值匹配，但日历到头时同样无快照日可触发，跳过
    # 语义不变（半开形态的现金分红基数快照缺失时另有探针跳过，见下）。A 股口径的
    # 「D 之后无交易日 ⟹ 无记录等于该日」演绎照旧成立。
    # 旧回退把 next_confirm_date 设成 snapshot_date 本身，会造成**错日匹配**（不是 no-op）。
    # 残留风险（须记）：若日后日历行被删/is_open 被翻，曾经合法的 ex_date 会被静默跳过——
    # 仍比按伪造日期确认安全。申赎段（apply_date <= D）不依赖本值，照常执行。
    if next_confirm_date is None:
        return results
    # #747 到期守卫：下一交易日尚未到来时，事件/跨天转移不得提前确认（理由见 docstring）。
    today = business_today()
    if next_confirm_date > today:
        logger.info(
            f"下一确认日 {next_confirm_date} 晚于业务今天 {today}，"
            f"跳过跨天/事件自动确认: portfolio={portfolio_code}, snapshot={snapshot_date}"
        )
        return results

    # #493 决策 6（#471）：**调仓交易一律不参与 auto_confirm**——基金腿由用户手动
    # 确认（确认须取 T 日净值并录入卖出到账日），配对 CASH 腿随基金腿落定。
    # 原先的 pending_trades 分支只命中调仓基金腿，已整体删除：自动推进遇到到期
    # 未确认调仓由 `_check_pending_transactions` 阻断（预期代价，需人工确认后继续）。
    # 跨天转移 auto_confirm（两腿均 pending，需同时确认）
    # 仅当 confirm_date == next_trading_day(D)（与其它交易同一时序）时处理
    cross_day_pending = db.query(Trade).filter(
        Trade.portfolio_code == portfolio_code,
        Trade.status == "pending",
        Trade.product_code == "CASH",
        Trade.transfer_group.isnot(None),
        Trade.confirm_date == next_confirm_date,
        # #471 方案 A：排除调仓组（rebal_）——调仓 CASH 腿不再有 pending 态，
        # 但显式排除可防历史遗留的半确认组被该分支空确认（净值/份额双绕过）。
        # `_` 在 SQL LIKE 里是单字符通配（`rebalX…` 会被误排除），故显式转义、
        # 让判据精确等于 Python 侧的 `startswith("rebal_")`（SQLite/MySQL 同构，
        # escape 字符走绑定参数，不经方言字符串字面量解释）。
        ~Trade.transfer_group.like("rebal\\_%", escape="\\"),
    ).all()
    processed_groups = set()
    for trade in cross_day_pending:
        if trade.transfer_group in processed_groups:
            continue
        processed_groups.add(trade.transfer_group)
        group = trade.transfer_group
        # TRANSFER_NOT_READY 守卫：查询已限定 confirm_date == next_confirm_date，
        # #747 到期守卫又保证 next_confirm_date <= today，故当前恒假；保留作二次防线，
        # 防后续改动查询条件时漏掉到期判断。
        if trade.confirm_date and trade.confirm_date > today:
            logger.info(f"跨天转移 {group} 未到确认日，跳过")
            continue
        entry: Dict[str, Any] = {"transfer_group": group, "type": "cross_day_transfer"}

        def _confirm_pair(g=group):
            # 同时确认两腿。显式业务校验（#493）：本分支只服务跨平台现金转移，
            # 任何非 CASH 腿都不得经此路径被「空确认」（不取价、不建腿）；
            # 不用 assert——那会被 -O 关闭，等于静默放行。
            paired_trades = db.query(Trade).filter(
                Trade.transfer_group == g,
                Trade.status == "pending",
            ).all()
            for pt in paired_trades:
                if pt.product_code != "CASH":
                    raise BusinessError(
                        "CASH_TRANSFER_NON_CASH_LEG",
                        f"跨天转移分支拒绝确认非 CASH 腿（trade_id={pt.id}, "
                        f"product={pt.product_code}）：调仓腿须人工确认",
                        details={"trade_id": pt.id, "product_code": pt.product_code},
                    )
                pt.status = "confirmed"

        if not _auto_confirm_guarded(db, entry, _confirm_pair):
            results.append(entry)
            logger.error(
                f"自动确认段中断（session 失效）: portfolio={portfolio_code}, "
                f"transfer_group={group}, error={entry.get('error')}"
            )
            return results
        results.append(entry)
        if entry["action"] == "auto_confirmed":
            logger.info(f"自动确认跨天转移: transfer_group={group}")
        else:
            logger.warning(
                f"Cross-day transfer auto-confirm failed: {group}, "
                f"code={entry.get('code')}, error={entry.get('error')}"
            )

    # Event 自动确认
    # 只处理父/独立记录（跳过子记录，子记录由父记录确认时自动生成）
    # - 非现金分红：维持 #743 判键 `share_effective_date == next_trading_day(D)`
    #   精确匹配——同日登记/除息的再投资事件因此在 D（= ex_date）快照生成**之后**
    #   才被尝试确认，此时它的基数快照已存在（resolve_entitlement_shares 不再报
    #   MISSING_POSITION_SNAPSHOT），无需显式排除；`share_confirm_date` 为 NULL
    #   的存量事件判键回落 ex_date，行为不变。
    # - 现金分红（#765 统一谓词，范围匹配、节假日自动顺延、无「错过即永不重试」）：
    #     entitlement_date <= D 且（ex_date < D 或 cash_effective_date <= D+1）
    #   主句「ex_date < D」= 除息日快照生成后的下一次快照日确认——同日形态在 D+1
    #   触发（基数 snapshot(D) 已存在），带到账日的非同日形态同点位（较现状的
    #   ex_date-1 后移一个快照日，快照数值零差异：pending 期由派生在途补足）；
    #   兜底句「cash_effective_date <= D+1」保证现金生效日迫近时必须在闸门阻断前
    #   确认：不带到账日的存量主流形态（cash_effective 回落 ex_date）恰在
    #   recalculate(ex_date-1) 命中，触发点与现状等值判键**逐字一致**；到账日恰为
    #   D+1 的形态在 D 日命中，不会被 D+1 的闸门（cash_effective <= target）挡死。
    #   基数快照缺失的形态（HK 半开：登记日落 SSE 休市日）由循环内探针跳过。
    # id 定序（#782 评审）：批量加锁与单笔确认/PUT 或另一批量路径并发时，行锁获取序
    # 可预期，收窄死锁窗口；死锁重试覆盖面维持现状（仅 generate 端点）。
    is_cash_dividend = ShareChangeEvent.event_type == "cash_dividend"
    pending_events = db.query(ShareChangeEvent).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        ShareChangeEvent.status == "pending",
        or_(
            and_(
                ~is_cash_dividend,
                ShareChangeEvent.share_effective_date == next_confirm_date,
            ),
            and_(
                is_cash_dividend,
                ShareChangeEvent.entitlement_date <= snapshot_date,
                or_(
                    ShareChangeEvent.ex_date < snapshot_date,
                    ShareChangeEvent.cash_effective_date <= next_confirm_date,
                ),
            ),
        ),
        ShareChangeEvent.parent_event_id.is_(None),  # 只处理父/独立记录
    ).populate_existing().order_by(ShareChangeEvent.id).with_for_update().all()

    # 委托公共确认实现（基金级自动拆分 / 平台级回写 + #279 校验
    # + forced_adjustment 持仓精查），重算路径不得绕过校验
    from app.services.share_change_event_service import (
        MSG_DIV_CASH_BACKFILL_HINT,
        MSG_DIV_CASH_NOT_POSITIVE,
        MSG_DIVIDEND_METHOD_REQUIRED,
        MSG_POSITION_SNAPSHOT_MISSING,
        confirm_share_change_event,
        dividend_div_cash_invalid,
    )

    for event in pending_events:
        event_id = event.id
        entry: Dict[str, Any] = {"id": event_id, "type": "event"}
        if event.event_type == PENDING_DIVIDEND_TYPE:
            entry.update({
                "action": "auto_confirm_skipped",
                "code": "DIVIDEND_METHOD_REQUIRED",
                "error": MSG_DIVIDEND_METHOD_REQUIRED,
                "hint": "请在份额变动事件的确认弹窗选择分红方式并确认，再继续生成快照",
            })
            results.append(entry)
            logger.info(f"分红方式待选择: portfolio={portfolio_code}, event_id={event_id}")
            continue
        # #765：现金分红的范围谓词会命中「基数快照不存在」的形态（HK 半开：
        # 权益登记日落 SSE 休市日、无该日持仓快照）。照旧尝试只会撞
        # MISSING_POSITION_SNAPSHOT 计入 records_failed、且范围谓词下每次重算都
        # 重复刷；改为跳过并留痕，事件经人工确认消化（与 #784 半开形态处置一致）。
        # 探针与确认路径 _require_entitlement_snapshot 同口径（组合 + 登记日，
        # market 无关）；同日形态的基数即除息日当日快照，主句触发时（D+1）恒已生成。
        if event.event_type == "cash_dividend":
            base_exists = db.query(PortfolioPosition.id).filter(
                PortfolioPosition.portfolio_code == portfolio_code,
                PortfolioPosition.snapshot_date == event.entitlement_date,
            ).first()
            if not base_exists:
                entry.update({
                    "action": "auto_confirm_skipped",
                    "code": "MISSING_POSITION_SNAPSHOT",
                    "error": MSG_POSITION_SNAPSHOT_MISSING,
                    "hint": (
                        f"权益登记日 {event.entitlement_date} 无持仓快照"
                        "（如登记日落 SSE 休市日），请人工确认后继续"
                    ),
                })
                results.append(entry)
                logger.info(
                    f"Event auto-confirm skipped: event_id={event_id}, "
                    f"portfolio={portfolio_code}, 基数快照缺失（{event.entitlement_date}）"
                )
                continue
        # #771：显式非正 div_cash 的分红事件确认必被 #764 门禁拒绝（创建/更新已挡，
        # 走到这里的只有绕过服务层直造的存量行）。照旧尝试只会刷一条
        # auto_confirm_failed WARNING、事件永久 pending；改为跳过并给出补录指引。
        # 重试频率不是「逐日」：非现金分红按 share_effective_date == next_confirm_date
        # 精确匹配，脏行只在生成其生效日前一交易日的快照时被试一次；现金分红的
        # 范围谓词（#765）在生效日闸门放行区间内每经过一个快照日重试一次，
        # 反复刷告警发生在重算/追平每经过该窗口时（现场形态即来源于此）。
        # 缺失（NULL）不跳——它仍能确认成空事件，是 #764 刻意放行的既有口径。
        # action 用独立值：task_runner 按 action=="auto_confirm_failed" 计数归并，
        # 「等人工补录」不是失败，不得计入 records_failed；调度路径把它并进 warnings
        # 落任务终态（task_runner._generate_snapshots_for_date）。
        if dividend_div_cash_invalid(event.event_type, event.div_cash):
            entry.update({
                "action": "auto_confirm_skipped",
                "code": "INVALID_PARAM",
                "error": MSG_DIV_CASH_NOT_POSITIVE,
                "hint": MSG_DIV_CASH_BACKFILL_HINT,
            })
            results.append(entry)
            logger.info(
                f"Event auto-confirm skipped: event_id={event_id}, "
                f"portfolio={portfolio_code}, div_cash={event.div_cash}（须人工补录）"
            )
            continue
        if not _auto_confirm_guarded(
            db, entry, lambda ev=event: confirm_share_change_event(db, ev)
        ):
            results.append(entry)
            logger.error(
                f"自动确认段中断（session 失效）: portfolio={portfolio_code}, "
                f"event_id={event_id}, error={entry.get('error')}"
            )
            return results
        results.append(entry)
        if entry["action"] == "auto_confirmed":
            logger.info(f"自动确认 Event: event_id={event_id}, portfolio={portfolio_code}")
        else:
            logger.warning(
                f"Event auto-confirm failed: event_id={event_id}, "
                f"code={entry.get('code')}, error={entry.get('error')}"
            )

    return results


# ==================== 校验函数 ====================

def _check_trading_day(db: Session, target_date: date) -> Dict[str, Any]:
    """检查目标日期是否为交易日（快照日序列为 SSE 口径，#777 双日历后显式过滤）"""
    cal = db.query(TradingCalendar).filter(
        TradingCalendar.calendar_date == target_date,
        TradingCalendar.exchange == SSE_EXCHANGE,
    ).first()
    
    if not cal or not cal.is_open:
        return {
            "check_type": "trading_day",
            "status": "failed",
            "message": f"{target_date} 不是交易日，无法生成快照"
        }
    return {"check_type": "trading_day", "status": "passed", "message": "交易日校验通过"}


def _check_pending_transactions(
    db: Session,
    portfolio_code: str,
    target_date: date
) -> Dict[str, Any]:
    """检查是否存在pending交易

    confirm_date 为 NULL 时 SQL 比较恒不命中，故兜底按 trade_date/apply_date 判断，
    防止异常数据（如历史遗留的 NULL confirm_date）逃过校验静默生成脏快照。
    """
    pending_trades = db.query(Trade).filter(
        Trade.portfolio_code == portfolio_code,
        or_(
            Trade.confirm_date <= target_date,
            and_(Trade.confirm_date.is_(None), Trade.trade_date <= target_date),
        ),
        Trade.status == "pending"
    ).count()
    
    pending_subs = db.query(Subscription).filter(
        Subscription.portfolio_code == portfolio_code,
        or_(
            Subscription.confirm_date <= target_date,
            and_(Subscription.confirm_date.is_(None), Subscription.apply_date <= target_date),
        ),
        Subscription.status == "pending"
    ).count()
    
    if pending_trades > 0 or pending_subs > 0:
        details = []
        if pending_trades > 0:
            details.append(f"{pending_trades}笔confirm_date<={target_date}的待确认交易")
        if pending_subs > 0:
            details.append(f"{pending_subs}笔confirm_date<={target_date}的待确认申赎")
        return {
            "check_type": "pending_transactions",
            "status": "failed",
            "message": f"存在{', '.join(details)}，请先确认这些交易"
        }
    return {"check_type": "pending_transactions", "status": "passed", "message": "无待确认交易"}


def _check_price_data_completeness(
    db: Session,
    portfolio_code: str,
    target_date: date
) -> Dict[str, Any]:
    """检查净值数据完整性（严格匹配、禁止回退，issue #228 起由 nav_lag_days 驱动：
    nav_lag_days=0 检查 target_date 当日价；=N>0 检查前第 N 个交易日净值）"""
    # 获取该组合的最新持仓产品
    latest_position_date = db.query(func.max(PortfolioPosition.snapshot_date)).filter(
        PortfolioPosition.portfolio_code == portfolio_code
    ).scalar()
    
    if not latest_position_date:
        return {"check_type": "price_data", "status": "warning", "message": "无历史持仓数据"}
    
    products_to_check = db.query(
        PortfolioPosition.product_code,
        PortfolioPosition.market
    ).filter(
        PortfolioPosition.portfolio_code == portfolio_code,
        PortfolioPosition.snapshot_date == latest_position_date
    ).distinct().all()
    
    # 缺失项按取价规则分组（"T" / "T-1" / "T-N"…），保持 message 可读且规则可辨
    missing_by_rule: Dict[str, list] = {}
    # #906：悬空产品码（product 行缺失）单列收集，与缺价同报 price_data failed
    missing_products: list = []
    # #1198：例外已确认但沿用陈旧度超限的结构化明细，供 MISSING_NAV details 区分
    carry_forward_rejected: list = []
    # #1198 PR2：全量结构化缺价明细（待办可见与候选登记共用）
    missing_detail: list = []
    # 与生成侧同形的字符串列表，使两条 MISSING_NAV 抛出路径的 details 形状一致
    missing: list = []

    for product_code, market in products_to_check:
        # #93: CASH 和 IN_TRANSIT 虚拟产品均无净值，跳过价格完整性校验
        if product_code == "CASH" or product_code in IN_TRANSIT_PRODUCTS.values():
            continue

        product = db.query(Product).filter(
            Product.code == product_code,
            Product.market == market
        ).first()

        if not product:
            # #906：产品行缺失视同缺价（#701 同族），不再静默 continue。
            # 保持 check_type=price_data：纯净值/产品缺失在 generate_daily_snapshots
            # 的 all(check_type == "price_data") 分流下归 MISSING_NAV，混合失败仍
            # VALIDATION_FAILED，与现有缺价分流逐字同构。
            missing_products.append(f"{product_code}({market})")
            missing.append(f"{product_code}({market}) [产品行缺失]")
            missing_detail.append(
                _product_missing_detail(portfolio_code, target_date, product_code, market)
            )
            continue

        # issue #228：与生成侧同一实现（nav_lag_days 驱动），禁止向前回退；
        # #1198 起经统一解析层，例外命中与陈旧度超限都在这里一并判定
        resolution = _resolve_snapshot_nav_price(db, product, target_date)

        if resolution.failure is not None:
            label = (
                f"{product_code}({market}) "
                f"[{resolution.nav_rule}={resolution.nominal_date}]"
            )
            missing_by_rule.setdefault(resolution.nav_rule, []).append(label)
            missing.append(label)
            missing_detail.append(
                _build_missing_nav_detail(db, product, target_date, resolution, portfolio_code)
            )
            if resolution.failure.get("reason") == "stale":
                carry_forward_rejected.append(resolution.failure)

    all_missing = []
    if missing_products:
        all_missing.append(f"产品行缺失（视同缺价）: {', '.join(missing_products)}")
    for nav_rule, items in sorted(missing_by_rule.items()):
        label = "当日" if nav_rule == "T" else f"{nav_rule}日"
        all_missing.append(f"缺少{label}净值: {', '.join(items)}")

    if all_missing:
        result = {
            "check_type": "price_data",
            "status": "failed",
            "message": "; ".join(all_missing),
            "details": {"missing": missing, "missing_detail": missing_detail},
        }
        if carry_forward_rejected:
            result["details"]["carry_forward_rejected"] = carry_forward_rejected
        return result
    return {"check_type": "price_data", "status": "passed", "message": "净值数据完整"}


def _check_share_change_events(
    db: Session,
    portfolio_code: str,
    target_date: date
) -> Dict[str, Any]:
    """检查分红事件状态

    #743：判键由 `ex_date` 改为 `share_effective_date`（= `share_confirm_date or
    ex_date`）。同日登记/除息的再投资事件在除息日只产生派生应收、份额要到确认日
    才应用，故 `share_effective_date > target` 时放行——应收已由
    `_compute_in_transit_amounts` 计入本日快照；到确认日仍未确认则照旧阻断。
    `share_confirm_date` 为 NULL 的存量事件判键回落 `ex_date`，行为不变。

    #765：`cash_dividend` 的判键改为 `cash_effective_date`（= `cash_pay_date or
    ex_date`）——现金分红不动份额，现金按到账日生效；带到账日的事件在
    `ex_date <= D < cash_pay_date` 区间由派生在途计入快照（pending 与 confirmed
    同口径），pending 不再阻断该区间的快照生成，到到账日仍未确认才阻断。
    不带 `cash_pay_date` 的形态 `cash_effective_date` 回落 `ex_date`，阻断点与
    现状逐字一致。其余类型判键不变。

    #766：同日 `dividend_pending`（`entitlement_date == ex_date`）放行除息日
    快照——确认需以除息日持仓为基数，若在除息日阻断则死锁；除息日起由派生
    现金在途对冲净值缺口（见 reinvest_receivable），从 D+1 起仍未确认则阻断。
    """
    # id 定序（#782 复审）：超过 10 笔上限时「前 10」取最早登记者，重复运行提示子集可复现。
    is_cash_dividend = ShareChangeEvent.event_type == "cash_dividend"
    is_same_day_pending = and_(
        ShareChangeEvent.event_type == PENDING_DIVIDEND_TYPE,
        ShareChangeEvent.entitlement_date == ShareChangeEvent.ex_date,
    )
    pending_events = db.query(ShareChangeEvent.id, ShareChangeEvent.event_type).filter(
        ShareChangeEvent.portfolio_code == portfolio_code,
        or_(
            and_(
                is_cash_dividend,
                ShareChangeEvent.cash_effective_date <= target_date,
            ),
            and_(
                ~is_cash_dividend,
                ShareChangeEvent.share_effective_date <= target_date,
                # 同日 dividend_pending：share_effective_date == ex_date，放行除息日
                # （share_effective_date == target_date），从下一日起阻断
                ~and_(
                    is_same_day_pending,
                    ShareChangeEvent.share_effective_date == target_date,
                ),
            ),
        ),
        ShareChangeEvent.status == "pending"
    ).order_by(ShareChangeEvent.id).all()

    if pending_events:
        message = f"存在{len(pending_events)}笔未确认的份额变动事件（生效日 <= {target_date}），请先确认或取消后再生成快照"
        undecided = [str(event.id) for event in pending_events if event.event_type == PENDING_DIVIDEND_TYPE]
        if undecided:
            # error_message 有 1000 字符上限且本段位于聚合尾部（#782 评审）：
            # ID 只列前 10 笔，完整清单交给事件列表页筛选。
            shown = "、".join(f"#{event_id}" for event_id in undecided[:10])
            overflow = f"（共 {len(undecided)} 笔）" if len(undecided) > 10 else ""
            message += f"；分红方式待定事件 {shown}{overflow}，请先选择分红方式并确认"
        return {
            "check_type": "share_change_events",
            "status": "failed",
            "message": message,
        }
    return {"check_type": "share_change_events", "status": "passed", "message": "无未确认的份额变动事件"}


# ==================== 冻结字段计算函数 ====================

def _calculate_frozen_shares(
    db: Session,
    portfolio_code: str,
    product_code: str,
    market: Optional[str],
    target_date: date
) -> Decimal:
    """计算基金在指定日期的冻结份额（pending卖出）"""
    query = db.query(func.sum(Trade.shares)).filter(
        Trade.portfolio_code == portfolio_code,
        Trade.product_code == product_code,
        Trade.trade_type == "sell",
        Trade.status == "pending",
        Trade.trade_date <= target_date
    )
    
    if market:
        query = query.filter(Trade.market == market)
    
    result = query.scalar()
    return Decimal(str(result or 0))


def _calculate_portfolio_frozen_shares(
    db: Session,
    portfolio_code: str,
    target_date: date
) -> Decimal:
    """计算组合在指定日期的冻结份额（pending赎回总和）"""
    result = db.query(func.sum(Subscription.shares)).filter(
        Subscription.portfolio_code == portfolio_code,
        Subscription.sub_type == "redeem",
        Subscription.status == "pending",
        Subscription.apply_date <= target_date
    ).scalar()
    
    return Decimal(str(result or 0))


def _calculate_investor_frozen_shares(
    db: Session,
    portfolio_code: str,
    investor_code: str,
    target_date: date
) -> Decimal:
    """计算投资人在指定日期的冻结份额（pending赎回）"""
    result = db.query(func.sum(Subscription.shares)).filter(
        Subscription.portfolio_code == portfolio_code,
        Subscription.investor_code == investor_code,
        Subscription.sub_type == "redeem",
        Subscription.status == "pending",
        Subscription.apply_date <= target_date
    ).scalar()
    
    return Decimal(str(result or 0))


def _calculate_frozen_amount(
    db: Session,
    portfolio_code: str,
    platform_code: Optional[str],
    target_date: date
) -> Decimal:
    """计算 CASH 持仓在指定日期的冻结金额（pending CASH sells，#40 改进1）。

    pending CASH sell 表示已承诺待执行的现金支出，需在 frozen_amount 中预留。
    按平台维度过滤，与 portfolio_position 的 CASH 分平台存储一致。
    """
    query = db.query(func.sum(Trade.amount)).filter(
        Trade.portfolio_code == portfolio_code,
        Trade.product_code == "CASH",
        Trade.trade_type == "sell",
        Trade.status == "pending",
        Trade.trade_date <= target_date,
    )
    if platform_code:
        query = query.filter(Trade.platform_code == platform_code)
    result = query.scalar()
    return Decimal(str(result or 0))


# ==================== 工具函数 ====================

def _prev_trading_day(db: Session, target_date: date, offset: int = 1, exchange: str = SSE_EXCHANGE) -> date:
    """获取目标日期之前第 offset 个交易日（exchange 指定日历市场，#777）。

    日历覆盖不足（前序开市日少于 offset，即 target_date 贴近日历**起点**）时抛
    `CALENDAR_NOT_SYNCED`——**绝不回退为 `target_date - offset 自然日`**（#591）：
    那会把编造的取价日写进快照估值，且 `_snapshot_nav_date_and_rule` 的 docstring
    早已写明「禁止向前回退，取不到即由调用方报 MISSING_NAV」，本函数是让实现对齐该意图。
    offset<=0（T+0 产品）不经日历，直接返回 target_date。
    """
    if offset <= 0:
        return target_date
    trading_days = db.query(TradingCalendar.calendar_date).filter(
        TradingCalendar.calendar_date < target_date,
        TradingCalendar.is_open == True,
        TradingCalendar.exchange == exchange
    ).order_by(TradingCalendar.calendar_date.desc()).limit(offset).all()

    if len(trading_days) < offset:
        raise BusinessError(
            code="CALENDAR_NOT_SYNCED",
            message=(
                f"交易日历缺少 {target_date} 之前第 {offset} 个交易日"
                f"（仅 {len(trading_days)} 个），请先补全交易日历"
            ),
            details={
                "target_date": target_date.isoformat(),
                "requested_offset": offset,
                "resolved_offset": len(trading_days),
                "exchange": exchange,
            },
        )

    return trading_days[-1][0]


def _snapshot_nav_date_and_rule(db: Session, product, target_date: date) -> tuple:
    """快照估值取价日与规则标记（issue #228，生成与校验共用单一实现）：

    产品 `nav_lag_days`=0 → 取 target_date 当日（"T"）；=N>0 → 取前第 N 个
    交易日（"T-N"，如场外 QDII / 互认基金 N=1）。禁止向前回退，取不到即
    由调用方报 MISSING_NAV。is_qdii 不参与判断（已降级为纯展示标签）。

    取价日历按产品市场解析（#777）：港互认（HK_MUTUAL）在 HKEX 日历上取
    T-N——港股休市日自动落到最近一个港股交易日的已发布净值（休市日估值冻结）；
    其余市场仍在 SSE 日历上解析，行为不变。
    """
    lag = int(product.nav_lag_days or 0)
    if lag <= 0:
        return target_date, "T"
    exchange = exchange_for_market(product.market)
    return _prev_trading_day(db, target_date, lag, exchange=exchange), f"T-{lag}"


# 沿用陈旧度上限（#1198）：名义取价日与实际取价日之间最多隔几个交易日。
# 刻意不做配置项——运行期改它等于改估值语义，调参属代码审查面（与
# market_data_service.NAV_LOOKBACK_TRADING_DAYS 同源理由）。取值 3 覆盖已取证的
# 真实最坏形态（圣诞窗口 12-25/26/27 连续落在 SSE 交易日的年份）；4 及以上更可能是
# 同步故障或产品停更，应响亮失败而非继续沿用。
NAV_CARRY_FORWARD_MAX_TRADING_DAYS = 3


class _NavPriceResolution(NamedTuple):
    """快照取价解析结果（#1198）：名义取价日与实际取价日分离，沿用与否显式。

    `actual_price_date` **只在沿用时非 None**（= 被沿用日）；真实净值行留空，
    「非空即沿用」与 `carried_forward` 同义（#1198 SPEC 与模型/schema 注释口径）。

    `failure` 非 None 即取不到价，调用方按 MISSING_NAV 收口；`reason` 区分
    no_exception（未登记例外）/ no_prior_price（例外命中但之前无已入库净值）/
    stale（例外命中但陈旧度超限）。
    """

    nominal_date: date
    nav_rule: str
    unit_price: Optional[Decimal]
    actual_price_date: Optional[date]
    carried_forward: bool
    exception_id: Optional[int]
    staleness_trading_days: int
    failure: Optional[Dict[str, Any]]


def _count_trading_days_after(
    db: Session, start_exclusive: date, end_inclusive: date, exchange: str
) -> int:
    """(start_exclusive, end_inclusive] 区间内的开市日数；日历未覆盖该区间即抛错。

    计数决定陈旧价能否落库，所以只在日历覆盖区间时可信：区间内缺行会把陈旧度算小，
    「沿用有界」护栏随之静默失效（任意久远的 prior 都会被放行）。故先探测该 exchange
    日历的最早/最晚行，任一端未覆盖即抛 `CALENDAR_NOT_SYNCED`——与 `_prev_trading_day`
    的 #591 处置同族：宁可响亮失败，也不按无法度量的跨度写估值。

    两端覆盖**不等于**区间中段无缺口：日历按 (calendar_date, exchange) 逐日一行
    （`trading_calendar` 唯一键 + 种子/同步写入形态），两端在范围内时中段缺行属同步
    故障，规则正文已写明该残余限制。
    """
    earliest, latest = db.query(
        func.min(TradingCalendar.calendar_date),
        func.max(TradingCalendar.calendar_date),
    ).filter(TradingCalendar.exchange == exchange).one()
    if earliest is None or earliest > start_exclusive or latest < end_inclusive:
        raise BusinessError(
            code="CALENDAR_NOT_SYNCED",
            message=(
                f"交易日历未覆盖 {start_exclusive.isoformat()} 至 {end_inclusive.isoformat()}"
                f"（{exchange} 最早 {earliest.isoformat() if earliest else '无'}、"
                f"最晚 {latest.isoformat() if latest else '无'}），"
                f"无法度量沿用陈旧度，请先补全交易日历"
            ),
            details={
                "exchange": exchange,
                "start_exclusive": start_exclusive.isoformat(),
                "end_inclusive": end_inclusive.isoformat(),
                "calendar_earliest": earliest.isoformat() if earliest else None,
                "calendar_latest": latest.isoformat() if latest else None,
            },
        )
    return db.query(func.count(TradingCalendar.calendar_date)).filter(
        TradingCalendar.calendar_date > start_exclusive,
        TradingCalendar.calendar_date <= end_inclusive,
        TradingCalendar.is_open.is_(True),
        TradingCalendar.exchange == exchange,
    ).scalar() or 0


def _resolve_snapshot_nav_price(
    db: Session, product, target_date: date
) -> _NavPriceResolution:
    """统一取价解析（#1198）：校验与生成共用，例外命中不得在两处各判一次。

    判定顺序即护栏：名义日有合格净值就直接用，例外只在名义日无净值时生效（真实净值
    优先）；命中已确认例外才允许沿用名义日之前最近一个已入库净值，且受
    `NAV_CARRY_FORWARD_MAX_TRADING_DAYS` 约束。沿用值不写 `price_record`（#701）。

    名义日无净值时**先**取名义日之前最近一个已入库净值，无论有无例外：它既是沿用候选，
    也是失败明细里「最近可用净值日与值」的来源（#1198 PR2 待办可见）。判定顺序与结果
    不因此改变——多出的只是一次只读查询。
    """
    nominal_date, nav_rule = _snapshot_nav_date_and_rule(db, product, target_date)
    price = db.query(PriceRecord).filter(
        PriceRecord.product_code == product.code,
        PriceRecord.market == product.market,
        PriceRecord.price_date == nominal_date,
    ).first()
    if price is not None:
        return _NavPriceResolution(
            nominal_date=nominal_date,
            nav_rule=nav_rule,
            unit_price=Decimal(str(price.unit_price)),
            # 非沿用行留空：`actual_price_date` 只记被沿用日（SPEC 与模型/schema 注释），
            # 「非空即沿用」与 carried_forward 同义，读侧不得用非空判断取值日。
            actual_price_date=None,
            carried_forward=False,
            exception_id=None,
            staleness_trading_days=0,
            failure=None,
        )

    prior = db.query(PriceRecord).filter(
        PriceRecord.product_code == product.code,
        PriceRecord.market == product.market,
        PriceRecord.price_date < nominal_date,
    ).order_by(PriceRecord.price_date.desc()).first()

    base = {
        "nominal_date": nominal_date.isoformat(),
        "product_code": product.code,
        "market": product.market,
        "prior_price_date": prior.price_date.isoformat() if prior else None,
        # float 而非 str：`Numeric(10,4)` 在 SQLite 上回落成 Decimal('1.063')、在 MySQL 上是
        # Decimal('1.0630')，字符串形态随方言漂移；证据字段要跨方言稳定。
        "prior_unit_price": float(prior.unit_price) if prior else None,
    }
    exception = nav_price_exception_service.get_confirmed(
        db, product.code, product.market, nominal_date
    )
    if exception is None:
        return _NavPriceResolution(
            nominal_date=nominal_date,
            nav_rule=nav_rule,
            unit_price=None,
            actual_price_date=None,
            carried_forward=False,
            exception_id=None,
            staleness_trading_days=0,
            failure={**base, "reason": "no_exception"},
        )

    if prior is None:
        return _NavPriceResolution(
            nominal_date=nominal_date,
            nav_rule=nav_rule,
            unit_price=None,
            actual_price_date=None,
            carried_forward=False,
            exception_id=exception.id,
            staleness_trading_days=0,
            failure={**base, "reason": "no_prior_price", "exception_id": exception.id},
        )

    staleness = _count_trading_days_after(
        db, prior.price_date, nominal_date, exchange_for_market(product.market)
    )
    if staleness > NAV_CARRY_FORWARD_MAX_TRADING_DAYS:
        return _NavPriceResolution(
            nominal_date=nominal_date,
            nav_rule=nav_rule,
            unit_price=None,
            # 失败路径不落库，被沿用日只进 failure 明细，字段本身保持「仅沿用时非 None」
            actual_price_date=None,
            carried_forward=False,
            exception_id=exception.id,
            staleness_trading_days=staleness,
            failure={
                **base,
                "reason": "stale",
                "exception_id": exception.id,
                # PR1 已发布的超限明细键，保留原样；与 base 的 prior_price_date 同值
                "actual_price_date": prior.price_date.isoformat(),
                "staleness_trading_days": staleness,
                "limit": NAV_CARRY_FORWARD_MAX_TRADING_DAYS,
            },
        )

    return _NavPriceResolution(
        nominal_date=nominal_date,
        nav_rule=nav_rule,
        unit_price=Decimal(str(prior.unit_price)),
        actual_price_date=prior.price_date,
        carried_forward=True,
        exception_id=exception.id,
        staleness_trading_days=staleness,
        failure=None,
    )


def _missing_nav_evidence(db: Session, product, nominal_date: date) -> Dict[str, Any]:
    """候选证据的本地部分（只读，#1198 PR2）。

    - `has_later_nav`：名义日之后已有净值 → 排除清盘 / 停更（那类形态该产品不会再有净值）。
    - `sync_lookback_covered`：同步回看窗下界（`market_data_service.resolve_incremental_start_date`
      单点，#698）不晚于名义日 → 一次成功同步本该回捞到该日，仍无记录即上游本无该日净值；
      窗口未覆盖则「缺记录」不能作为「上游没有」的证据。窗口下界为 None = 该产品无任何已入库
      净值、同步不设下界（全量历史语义），按已覆盖计。
    - `upstream_recheck` 留空由显式 discover 填充：自动编排层不为每个缺价产品发外部请求。
    """
    from app.services.market_data_service import resolve_incremental_start_date

    later = db.query(PriceRecord).filter(
        PriceRecord.product_code == product.code,
        PriceRecord.market == product.market,
        PriceRecord.price_date > nominal_date,
    ).order_by(PriceRecord.price_date.asc()).first()
    window_start = resolve_incremental_start_date(db, product.code, product.market)
    return {
        "next_price_date": later.price_date.isoformat() if later else None,
        "next_unit_price": float(later.unit_price) if later else None,
        "has_later_nav": later is not None,
        "sync_window_start": window_start.isoformat() if window_start else None,
        "sync_lookback_covered": window_start is None or window_start <= nominal_date,
        "upstream_recheck": None,
    }


def _build_missing_nav_detail(
    db: Session,
    product,
    target_date: date,
    resolution: _NavPriceResolution,
    portfolio_code: str,
) -> Dict[str, Any]:
    """MISSING_NAV 结构化明细（#1198 PR2）：待办可见与候选登记共用同一形态。

    原 `missing` 字符串列表逐字保留，本明细是并行的结构化通道；`reason` 区分
    no_exception / no_prior_price / stale。
    """
    failure = resolution.failure or {}
    return {
        "portfolio_code": portfolio_code,
        "target_date": target_date.isoformat(),
        "product_code": product.code,
        "market": product.market,
        "nominal_date": resolution.nominal_date.isoformat(),
        "nav_rule": resolution.nav_rule,
        "reason": failure.get("reason"),
        "prior_price_date": failure.get("prior_price_date"),
        "prior_unit_price": failure.get("prior_unit_price"),
        "exception_id": failure.get("exception_id"),
        "staleness_trading_days": failure.get("staleness_trading_days"),
        "limit": failure.get("limit"),
        "evidence": _missing_nav_evidence(db, product, resolution.nominal_date),
    }


def _product_missing_detail(
    portfolio_code: str, target_date: date, product_code: str, market: str
) -> Dict[str, Any]:
    """悬空产品码（#906）的结构化明细：无名义取价日可解析，也不产出候选。"""
    return {
        "portfolio_code": portfolio_code,
        "target_date": target_date.isoformat(),
        "product_code": product_code,
        "market": market,
        "nominal_date": None,
        "nav_rule": None,
        "reason": "product_missing",
        "prior_price_date": None,
        "prior_unit_price": None,
        "exception_id": None,
        "staleness_trading_days": None,
        "limit": None,
        "evidence": None,
    }


def collect_missing_nav_details(
    db: Session, portfolio_code: str, target_date: date
) -> List[Dict[str, Any]]:
    """只读扫描该组合该日会阻断快照的缺价结构化明细（不写库、不发外部请求）。

    复用 `_check_price_data_completeness` 这一校验侧实现，不另立第三套产品集合口径。
    """
    result = _check_price_data_completeness(db, portfolio_code, target_date)
    return list((result.get("details") or {}).get("missing_detail") or [])
