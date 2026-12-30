"""
定时任务执行体

从 routers/tasks.py 提取的任务执行逻辑，供 CLI 和 router 共用。

事务边界说明（backend/AGENTS.md「分层目录与职责」节的编排层例外）：
本模块是长批处理任务的编排层，多日快照回补/逐产品远程同步需保留部分成功，
故保留有意的 checkpoint 提交（逐日/逐产品 commit）；单次性原子操作
（如 cleanup_old_logs）则不 commit，交调用方。

**任务执行记录的唯一编排点**（#406）：`run_task` 把「建 TaskExecutionLog →
跑任务 → 按结果落 status/duration/records/error」收敛为单一实现，手动触发
（routers/tasks.py）与调度触发（services/scheduler_service.py）共用，杜绝两条
路径漂移。它属上述同一豁免（任务日志生命周期本就多段 commit：running → 终态），
不新增分层例外类型。
"""
import logging
import traceback
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.scheduled_task import ScheduledTask
from app.models.task_execution_log import TaskExecutionLog
from app.models.nav_sync_detail import NavSyncDetail
from app.models.product import Product
from app.models.portfolio import Portfolio
from app.services.exceptions import NotFoundError
from app.services.dedupe_guard import (
    is_dedupe_unique_violation,
    share_event_dedupe_hash,
)
from app.utils.business_time import business_today, business_yesterday

logger = logging.getLogger(__name__)

# 执行来源（task_execution_log.trigger_type，列宽 String(20)）。
# 埋点处禁止写字面量：漏改一处会让前端「触发方式」列静默显示为空。
# retry / cascade（#715）：定时 nav_sync 非全量成功后的自动重试、重试全量成功后
# 对当日快照的联动补跑，与首跑 scheduled 在执行历史中可区分。
TRIGGER_MANUAL = "manual"
TRIGGER_SCHEDULED = "scheduled"
TRIGGER_RETRY = "retry"
TRIGGER_CASCADE = "cascade"

# error_message 落库上限（Text 列本身无界，此处按 #305 既有口径截断）
ERROR_MESSAGE_MAX = 1000

# 失效认证凭证（auth_session / api_key）保留期（#802）。须显著长于
# token_expire_days（默认 7 天），且与审计日志 90 天对齐，避免
# audit_log.credential_id 指向已删除的凭证。
CREDENTIAL_RETENTION_DAYS = 90


def cleanup_old_logs(db: Session) -> dict:
    """
    清理过期日志与失效认证凭证

    清理策略：
    - 登录日志：保留 30 天
    - 审计日志：保留 90 天
    - 失效认证会话：失效后保留 90 天
    - 已撤销/已过期的代理凭证：失效后保留 90 天（永久且未撤销的 Key 永不清理）
    - 净值同步明细：保留 90 天
    - 任务执行日志：保留 90 天
    - 系统错误日志：保留 30 天

    nav_sync_detail 必须先于 task_execution_log 删除（#426）：其 task_log_id
    外键无 ondelete，先删父行会撞约束抛 IntegrityError、中断整个清理
    （system_error_log 排在其后即永远执行不到）。

    不 commit（backend/AGENTS.md「分层目录与职责」节），事务边界交调用方（router tasks）。
    """
    from app.models.login_log import LoginLog
    from app.models.audit_log import AuditLog
    from app.models.system_error_log import SystemErrorLog
    from app.models.auth import AuthSession, ApiKey
    from app.services.auth_service import utcnow

    cutoff_login = datetime.now() - timedelta(days=30)
    cutoff_audit = datetime.now() - timedelta(days=90)
    cutoff_task = datetime.now() - timedelta(days=90)
    cutoff_error = datetime.now() - timedelta(days=30)
    # 凭证 expires_at / revoked_at 由 auth_service.utcnow() 写为 naive UTC；
    # cutoff 必须同源，不能复用上面的本地时间 datetime.now()（本地开发会偏移时区）。
    cutoff_credential = utcnow() - timedelta(days=CREDENTIAL_RETENTION_DAYS)

    deleted = {
        "login_logs": 0,
        "audit_logs": 0,
        "auth_sessions": 0,
        "api_keys": 0,
        "nav_sync_details": 0,
        "task_logs": 0,
        "error_logs": 0,
    }

    deleted["login_logs"] = db.query(LoginLog).filter(
        LoginLog.created_at < cutoff_login
    ).delete()

    deleted["audit_logs"] = db.query(AuditLog).filter(
        AuditLog.created_at < cutoff_audit
    ).delete()

    # 仅删除已失效且超过保留期的凭证：两分支都要求对应失效锚点已老化，
    # 「未撤销且未过期」的有效行两分支均不命中（NULL 比较不成立）。
    # api_key 的 expires_at / revoked_at 均为 NULL（永久且未撤销）时永不删除。
    deleted["auth_sessions"] = db.query(AuthSession).filter(
        or_(
            AuthSession.revoked_at < cutoff_credential,
            AuthSession.expires_at < cutoff_credential,
        )
    ).delete(synchronize_session=False)
    deleted["api_keys"] = db.query(ApiKey).filter(
        or_(
            ApiKey.revoked_at < cutoff_credential,
            ApiKey.expires_at < cutoff_credential,
        )
    ).delete(synchronize_session=False)

    # #426：子行除按自身 created_at 老化外，还要兜住「子行比父行新几秒、
    # 自身未老化但仍引用老化父行」的边界行（两者在同一次任务运行中先后创建）
    aged_task_log_ids = select(TaskExecutionLog.id).where(
        TaskExecutionLog.created_at < cutoff_task
    )
    deleted["nav_sync_details"] = db.query(NavSyncDetail).filter(
        or_(
            NavSyncDetail.created_at < cutoff_task,
            NavSyncDetail.task_log_id.in_(aged_task_log_ids),
        )
    ).delete(synchronize_session=False)

    deleted["task_logs"] = db.query(TaskExecutionLog).filter(
        TaskExecutionLog.created_at < cutoff_task
    ).delete()

    deleted["error_logs"] = db.query(SystemErrorLog).filter(
        SystemErrorLog.created_at < cutoff_error
    ).delete()

    return deleted


def run_nav_sync(db: Session, log_id: int) -> dict:
    """执行净值同步任务：基金列表→逐只净值→分红检测（#156 起不再串联快照生成，
    快照由独立任务 run_snapshot_generate 负责）。

    `log_id` 必填（#406 起）：每条 NavSyncDetail 都要挂到当次 TaskExecutionLog 上，
    否则逐产品明细无父记录、答不出「这条明细属于哪次运行」。调用方一律经
    `run_task` 编排（它先建 log 再派发），故不再接受 None。

    返回的 `degraded_products`（#704）是「同步成功但累计净值整段降级」的产品：单位净值
    已落库、既有 accumulated_nav 已保留，不计入 `failed_products`，但经
    `_derive_log_fields` 落到任务终态的 error_message 上，避免与完全正常的成功同形。

    返回的 `dividends_skipped`（#771）同手法：分红公告有效、但 `div_cash` 缺失或非正
    （含 akshare 无效行经取数层归一为 None，#881），检测器**刻意不建事件**（建了只会
    永久 pending），只在终态 error_message 留痕，不计入 `failed_products`、不改 status。
    口径取舍见 `_detect_dividends`。

    `dividends_degraded`（#887 PR2 / #1066）是「建了 pending 但未按 explicit 配置或场内
    强制现金落地」；`dividends_fetch_failed`（#1066）是分红取数异常（源级错误）的产品级
    留痕；两者同样只在终态 error_message 留痕、不计入 `failed_products`、不改 status。

    `new_nav_count`（#747）是本次运行**新增的价格日**总数（增量窗重放回看段不计）：
    调度侧据此判断「是否有新净值值得联动快照」，与 `synced_count`（含幂等重写）分工。
    """
    from app.services.market_data_service import (
        sync_product_prices, resolve_incremental_start_date, ACCUM_DEGRADED_NOTE,
    )

    target_date = business_yesterday()

    products = db.query(Product).filter(
        Product.market.in_(["CN_EXCHANGE", "CN_OTC", "HK_MUTUAL"]),
        Product.data_source.in_(["tushare", "akshare"]),
    ).all()

    if not products:
        return {
            "synced_count": 0,
            "new_nav_count": 0,
            "products_count": 0,
            "failed_products": [],
            "degraded_products": [],
            "target_date": target_date.isoformat(),
        }

    total_synced = 0
    total_new = 0
    failed_products = []
    degraded_products = []

    for product in products:
        try:
            # 下界含回看段，使上游迟披露的中间空洞在下一次运行自动回补（#698）；
            # 单点实现见 resolve_incremental_start_date，与 _run_price_sync_job_impl 共用
            start_date = resolve_incremental_start_date(db, product.code, product.market)

            result = sync_product_prices(
                db=db,
                product_code=product.code,
                market=product.market,
                start_date=start_date,
                end_date=target_date,
            )

            if result["success"]:
                total_synced += result.get("synced_count", 0)
                total_new += result.get("new_count", 0)
                # 累计净值整段降级（#704）：单位净值已落库、冲突行的既有累计净值已保留，
                # 故仍算 success，但要在任务终态里显式可见——否则与「全部取到」的成功批次
                # 同形，运维无从得知哪些产品待补。
                degraded = bool(result.get("accum_degraded"))
                if degraded:
                    degraded_products.append(product.code)
                db.add(NavSyncDetail(
                    task_log_id=log_id,
                    product_code=product.code,
                    market=product.market,
                    nav_date=target_date.strftime("%Y-%m-%d"),
                    status="success",
                    synced_count=result.get("synced_count", 0),
                    source=result.get("source"),
                    error_message=ACCUM_DEGRADED_NOTE if degraded else None,
                ))
            else:
                failed_products.append(product.code)
                db.add(NavSyncDetail(
                    task_log_id=log_id,
                    product_code=product.code,
                    market=product.market,
                    nav_date=target_date.strftime("%Y-%m-%d"),
                    status="failed",
                    error_message=result.get("message", "未知错误"),
                ))
        except Exception as e:
            failed_products.append(product.code)
            db.add(NavSyncDetail(
                task_log_id=log_id,
                product_code=product.code,
                market=product.market,
                nav_date=target_date.strftime("%Y-%m-%d"),
                status="failed",
                error_message=str(e)[:500],
            ))
        # 逐产品 checkpoint commit（编排层语义）：sync_product_prices 已不自行 commit，
        # 此处保留增量持久化：中途崩溃不丢已同步产品的价格与同步明细
        db.commit()

    dividends_detected, dividends_skipped, dividends_degraded, dividends_fetch_failed = (
        _detect_dividends(db, products)
    )

    return {
        "synced_count": total_synced,
        "new_nav_count": total_new,
        "products_count": len(products),
        "failed_products": failed_products,
        "degraded_products": degraded_products,
        "dividends_detected": dividends_detected,
        # #771：因 div_cash 缺失/非正而未建事件的公告，供 _derive_log_fields 落终态留痕
        "dividends_skipped": dividends_skipped,
        # #887 PR2 / #1066：explicit 配置或场内强制现金回退待定（建了 pending 但未落地）
        "dividends_degraded": dividends_degraded,
        # #1066：分红取数异常（源级错误）的产品级留痕，不建事件
        "dividends_fetch_failed": dividends_fetch_failed,
        "target_date": target_date.isoformat(),
    }


def run_snapshot_generate(db: Session) -> dict:
    """执行组合快照生成任务（issue #156，自 run_nav_sync 剥离）。

    仅处理 active 且开启自动快照（auto_snapshot_enabled）的组合；依赖当日净值
    同步先成功，缺净值将由快照校验 fail-fast 并记入日志，回补后次日重试自然带出
    （迟披露缺口的回补主体是 nav_sync 的回看窗，#698，不是本任务）。

    #305：返回值含逐日告警与自动确认失败条目，供手动触发响应与任务日志可见。
    #406：`portfolios_processed` 供任务执行记录归一为 records_total——快照链路
    没有 NavSyncDetail 那样的逐日明细表，故此处不带 log_id 入参（曾有过的
    `log_id` 参数自始至终是死参数，已移除）。
    #715：`failed_portfolios` 让 fail-fast（如缺净值 MISSING_NAV）在任务终态可见
    （此前只落运行日志、终态仍 success），调度侧的快照联动补跑据此判断
    「当日快照未成功」。
    """
    target_date = business_yesterday()
    gen = _generate_snapshots_for_date(db, target_date)
    return {
        "snapshots_generated": gen["generated"],
        "portfolios_processed": gen["portfolios_processed"],
        "warnings": gen["warnings"],
        "auto_confirm_failed": gen["auto_confirm_failed"],
        "failed_portfolios": gen.get("failed_portfolios") or [],
        "target_date": target_date.isoformat(),
    }


def _route_auto_confirm_results(
    outcome: dict, portfolio_code: str, date_iso: str, auto_results: list
) -> None:
    """把 auto_confirm 结果并入既有终态通道（逐日回补与到期补确认共用，#747）。

    - `auto_confirm_failed` → `auto_confirm_failed`，附组合身份供 records_failed
      按唯一组合去重（条目本身只带订阅/事件粒度字段）；
    - `auto_confirm_skipped` → `warnings`（type/date/组合/事件 id/补录指引），
      「等人工补录」不是失败，不进 records_failed；
    - `auto_confirmed` 只在服务层记 INFO，与逐日路径口径一致。

    回补路径此前内联了这段分类；#747 的补确认若不共用，新增 action 或改字段时
    会只改到其中一条路径。
    """
    outcome["auto_confirm_failed"].extend(
        {**r, "portfolio_code": portfolio_code}
        for r in auto_results if r.get("action") == "auto_confirm_failed"
    )
    outcome["warnings"].extend(
        {
            "type": "auto_confirm_skipped",
            "date": date_iso,
            "portfolio_code": portfolio_code,
            "event_id": r.get("id"),
            "message": r.get("hint") or r.get("error"),
        }
        for r in auto_results if r.get("action") == "auto_confirm_skipped"
    )


def _register_nav_exception_candidates(db: Session, missing_detail: list) -> None:
    """快照任务编排层登记候选（#1198 PR2）：结构化缺价明细 → 幂等写 `candidate` 行。

    登记失败只记 WARNING、不外抛：快照本身已响亮失败，候选登记是「下次有人能看见并处置」
    的便利，不该把任务终态从 partial_success 变成 failed。
    """
    from app.services import nav_price_exception_service

    try:
        created, skipped = nav_price_exception_service.register_candidates(db, missing_detail)
        db.commit()
        logger.info(
            "取价例外候选登记: 新增 %d 条、幂等跳过 %d 条", len(created), len(skipped)
        )
    except Exception as e:  # noqa: BLE001 —— 见 docstring
        db.rollback()
        logger.warning("取价例外候选登记失败（不影响快照任务终态）: %s", e)


def _generate_snapshots_for_date(db: Session, target_date) -> dict:
    """为开启自动快照的活跃组合逐日补齐快照：从每组合最新快照日之后首个交易日起，
    逐交易日 generate + auto_confirm，直到 target_date（含）。
    单组合单日失败即停止该组合回补（#35 fail-fast）。

    仅自动任务走本函数并受 portfolio.auto_snapshot_enabled 开关过滤（#156）；
    手动生成/重算端点不经此过滤。

    逐日 commit/rollback 是编排层有意的 checkpoint 语义（与 recalculate 的
    整体原子语义相反）：多日回补中已完成的日子须保留，失败日仅回滚当日。

    #305 返回结构：{"generated": int, "warnings": [...], "auto_confirm_failed": [...]}
    ——告警逐条补 date 键；自动确认失败条目透传（含 code）。
    #406 增 `portfolios_processed`：进入逐日回补循环的组合数；#747 起补确认产生
    任一结果的组合也计入——它是 records_total 的单位，否则补确认失败会因 total=0
    被 `_derive_log_fields` 的 min() 折成 records_failed=0（与 `generated` 不同：
    后者是「组合×日」的成功快照数）。
    #715 增 `failed_portfolios`：fail-fast 中断回补的组合条目（portfolio_code/date/
    code/error），经 _derive_log_fields 落终态 partial_success——此前只 logger.error，
    终态仍 success，调度侧无从判断「当日快照未成功」。
    #771 评审：`warnings` 另承载 auto_confirm 的 `auto_confirm_skipped` 条目
    （type="auto_confirm_skipped"，带 portfolio_code/date/event_id 与补录指引），
    使「有事件等人工补录」在任务终态可见（此前只落产生端一条 INFO）；按 warnings
    既有语义不改 status、不进 records_failed。

    #747 补确认：组合的最新快照已追平 end_date（无日可补）时，仍对**最新快照日**
    补一次 auto_confirm_after_snapshot——周六提前生成周五快照会撞上「下一交易日 >
    业务今天」的到期守卫，周一 07:30 的快照任务因此成为到期事项的补确认窗口。
    结果经 `_route_auto_confirm_results` 并入既有 `auto_confirm_failed` / `warnings`
    通道（不新增结果键），失败仍按单组合 fail-fast 记 `failed_portfolios`；
    补确认不计 `generated`。
    """
    from app.services.snapshot_service import generate_daily_snapshots, auto_confirm_after_snapshot
    from app.services.exceptions import BusinessError
    from app.services.trading_utils import (
        is_trading_day, try_get_next_trading_day, try_get_prev_trading_day,
    )
    from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
    from sqlalchemy import func

    outcome = {
        "generated": 0,
        "portfolios_processed": 0,
        "warnings": [],
        "auto_confirm_failed": [],
        "failed_portfolios": [],
    }

    # 调度回补把「日历到头」当合法控制流（#591）：用 try_* 显式探测，None 即无日可补。
    # 抛错版会经 run_task 外抛把整个任务判 failed、跳过其余组合——逐日 checkpoint
    # 退化成全有全无，正是本处要保住的东西。
    end_date = target_date if is_trading_day(db, target_date) else try_get_prev_trading_day(db, target_date, days=1)
    if end_date is None:
        outcome["warnings"].append({
            "type": "calendar_exhausted",
            "date": target_date.isoformat(),
            "message": f"交易日历缺少 {target_date} 之前的交易日，本轮快照回补跳过",
        })
        return outcome

    active_portfolios = db.query(Portfolio).filter(
        Portfolio.status == "active",
        Portfolio.auto_snapshot_enabled.is_(True),
        Portfolio.kind == "nav",  # issue #905：台账型不进自动快照轮
    ).all()
    for portfolio in active_portfolios:
        latest_snapshot = db.query(func.max(PortfolioValueSnapshot.snapshot_date)).filter(
            PortfolioValueSnapshot.portfolio_code == portfolio.code
        ).scalar()
        current = (
            try_get_next_trading_day(db, latest_snapshot, days=1)
            if latest_snapshot else end_date
        )
        if current is None:
            # 该组合的最新快照日已贴着日历末尾：跳过本组合（保住其余组合），记告警。
            outcome["warnings"].append({
                "type": "calendar_exhausted",
                "date": target_date.isoformat(),
                "portfolio_code": portfolio.code,
                "message": (
                    f"组合 {portfolio.code} 最新快照日 {latest_snapshot} 之后无交易日，已跳过"
                ),
            })
            continue
        if current > end_date:
            # 无日可补（最新快照已追平 end_date）：仍对最新快照日补一次到期确认。
            # 典型形态：周六 nav 联动提前生成周五快照（到期守卫挡下周一到期项），
            # 周一 07:30 的快照任务经此路径补确认。latest_snapshot 必非空——为 None 时
            # current 就是 end_date，不会走到这里。
            try:
                auto_results = auto_confirm_after_snapshot(
                    db=db, portfolio_code=portfolio.code, snapshot_date=latest_snapshot
                )
                if auto_results:
                    # 有结果才计入 records_total：补确认失败的 records_failed 需要
                    # 同一单位的分母，否则会被 _derive_log_fields 的 min() 折成 0。
                    outcome["portfolios_processed"] += 1
                    _route_auto_confirm_results(
                        outcome,
                        portfolio.code,
                        latest_snapshot.isoformat(),
                        auto_results,
                    )
                    db.commit()
            except Exception as e:
                db.rollback()
                code = e.code if isinstance(e, BusinessError) else type(e).__name__
                logger.error(
                    f"组合 {portfolio.code} 于 {latest_snapshot} 到期补确认失败: "
                    f"code={code}, error={str(e)}"
                )
                outcome["portfolios_processed"] += 1
                outcome["failed_portfolios"].append({
                    "portfolio_code": portfolio.code,
                    "date": latest_snapshot.isoformat(),
                    "code": code,
                    "error": str(e),
                })
            continue
        outcome["portfolios_processed"] += 1
        while current and current <= end_date:
            try:
                gen_result = generate_daily_snapshots(db=db, portfolio_code=portfolio.code, target_date=current)
                for w in gen_result.get("warnings") or []:
                    outcome["warnings"].append({**w, "date": current.isoformat()})
                auto_results = auto_confirm_after_snapshot(db=db, portfolio_code=portfolio.code, snapshot_date=current)
                _route_auto_confirm_results(
                    outcome, portfolio.code, current.isoformat(), auto_results
                )
                db.commit()
                outcome["generated"] += 1
            except Exception as e:
                db.rollback()
                code = e.code if isinstance(e, BusinessError) else type(e).__name__
                logger.error(
                    f"组合 {portfolio.code} 于 {current} 快照生成失败: code={code}, error={str(e)}"
                )
                # #715：fail-fast 中断的组合落终态可见条目（此前只有上面这行运行日志，
                # 任务终态仍 success，快照联动补跑无从判断当日快照是否真的成功）
                outcome["failed_portfolios"].append({
                    "portfolio_code": portfolio.code,
                    "date": current.isoformat(),
                    "code": code,
                    "error": str(e),
                })
                # #1198 PR2：缺净值的结构化明细登记为候选例外（幂等、不确认、不生效），
                # 供待办可见与一键处置；自动路径不发上游复查请求。
                if code == "MISSING_NAV":
                    missing_detail = (getattr(e, "details", None) or {}).get("missing_detail")
                    if missing_detail:
                        _register_nav_exception_candidates(db, missing_detail)
                break
            nxt = try_get_next_trading_day(db, current, days=1)
            if nxt is None:
                break
            current = nxt
    return outcome


def _detect_dividends(
    db: Session, products: list
) -> Tuple[int, List[dict], List[dict], List[dict]]:
    """分红检测（CN_OTC + CN_EXCHANGE，#881/#1066）：按市场与 data_source 路由取数器。

    - CN_OTC：无 explicit 配置（含仅 default）时创建 pending dividend_pending（方式待定）
      事件（A3）；有 explicit 配置时按配置建带类型事件（#887 PR2，A5/A5b 判据见下）。
      tushare → fund_div（ts_code 剥后缀后补 `.OF`）；akshare → 东财「分红送配详情」
      （get_fund_div_otc）。
    - CN_EXCHANGE（#1066）：仅 tushare 覆盖，直接使用机器码 product.code（自带 `.SH`/`.SZ`，
      #705）作为 ts_code 调 fund_div；不读 dividend-config（写侧恒 CN_OTC），不产生
      reinvest_dividend（REINVEST_ALLOWED_MARKETS 不含 CN_EXCHANGE）：pay_date 可用且过
      A5/R8 日期规则即固定建 cash_dividend（cash_pay_date=pay_date）；pay_date 缺失/非法/
      不满足日期规则 → 回退 dividend_pending + dividends_degraded 留痕。HK_MUTUAL 不参与
      检测；CN_EXCHANGE 的 akshare 数据源无场内分红接口、缺 `.SH`/`.SZ` 后缀的脏码均按
      产品级 skipped 留痕跳过（不静默）。

    两源归一化形态对齐（ex_date/record_date/div_cash/pay_date），共享核心完全复用既有事件
    创建/去重/持仓过滤/div_cash 判据（#771/#766）；pay_date 自 #887 PR2 起由检测器消费
    （explicit 配置命中时作适用日期，A5/A5b；两源各取本值不跨源修正 C1）。akshare 无
    div_proc 列——该接口只列已实施分红（预案防线见 get_fund_div_otc），div_proc 过滤对
    akshare 行天然放行；无效行（缺发放日/金额解析失败/非现金形态）由取数层归一
    div_cash=None，走既有 dividends_skipped 留痕（缺发放日与金额缺失/非正原因文案分立，S3）；
    缺权益登记日的行由日期门静默跳过、无留痕。explicit 配置命中但 pay_date/市场/滞后守卫
    不满足，或场内强制现金的 pay_date 不可用 → 回退 pending + dividends_degraded 留痕
    （与 skipped「不建事件」语义分立）。

    逐产品 commit/rollback 是编排层有意的 checkpoint 语义：逐只远程 API 调用，
    部分成功须保留，单产品失败仅回滚该产品。

    返回 `(detected, skipped, degraded, fetch_failed)`：`skipped` 是「公告有效但因 `div_cash`
    缺失/非正（含 akshare 缺发放日取数层归一 None）而**刻意不建事件**」或「产品级不可检测
    （akshare 场内源未覆盖 / 场内代码缺 .SH/.SZ 后缀）」的留痕（公告级按 `(产品, 市场, 除息日)`
    去重，跳过/回退条目均带 `market`，同 code 双市场互不覆盖）；`degraded` 是「explicit 配置
    命中但判据不满足，或场内强制现金缺可用 pay_date，**建了 pending 但未锁定类型/日期**」
    的留痕（按 `(产品, 市场, 除息日, 组合, 平台)` 去重）；`fetch_failed` 是取数异常
    （源级错误，`product_code/market/reason`）的产品级留痕。三者均供任务日志可见。

    **为什么是「不建事件」而不是「建一条待补录的事件」**（#771）：
    - 建事件需要新状态（或复用 pending + 一个标记列），而 pending 正是病灶本身——
      快照闸门放行 pending、auto_confirm 每经过其生效日窗口就重试一次，
      `div_cash <= 0` 的行每次撞 `_validate_dividend_div_cash` 失败，永久停在
      pending 并在重算/追平反复刷告警；
    - `div_cash` 缺失/为 0 时确认会折出「0 份额 / 0 现金」的空事件（列表、统计与
      摊薄成本都被污染），补录金额又受 `SNAPSHOT_DEPENDENCY` 冻结（应收一旦进快照
      即不可改），用户能做的只有取消，等于把垃圾行推给用户清理；
    - 新状态/标记列会波及快照闸门、事件列表、响应契约与 CLI，超出本缺陷的范围
      （AGENTS.md 铁律 3：最小必要变更）。
    代价是这类公告不再出现在事件列表里，故必须留痕：跳过项写进 nav_sync 结果的
    `dividends_skipped`，由 `_derive_log_fields` 落任务日志的 error_message（与 #704
    累计净值降级同一手法——不改 status、不改 records，只让终态可见）。红利本身仍
    可由用户按公告手工录入（走服务层校验，正数即通过）。

    幂等性不变：`div_cash` 修复后重跑检测，同 `(组合, 产品, 市场, 除息日, 平台)` 仍由
    `existing` 判据去重（#461：事件以 `event.market` 为边界，一码双市场各建各的，不互相
    覆盖），不重复建；跳过留痕同样按 `(产品, 市场, 除息日)` 去重。

    **同日公告（#766）**：`ex_date == record_date` 是场外分红最常见形态，检测器
    放行并建 `dividend_pending`。死锁（闸门阻断除息日快照 ↔ 确认需除息日基数
    快照）由 snapshot_service 闸门特判放行除息日、reinvest_receivable 临时派生
    现金在途共同化解；逆序（`ex_date < record_date`）仍属脏数据跳过。场内同日
    现金分红沿用 A5/R8：`cash_pay_date` 必须严格晚于除息日，否则回退待定。
    """
    from app.services.tushare_client import get_fund_div, TushareNotConfiguredError, TushareAPIError
    from app.services.akshare_client import get_fund_div_otc, AkshareAPIError
    from app.services.share_change_event_service import dividend_div_cash_invalid, REINVEST_ALLOWED_MARKETS
    from app.services.dividend_config_service import resolve_dividend_method
    from app.services.trading_utils import exchange_for_market, try_get_next_trading_day, is_trading_day
    from app.constants.share_change_events import PENDING_DIVIDEND_TYPE
    from app.models.share_change_event import ShareChangeEvent
    from app.models.portfolio_position import PortfolioPosition
    from sqlalchemy import func as sa_func, and_

    detected = 0
    skipped: List[dict] = []
    skipped_keys = set()
    # #887 PR2：degraded = 建了 pending 但未按 explicit 配置落地（与 skipped「不建事件」分立）；
    # #1066：场内强制现金缺可用 pay_date 回退 pending 也走此通道
    degraded: List[dict] = []
    degraded_keys = set()
    # #1066：源级取数异常（产品级），不建事件，供任务终态留痕
    fetch_failed: List[dict] = []
    # #1066：检测范围 CN_OTC + CN_EXCHANGE；HK_MUTUAL 不参与（无对应分红取数接口）
    detectable_products = [p for p in products if p.market in ("CN_OTC", "CN_EXCHANGE")]

    for product in detectable_products:
        source = product.data_source or "tushare"
        if product.market == "CN_EXCHANGE":
            if source == "akshare":
                # akshare_client 仅有场外分红接口，无场内分红源：不误调 get_fund_div_otc
                skipped.append({
                    "product_code": product.code,
                    "market": product.market,
                    "reason": "akshare 场内分红源暂未覆盖，未建事件",
                })
                continue
            if not product.code.endswith((".SH", ".SZ")):
                # 机器码按 #705 约定自带 .SH/.SZ；缺后缀的脏码不能拼出有效 ts_code
                skipped.append({
                    "product_code": product.code,
                    "market": product.market,
                    "reason": "场内产品代码缺 .SH/.SZ 后缀，未建事件",
                })
                continue
        try:
            if product.market == "CN_EXCHANGE":
                source_errors = (TushareNotConfiguredError, TushareAPIError)
                # #1066：场内机器码自带交易所后缀（#705），直接作为 ts_code
                ts_code = product.code
                dividends = get_fund_div(ts_code)
                source_note = f"tushare fund_div {ts_code}"
            elif source == "akshare":
                source_errors = (AkshareAPIError,)
                dividends = get_fund_div_otc(product.code)
                source_note = f"akshare 分红送配详情 {product.code}"
            else:
                source_errors = (TushareNotConfiguredError, TushareAPIError)
                # 机器码按 #705 约定带 .OF 后缀（seed_base / 净值侧同形）；拼接前剥已有
                # 后缀，对齐 akshare_client.get_fund_div_otc 的 split(".")[0] 口径——
                # 否则拼成 "000001.OF.OF"，fund_div 返回 0 行，检测静默空转。
                ts_code = f"{product.code.split('.')[0]}.OF"
                dividends = get_fund_div(ts_code)
                source_note = f"tushare fund_div {ts_code}"

            for div in dividends:
                if div.get("div_proc") and div["div_proc"] != "实施":
                    continue

                ex_date_str = div.get("ex_date", "")
                record_date_str = div.get("record_date", "")
                if not ex_date_str or not record_date_str:
                    continue

                try:
                    ex_date = datetime.strptime(ex_date_str, "%Y%m%d").date()
                    entitlement_date = datetime.strptime(record_date_str, "%Y%m%d").date()
                except ValueError:
                    continue

                # #766：仅跳过逆序（ex_date < record_date）的脏数据；同日（ex_date == record_date）
                # 是场外分红最常见形态，放行由后续闸门/在途机制处理（见 _check_share_change_events
                # 与 reinvest_receivable 对同日 dividend_pending 的特判）。历史公告由
                # 下方 `ex_date <= pos.snapshot_date` 兜住，不靠本条件防重。
                if ex_date < entitlement_date:
                    continue

                # #771：直造 ORM 绕过服务层校验，是「闸门装在正门、检测走后门」的根因。
                # 金额缺失（tushare 该列可为 NULL）或非正（现场实测 -0.0039）都不建事件，
                # 判据直接复用服务层的 `dividend_div_cash_invalid`（与人工录入侧同一函数，
                # 含 NaN/Inf 不抛异常的防御），另把 NULL 一并挡在检测口——自动来源没有
                # 「先建后补」的语义，宁缺不造空事件。
                event_type = PENDING_DIVIDEND_TYPE
                div_cash = div.get("div_cash")
                unusable_div_cash = (
                    div_cash is None or dividend_div_cash_invalid(event_type, div_cash)
                )

                latest_dates = db.query(
                    PortfolioPosition.portfolio_code,
                    sa_func.max(PortfolioPosition.snapshot_date).label("max_date"),
                ).group_by(PortfolioPosition.portfolio_code).subquery()

                positions = db.query(PortfolioPosition).join(
                    latest_dates,
                    and_(
                        PortfolioPosition.portfolio_code == latest_dates.c.portfolio_code,
                        PortfolioPosition.snapshot_date == latest_dates.c.max_date,
                    ),
                ).filter(
                    PortfolioPosition.product_code == product.code,
                    PortfolioPosition.market == product.market,
                    PortfolioPosition.shares > 0,
                ).all()

                for pos in positions:
                    if not pos.platform_code:
                        continue
                    if ex_date <= pos.snapshot_date:
                        continue

                    existing = db.query(ShareChangeEvent).filter(
                        ShareChangeEvent.portfolio_code == pos.portfolio_code,
                        ShareChangeEvent.product_code == product.code,
                        # #461 / #1125 L2 B1：事件以 event.market 为边界——一码双市场
                        # （同 code 的 CN_OTC 与 CN_EXCHANGE）须各自成事件，缺 market 时
                        # 先建的市场会把另一市场误判为「已存在」而静默漏建。
                        ShareChangeEvent.market == product.market,
                        ShareChangeEvent.ex_date == ex_date,
                        ShareChangeEvent.platform_code == pos.platform_code,
                    ).first()

                    if existing:
                        continue

                    if unusable_div_cash:
                        # 留痕只在「本来会建事件」时产生：无持仓/已过除息日/已有事件的
                        # 组合本来就不该有这笔分红，报出来是噪音
                        key = (product.code, product.market, ex_date)
                        if key not in skipped_keys:
                            skipped_keys.add(key)
                            # S3：区分跳过原因文案——akshare 缺发放日由取数层归一 div_cash=None，
                            # 与「金额缺失/非正」分立（仅留痕文案选择，skip 判定与建事件逻辑不变；
                            # 缺发放日走 dividends_skipped，不产生 pending+degraded 人工兜底）。
                            if source == "akshare" and not div.get("pay_date"):
                                skip_reason = "缺发放日（取数层归一金额 None），未建事件；请核对公告后手工录入"
                            else:
                                skip_reason = "每份分红金额缺失或非正，未建事件；请核对公告后手工录入"
                            skipped.append({
                                "product_code": product.code,
                                "market": product.market,
                                "ex_date": ex_date.isoformat(),
                                "div_cash": div_cash,
                                "reason": skip_reason,
                            })
                        continue

                    # #887 PR2：explicit 配置接线（source_filter=explicit；default 视同无配置，A3）。
                    # 账务路径不读配置——这里只决定建何种 pending 事件，确认/自动确认/闸门/重放仍走既有路径。
                    event_type = PENDING_DIVIDEND_TYPE
                    cash_pay_date = None
                    share_confirm_date = None
                    notes = f"自动检测：{source_note}"
                    pay_raw = div.get("pay_date")
                    pay_missing = pay_raw is None or str(pay_raw).strip() == ""
                    pay_date = None
                    if not pay_missing:
                        try:
                            pay_date = datetime.strptime(str(pay_raw).strip(), "%Y%m%d").date()
                        except ValueError:
                            pay_date = None

                    if product.market == "CN_EXCHANGE":
                        # #1066：场内份额不存在红利再投资机制（REINVEST_ALLOWED_MARKETS 不含
                        # CN_EXCHANGE），不读 dividend-config（写侧恒 CN_OTC）：pay_date 可用且
                        # 过 A5/R8 日期规则即直接建 cash_dividend；否则回退 pending + degraded 留痕。
                        degraded_reason = None
                        if pay_date is None:
                            degraded_reason = "pay_date_missing" if pay_missing else "pay_date_invalid"
                        elif pay_date < ex_date or (
                            entitlement_date == ex_date and pay_date == ex_date
                        ):
                            degraded_reason = "pay_date_not_after_ex"
                        else:
                            event_type = "cash_dividend"
                            cash_pay_date = pay_date
                        if degraded_reason is not None:
                            notes = f"自动检测：{source_note}（场内强制现金回退待定：{degraded_reason}）"
                            dkey = (
                                product.code, product.market, ex_date,
                                pos.portfolio_code, pos.platform_code,
                            )
                            if dkey not in degraded_keys:
                                degraded_keys.add(dkey)
                                degraded.append({
                                    "product_code": product.code,
                                    "market": product.market,
                                    "ex_date": ex_date.isoformat(),
                                    "portfolio_code": pos.portfolio_code,
                                    "platform_code": pos.platform_code,
                                    "config_method": "cash_dividend",
                                    "reason": degraded_reason,
                                })
                        else:
                            notes = f"自动检测：{source_note}（场内强制现金）"
                    else:
                        config = resolve_dividend_method(
                            db, pos.portfolio_code, product.code, product.market,
                            pos.platform_code, entitlement_date, source_filter="explicit",
                        )
                        if config is not None:
                            method = config.dividend_method
                            degraded_reason = None
                            if method == "reinvest_dividend" and product.market not in REINVEST_ALLOWED_MARKETS:
                                degraded_reason = "market_not_allowed"
                            elif pay_date is None:
                                degraded_reason = "pay_date_missing" if pay_missing else "pay_date_invalid"
                            elif method == "cash_dividend":
                                # A5/R8：同日现金严格晚于除息日；非同日允许等于（不比人工路径更严）
                                same_day = entitlement_date == ex_date
                                if pay_date < ex_date or (same_day and pay_date == ex_date):
                                    degraded_reason = "pay_date_not_after_ex"
                                else:
                                    event_type = "cash_dividend"
                                    cash_pay_date = pay_date
                            elif method == "reinvest_dividend":
                                exchange = exchange_for_market(product.market)
                                if pay_date <= ex_date:
                                    degraded_reason = "pay_date_not_after_ex"
                                elif not is_trading_day(db, pay_date, exchange=exchange):
                                    degraded_reason = "reinvest_non_trading_day"
                                else:
                                    # A5b：再投滞后守卫 pay >= ex 后第 nav_lag_days+1 个交易日；
                                    # nav_lag_days=0 退化为 pay 晚于 ex（既有人工路径不变）；日历耗尽回退待定
                                    lag_day = try_get_next_trading_day(
                                        db, ex_date, days=(product.nav_lag_days or 0) + 1, exchange=exchange,
                                    )
                                    if lag_day is None or pay_date < lag_day:
                                        degraded_reason = "reinvest_nav_lag_window"
                                    else:
                                        event_type = "reinvest_dividend"
                                        share_confirm_date = pay_date
                            if degraded_reason is not None:
                                event_type = PENDING_DIVIDEND_TYPE
                                cash_pay_date = None
                                share_confirm_date = None
                                notes = f"自动检测：{source_note}（explicit {method} 回退待定：{degraded_reason}）"
                                dkey = (
                                    product.code, product.market, ex_date,
                                    pos.portfolio_code, pos.platform_code,
                                )
                                if dkey not in degraded_keys:
                                    degraded_keys.add(dkey)
                                    degraded.append({
                                        "product_code": product.code,
                                        "market": product.market,
                                        "ex_date": ex_date.isoformat(),
                                        "portfolio_code": pos.portfolio_code,
                                        "platform_code": pos.platform_code,
                                        "config_method": method,
                                        "reason": degraded_reason,
                                    })
                            else:
                                notes = f"自动检测：{source_note}（explicit 配置 {method}）"

                    event = ShareChangeEvent(
                        portfolio_code=pos.portfolio_code,
                        product_code=product.code,
                        market=product.market,
                        event_type=event_type,
                        ex_date=ex_date,
                        entitlement_date=entitlement_date,
                        platform_code=pos.platform_code,
                        event_source=source,
                        div_cash=div_cash,
                        cash_pay_date=cash_pay_date,
                        share_confirm_date=share_confirm_date,
                        status="pending",
                        notes=notes,
                    )
                    event_key = share_event_dedupe_hash(
                        portfolio_code=pos.portfolio_code,
                        product_code=product.code,
                        market=product.market,
                        event_type=event_type,
                        ex_date=ex_date,
                        platform_code=pos.platform_code,
                    )
                    sp = None
                    try:
                        # 每条候选独立 savepoint，且 add 必须在 savepoint 内：
                        # 1062 只跳过该事件，不回滚同产品其他持仓检测（#997 B7）。
                        # 显式事务避免 MySQL 1213 后 with 退出再回滚已消失的保存点。
                        sp = db.begin_nested()
                        event.dedupe_key = event_key
                        db.add(event)
                        db.flush()
                        sp.commit()
                    except IntegrityError as exc:
                        if db.get_nested_transaction() is sp:
                            sp.rollback()
                        if not is_dedupe_unique_violation(
                            exc, "uq_share_change_event_dedupe_key"
                        ):
                            raise
                        skipped.append({
                            "product_code": product.code,
                            "market": product.market,
                            "ex_date": ex_date.isoformat(),
                            "portfolio_code": pos.portfolio_code,
                            "platform_code": pos.platform_code,
                            "reason": "已存在同自然键的分红事件，唯一键冲突跳过",
                        })
                        continue
                    detected += 1

            db.commit()

        except source_errors as e:
            logger.warning(f"分红检测跳过 {product.code}: {e}")
            db.rollback()
            fetch_failed.append({
                "product_code": product.code,
                "market": product.market,
                "reason": str(e),
            })
        except Exception as e:
            logger.error(f"分红检测失败 {product.code}: {e}")
            db.rollback()

    return detected, skipped, degraded, fetch_failed


def run_calendar_sync(db: Session, year: Optional[int] = None) -> dict:
    """执行交易日历同步任务（#777 起 SSE + HKEX 双日历）

    两套日历逐一同步、synced_count 汇总；任一市场失败即异常上抛，
    任务终态响亮失败，不静默吸收（HKEX 缺同步会让港互认取价回退无据）。

    部分写入边界（#778 评审 m-3）：SSE 段 flush 后 HKEX 段抛错时，run_task 的
    异常路径不回滚复用 session，已 flush 的 SSE 行会随 failed 终态提交落库——
    「响亮失败」指任务状态与 error_message，不承诺零写入。日历是幂等参考数据
    （重同步判重跳过），该残留无害、不单独加事务分段。
    """
    from app.services.trading_calendar_service import (
        sync_trading_calendar,
        SUPPORTED_EXCHANGES,
    )

    if year is None:
        # 元旦 00:00–07:59 CST 在 UTC 进程钟上仍属旧年（#746）：取年份必须用业务日，
        # 否则 1 月 1 日 02:00 的年度日历同步会同步到旧年度
        year = business_today().year

    total = 0
    per_exchange = {}
    for ex in SUPPORTED_EXCHANGES:
        result = sync_trading_calendar(db=db, year=year, exchange=ex)
        per_exchange[ex] = result["synced_count"]
        total += result["synced_count"]

    return {
        "synced_count": total,
        "year": year,
        "per_exchange": per_exchange,
    }


def run_log_cleanup(db: Session) -> dict:
    """执行日志清理任务"""
    return cleanup_old_logs(db)


# ---------------------------------------------------------------------------
# 任务执行记录编排（#406）
# ---------------------------------------------------------------------------
#
# 派发表：(db, log_id) -> 任务返回 dict。log_id 只被 nav_sync 使用（挂 NavSyncDetail）；
# 其余任务的返回结构不统一，records_* 由 _derive_log_fields 按 task_code 归一。
_TASK_DISPATCH: Dict[str, Callable[[Session, int], dict]] = {
    "nav_sync": run_nav_sync,
    "snapshot_generate": lambda db, log_id: run_snapshot_generate(db),
    "trading_calendar_sync": lambda db, log_id: run_calendar_sync(db),
    "log_cleanup": lambda db, log_id: run_log_cleanup(db),
}


def _join_warnings(warnings: List[dict]) -> str:
    """warnings 通道落终态 `error_message` 的逐条标签。

    `auto_confirm_skipped` 附组合与事件身份（#771 评审）：只拼 type 会得到一串重复的
    `auto_confirm_skipped`，运维看不出哪个组合的哪条事件在等补录，明细只能翻运行时
    INFO 日志或手工查 pending 事件。形态照 nav_sync 的 `dividends_skipped`（产品@除息日
    div_cash=…）。其余 warning 类型无稳定身份字段，保持只落 type。
    """
    return "; ".join(
        f"{w.get('type')}({w.get('portfolio_code', '?')}#{w.get('event_id', '?')})"
        if w.get("type") == "auto_confirm_skipped"
        else w.get("type", "unknown")
        for w in warnings
    )


def _product_market_label(item: dict) -> str:
    """留痕条目的产品标签：带 `market` 时输出 `产品[市场]`（#1125 L2 B1：同 code 双市场
    的跳过/回退/取数失败条目须能凭标签区分），缺 `market` 的旧形态保持 `产品`。"""
    code = item.get("product_code", "?")
    market = item.get("market")
    return f"{code}[{market}]" if market else code


def _format_dividend_skip(item: dict) -> str:
    """`dividends_skipped` 条目的终态标签。

    公告级跳过含 ex_date/div_cash（形态照旧）；#1066 的产品级跳过（akshare 场内源未覆盖、
    场内代码缺后缀）没有公告日期，只输出 产品[市场]（原因）。
    """
    product = _product_market_label(item)
    if item.get("ex_date"):
        return (
            f"{product}@{item.get('ex_date', '?')} "
            f"div_cash={item.get('div_cash')}（{item.get('reason', '金额不可用')}）"
        )
    return f"{product}（{item.get('reason', '未建事件')}）"


def _derive_log_fields(
    task_code: str, result: dict
) -> Tuple[str, Optional[int], Optional[int], Optional[int], Optional[str]]:
    """把各任务的返回 dict 归一为 (status, records_total, records_success, records_failed,
    error_message)。

    口径（#406）：
    - `nav_sync`：total=products_count、failed=len(failed_products)、success=差额，
      满足 total == success + failed；`degraded_products`（#704）不改 status/records
      （降级批次单位净值已同步），只落到 error_message；
    - `snapshot_generate`：total=portfolios_processed（每组合 +1）、failed=出现失败的
      **唯一组合数**（auto_confirm_failed 与 failed_portfolios 按 portfolio_code 去重，
      #715 复核：三计数同单位，杜绝多日回补 × 每日多条自动确认失败、或同一组合既
      auto_confirm_failed 又 failed_portfolios 时把 success 算成负数；fail-fast 中断
      回补的组合计入失败 → 终态 partial_success）、success=差额；逐条失败明细仍留在
      error_message；#305 的 warnings / auto_confirm_failed 归并语义与 1000 字符截断
      原样保留（原先写在 routers/tasks.py 的按 code 分支里）；
    - `trading_calendar_sync`：total=success=synced_count，failed 为 None
      （成功即写入的交易日数，「失败」无度量口径）；
    - `log_cleanup`：total=success=删除总行数，failed 为 None（同上）。

    **records_failed 为 None 表示「未度量」，不是「零失败」**——语义不明处宁可留空，
    也不写一个会被读成「本次没有失败」的 0（与 #406 消除「恒 null 摆设列」的初衷一致：
    空值要能表达「不知道」，有值必须是真的）。
    """
    if task_code == "nav_sync":
        failed = len(result.get("failed_products") or [])
        total = result.get("products_count") or 0
        status = "success" if not failed else "partial_success"
        # 降级不是失败（单位净值已同步、既有累计净值已保留），但必须在终态可见（#704），
        # 与 snapshot_generate 用 error_message 承载 warnings 同一手法。
        # 分红跳过（#771）同理：公告有效但金额不可用，未建事件不是失败，不记不静默。
        degraded = result.get("degraded_products") or []
        skipped_dividends = result.get("dividends_skipped") or []
        # #1066：分红检测取数异常（源级错误），产品级留痕，不改 status/records。
        # #1125 L2 S2：该段是失败信号，前置在 error_message 段首——长前段（累计净值降级
        # / 分红跳过 / 回退待定）在 ERROR_MESSAGE_MAX 截断下不得把它整体挤出。
        # #1125 复审 S1：条目已带 market，标签与跳过/回退段同用 产品[市场]（同 code 双市场
        # 失败可区分）。
        fetch_failed = result.get("dividends_fetch_failed") or []
        segments = []
        if fetch_failed:
            segments.append(
                "分红检测取数失败: " + "; ".join(
                    f"{_product_market_label(item)}（{item.get('reason', '未知错误')}）"
                    for item in fetch_failed
                )
            )
        if degraded:
            segments.append(
                f"累计净值降级: {', '.join(degraded)}（本批未取到累计净值，已有值保留）"
            )
        if skipped_dividends:
            segments.append(
                "分红公告跳过: " + "; ".join(
                    _format_dividend_skip(item) for item in skipped_dividends
                )
            )
        # #887 PR2 / #1066：回退待定（explicit 配置命中或场内强制现金缺可用 pay_date，
        # 建了 pending 但未落地），与跳过语义分立
        degraded_dividends = result.get("dividends_degraded") or []
        if degraded_dividends:
            segments.append(
                "分红回退待定: " + "; ".join(
                    f"{_product_market_label(item)}@{item.get('ex_date', '?')} "
                    f"{item.get('portfolio_code', '?')}#{item.get('platform_code', '?')} "
                    f"（{item.get('config_method', '?')} → {item.get('reason', '?')}）"
                    for item in degraded_dividends
                )
            )
        error_message = (" | ".join(segments)[:ERROR_MESSAGE_MAX] if segments else None)
        return status, total, total - failed, failed, error_message

    if task_code == "snapshot_generate":
        warnings = result.get("warnings") or []
        failed_items = result.get("auto_confirm_failed") or []
        failed_portfolios = result.get("failed_portfolios") or []
        total = result.get("portfolios_processed") or 0
        # records_* 三计数同单位（唯一组合，#715 复核 Blocker）：failed 按出现失败的组合
        # 去重计数——按事件求和会在多日回补/同组合多条失败时把 success 算成负数。逐条明细
        # 仍留在 error_message。min(total) 兜住畸形输入（组合身份缺失或越界）下 failed 不
        # 超过 total，保住 success 非负与 total == success + failed 守恒。
        failed_codes = {
            code
            for code in (
                r.get("portfolio_code") for r in (*failed_items, *failed_portfolios)
            )
            if code is not None
        }
        failed_count = min(len(failed_codes), total)
        error_message = None
        if failed_items or failed_portfolios:
            status = "partial_success"
            segments = []
            if failed_portfolios:
                segments.append("快照生成失败: " + "; ".join(
                    f"{r.get('portfolio_code', 'UNKNOWN')}@{r.get('date', '?')} "
                    f"{r.get('code', 'UNKNOWN')}: {r.get('error', '')}"
                    for r in failed_portfolios
                ))
            if failed_items:
                segments.append("; ".join(
                    f"{r.get('code', 'UNKNOWN')}: {r.get('error', '')}" for r in failed_items
                ))
            if warnings:
                segments.append("warnings: " + _join_warnings(warnings))
            error_message = " | ".join(segments)[:ERROR_MESSAGE_MAX]
        elif warnings:
            status = "success"
            error_message = ("warnings: " + _join_warnings(warnings))[:ERROR_MESSAGE_MAX]
        else:
            status = "success"
        return status, total, total - failed_count, failed_count, error_message

    if task_code == "trading_calendar_sync":
        synced = result.get("synced_count") or 0
        return "success", synced, synced, None, None

    if task_code == "log_cleanup":
        deleted = result or {}
        total = sum(v for v in deleted.values() if isinstance(v, int))
        return "success", total, total, None, None

    # 派发表与归一表必须同时覆盖：漏一处说明新增任务只加了 dispatch、没定 records 口径
    raise ValueError(f"未定义任务执行记录口径: {task_code}")


def run_task(
    db: Session,
    task_code: str,
    trigger_type: str = TRIGGER_MANUAL,
    execution_id: Optional[int] = None,
) -> dict:
    """任务执行记录的单一编排入口（#406）：建 log → 跑任务 → 落终态。

    手动触发（routers/tasks.py）与调度触发（services/scheduler_service.py）共用本函数，
    两者的 status / records / error 口径由此不会漂移。

    事务与 session（backend/AGENTS.md「分层目录与职责」节）：
    - **复用调用方 session**，不 close、异常路径不 rollback——`running` 行在任务开跑前
      就 commit（独立事务段，长任务期间亦可查），故异常时不能回滚掉它；任务体内未提交的
      业务写入由任务自身的编排语义收口（run_nav_sync 逐产品 checkpoint 保留部分成功、
      _generate_snapshots_for_date 逐日内部 rollback + commit）。
    - 多段 commit（running → 终态）属 §1.1「合理例外」中 task_runner checkpoint 的同族，
      不新增例外类型。

    失败语义：
    - 任务抛异常 → status=failed、error_message=str(e)（保留摘要语义）、
      error_stack=traceback；异常原样上抛，交调用方决定 HTTP 映射（router → 500）。
    - 未知 task_code → 抛 NotFoundError，**不建 log 行**（没执行过的任务不该有执行记录）。
    - `task.last_run_at` 在任务真正执行后写入（成功与失败都写），未知 code 不写。

    `execution_id`（#714）：手动异步路径接管 `submit_task` 预建的 pending 记录行，
    不新建行——提交（pending）与真正开始执行（running）分两段，单 active 锁才有
    可计数的对象。调度触发与既有同步调用都不传，行为逐字不变。
    """
    if task_code not in _TASK_DISPATCH:
        raise NotFoundError(
            code="TASK_NOT_FOUND",
            message=f"未知任务: {task_code}",
            details={"available_tasks": sorted(_TASK_DISPATCH)},
        )

    started_at = datetime.now()
    if execution_id is None:
        log = TaskExecutionLog(
            task_code=task_code,
            trigger_type=trigger_type,
            status="running",
            started_at=started_at,
        )
        db.add(log)
    else:
        log = (
            db.query(TaskExecutionLog)
            .filter(TaskExecutionLog.id == execution_id)
            .first()
        )
        if log is None:
            raise NotFoundError(
                code="TASK_NOT_FOUND",
                message=f"任务执行记录 {execution_id} 不存在",
                details={"task_code": task_code},
            )
        log.status = "running"
        log.started_at = started_at
    db.commit()
    db.refresh(log)

    result: Optional[dict] = None
    failure: Optional[BaseException] = None
    stack: Optional[str] = None
    try:
        result = _TASK_DISPATCH[task_code](db, log.id)
    except BaseException as exc:  # noqa: BLE001 —— 终态记录后原样上抛，不吞
        failure = exc
        stack = traceback.format_exc()

    finished_at = datetime.now()
    log.finished_at = finished_at
    log.duration_ms = int((finished_at - started_at).total_seconds() * 1000)

    if failure is not None:
        log.status = "failed"
        log.error_message = str(failure)[:ERROR_MESSAGE_MAX] if str(failure) else type(failure).__name__
        log.error_stack = stack
        # exc_info 传异常实例：单行 JSON 形态下堆栈折进 exception 字段，
        # 不会与其他字段拼成多行（#404）。task_code / trigger_type 是自由键，
        # 经 extra 随本条日志落 JSON——注意禁用 "message" 保留字。
        logger.error(
            f"任务 {task_code} 执行失败: {failure}",
            exc_info=failure,
            extra={"task_code": task_code, "trigger_type": trigger_type},
        )
    else:
        status, total, success, failed, error_message = _derive_log_fields(task_code, result)
        log.status = status
        log.records_total = total
        log.records_success = success
        log.records_failed = failed
        log.error_message = error_message

    task = db.query(ScheduledTask).filter(ScheduledTask.code == task_code).first()
    if task:
        task.last_run_at = finished_at

    db.commit()

    if failure is not None:
        raise failure
    return result


# ---------------------------------------------------------------------------
# 手动触发投递入口（#714）
# ---------------------------------------------------------------------------


def submit_task(task_code: str, triggered_by: str = TRIGGER_MANUAL) -> int:
    """提交后台任务执行，立即返回 TaskExecutionLog.id。

    为什么需要它（#714）：`POST /api/system/tasks/{code}/run` 原先在请求内同步跑完任务，
    请求寿命 = 任务时长，而 nginx `location /api/` 的 `proxy_read_timeout` 是 60s——
    nav_sync 实测 162s 会被网关切断成 504，任务却在服务端照常成功，调用方只看到
    「假失败」。改为提交 + 轮询后 HTTP 请求与任务时长解耦。

    单 active 锁：同一 task_code 已有 pending/running 记录时抛 ConflictError。
    此前手动路径**完全没有**并发保护（连击会并发跑两份 nav_sync，各自建一条记录），
    调度侧的 MySQL `GET_LOCK`（scheduler_service）只挡调度、不挡 HTTP，故在此补上。

    事务与 session（backend/AGENTS.md「分层目录与职责」节的任务投递入口口径，#592 方案 A）：
    **自持 SessionLocal、不接受注入会话**——后台线程另开会话按 execution_id 取任务，
    只 flush 会丢任务；正因这里必须 commit，才不得借用调用方的会话。
    """
    from app.context import get_request_id
    from app.database import SessionLocal
    from app.services.market_data_service import ConflictError, _get_executor

    if task_code not in _TASK_DISPATCH:
        raise NotFoundError(
            code="TASK_NOT_FOUND",
            message=f"未知任务: {task_code}",
            details={"available_tasks": sorted(_TASK_DISPATCH)},
        )

    # 须在请求线程内读取，且早于投递（同 snapshot_recalc_job 的理由）
    request_id = get_request_id()

    db = SessionLocal()
    try:
        active = (
            db.query(TaskExecutionLog)
            .filter(
                TaskExecutionLog.task_code == task_code,
                TaskExecutionLog.status.in_(["pending", "running"]),
            )
            .count()
        )
        if active > 0:
            raise ConflictError(
                f"任务 {task_code} 仍在执行中，请等待上一次完成后再触发"
            )

        log = TaskExecutionLog(
            task_code=task_code,
            trigger_type=triggered_by,
            status="pending",
        )
        db.add(log)
        db.commit()
        db.refresh(log)
        execution_id = log.id

        # 投递失败不得留下 pending 孤儿：单 active 锁计 pending+running，一行永不执行的
        # pending 会此后 409 掉该 code 的所有提交，只有重启才清得掉。
        # submit 抛出即任务从未入队，不会有执行体抢先改状态，此处改写终态无竞态。
        try:
            _get_executor().submit(
                _run_task_in_background,
                execution_id,
                task_code,
                triggered_by,
                request_id,
            )
        except Exception as e:
            log.status = "failed"
            log.error_message = f"任务投递失败: {e}"[:ERROR_MESSAGE_MAX]
            log.finished_at = datetime.now()
            db.commit()
            raise
        return execution_id
    finally:
        db.close()


def _run_task_in_background(
    execution_id: int,
    task_code: str,
    trigger_type: str,
    request_id: Optional[str] = None,
) -> None:
    """后台线程执行体：自持 Session，接管提交时预建的 pending 记录行。

    上下文传播同 #405：绑定触发请求的 request_id，使任务日志可与该请求串联；
    actor 刻意不传播——后台执行无请求主体。
    """
    from app.context import RequestContext, request_context_var
    from app.database import SessionLocal

    token = request_context_var.set(RequestContext(request_id=request_id))
    db = SessionLocal()
    try:
        run_task(db, task_code, trigger_type=trigger_type, execution_id=execution_id)
    except BaseException:
        # run_task 已落终态（failed + error_message/error_stack）并 logger.error 带栈，
        # 再原样上抛。这里不重复记录：Future 的异常默认无人 join、静默丢弃，
        # 显式吞掉比留一条「看起来没处理」的歧义好。
        pass
    finally:
        db.close()
        request_context_var.reset(token)


def recover_orphan_task_executions() -> int:
    """启动时把遗留的 pending/running 执行记录标记为 interrupted（#714）。

    与 `submit_task` 的单 active 锁配套：进程在提交后崩溃留下的未终态行不会再被执行体
    接管，不回收就会**永久 409 掉该 code 的后续手动触发**——把「假失败」换成「永久拒绝」
    比原问题更糟。判据与 `recover_orphan_jobs` 一致（#592）：本函数只在启动期调用，此时
    线程池是全新的进程内单例，任何未终态行都不可能被执行，故无需时间阈值。

    多 worker 取舍（与 `recover_orphan_jobs` 同族，成文接受、不视为缺陷）：生产为
    `--workers 2`（backend/Dockerfile），任一 worker 重启都会跑本函数，它按 status 全表
    扫描、不区分进程归属，故会把**另一个仍在运行的 worker** 正跑着的 running 行标成
    `interrupted`，提前松开单 active 锁（此后同 code 可再投一份）。「单 worker 内任何未
    终态行都不可能被执行」这句前提只在单进程成立；跨进程收紧需要 DB 级归属标记或时间
    阈值，收益不抵复杂度，暂沿用 #592 的既有取舍。
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        orphans = (
            db.query(TaskExecutionLog)
            .filter(TaskExecutionLog.status.in_(["pending", "running"]))
            .all()
        )
        for log in orphans:
            reason = (
                "提交后未被执行体接管" if log.status == "pending" else "可能上次崩溃遗留"
            )
            log.status = "interrupted"
            log.error_message = (
                (log.error_message or "")
                + f" [启动时标记为 interrupted：{reason}]"
            )[:ERROR_MESSAGE_MAX]
            log.finished_at = datetime.now()
        db.commit()
        return len(orphans)
    finally:
        db.close()
