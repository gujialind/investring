import logging
import os
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.database import SessionLocal
from app.bootstrap import check as check_database
from app.logging_config import setup_logging
from app.request_context import (
    REQUEST_ID_HEADER,
    SCOPE_ACTOR_KEY,
    SCOPE_CLIENT_IP_KEY,
    SCOPE_REQUEST_ID_KEY,
    RequestContextMiddleware,
)
from app.routers import auth, investors, portfolios, products, platforms, trading_calendar, data_sources, market_data, subscriptions, trades, share_change_events, positions, logs, tasks, notifications, snapshots, cash_transfers, cash_flows, sync_jobs, asset_classifications, dividend_configs, nav_exceptions, ledgers, dashboard
from app.services.audit_service import record_system_error
from app.services.exceptions import BusinessError
from app.init_tasks import init_scheduled_tasks

logger = logging.getLogger(__name__)

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_database()
    with SessionLocal() as db:
        init_scheduled_tasks(db)

    from app.services.market_data_service import recover_orphan_jobs
    recover_orphan_jobs()

    # #714：手动触发改为「提交 + 轮询」后，未终态的执行记录会占住同 code 的单 active
    # 锁。进程崩溃遗留的 pending/running 行不会再被执行体接管，故启动期一并回收。
    from app.services.task_runner import recover_orphan_task_executions
    recover_orphan_task_executions()

    from app.services.scheduler_service import init_scheduler, shutdown_scheduler
    try:
        init_scheduler()
        yield
    finally:
        shutdown_scheduler()


def _resolve_version() -> str:
    """项目版本单一来源 = 仓库根 VERSION 文件（#375）；APP_VERSION 环境变量优先，供运行期覆盖。"""
    env_version = os.environ.get("APP_VERSION")
    if env_version:
        return env_version
    for parent in Path(__file__).resolve().parents:
        version_file = parent / "VERSION"
        if version_file.is_file():
            return version_file.read_text(encoding="utf-8").strip()
    return "0.0.0"


app = FastAPI(
    title="InvestRing API",
    description="资产组合管理系统 API",
    version=_resolve_version(),
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 请求上下文（request_id + 访问日志）。Starlette 的 add_middleware 后注册者更外，
# 故本中间件包在 CORS 之外，预检 OPTIONS 同样留痕（issue #404）
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(BusinessError)
async def business_error_handler(request: Request, exc: BusinessError):
    """统一领域异常映射：保持 detail.{error,message} 契约不变。"""
    logger.warning(
        "业务拒绝",
        extra={
            "code": exc.code,
            "reason": exc.message,
            "method": request.method,
            "path": request.url.path,
            "status_code": exc.http_status,
        },
    )
    detail = {"error": exc.code, "message": exc.message}
    if exc.details:
        detail["details"] = exc.details
    return JSONResponse(status_code=exc.http_status, content={"detail": detail})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """未预期异常：ERROR 级带完整堆栈 + 落 system_error_log + 500（issue #405）。

    Starlette 把 Exception handler 装在 ServerErrorMiddleware（中间件链**最外层**），
    执行时 RequestContextMiddleware 的 finally 已解绑上下文，故 request_id / actor / IP
    一律从 scope 取回。
    """
    request_id = request.scope.get(SCOPE_REQUEST_ID_KEY)
    extra = {"method": request.method, "path": request.url.path, "status_code": 500}
    if request_id:
        extra["request_id"] = request_id
    logger.error("未预期异常", exc_info=exc, extra=extra)

    # 落库挪进线程池：handler 跑在事件循环里，DB I/O 会阻塞其他请求。
    # request_params 刻意不记——查询串可能带凭据，与访问日志只记 path 同口径。
    await run_in_threadpool(
        record_system_error,
        error_type=type(exc).__name__,
        error_message=str(exc),
        error_stack="".join(traceback.format_exception(exc)),
        request_path=request.url.path,
        request_method=request.method,
        investor_code=request.scope.get(SCOPE_ACTOR_KEY),
        ip_address=request.scope.get(SCOPE_CLIENT_IP_KEY),
    )

    return JSONResponse(
        status_code=500,
        content={"detail": "服务器内部错误，请稍后重试"},
        headers={REQUEST_ID_HEADER: request_id} if request_id else None,
    )


# Include routers
app.include_router(auth.router, prefix="/api/auth", tags=["认证"])
app.include_router(investors.router, prefix="/api/investors", tags=["投资人管理"])
app.include_router(portfolios.router, prefix="/api/portfolios", tags=["组合管理"])
app.include_router(products.router, prefix="/api/products", tags=["产品管理"])
app.include_router(asset_classifications.router, prefix="/api/asset-classifications", tags=["资产分类维度字典"])
app.include_router(platforms.router, prefix="/api/platforms", tags=["平台管理"])
app.include_router(trading_calendar.router, prefix="/api/trading-calendar", tags=["交易日历"])
app.include_router(data_sources.router, prefix="/api/system/data-sources", tags=["数据源配置"])
app.include_router(market_data.router, prefix="/api/market-data", tags=["市场数据"])
app.include_router(subscriptions.router, prefix="/api/subscriptions", tags=["申购赎回"])
app.include_router(trades.router, prefix="/api/trades", tags=["调仓交易"])
app.include_router(share_change_events.router, prefix="/api/share-change-events", tags=["份额变动事件"])
app.include_router(positions.router, prefix="/api/positions", tags=["持仓管理"])
app.include_router(logs.router, prefix="/api/system/logs", tags=["系统日志"])
app.include_router(tasks.router, prefix="/api/system/tasks", tags=["任务管理"])
app.include_router(notifications.router, prefix="/api/system/notifications", tags=["通知"])
app.include_router(snapshots.router, prefix="/api/snapshots", tags=["快照管理"])
app.include_router(cash_transfers.router, prefix="/api/portfolios", tags=["现金转移"])
app.include_router(cash_flows.router, prefix="/api/portfolios", tags=["现金流水"])
app.include_router(sync_jobs.router, prefix="/api/sync-jobs", tags=["价格同步任务"])
app.include_router(dividend_configs.router, prefix="/api/dividend-configs", tags=["分红方式配置"])
app.include_router(nav_exceptions.router, prefix="/api/nav-exceptions", tags=["取价例外"])
app.include_router(ledgers.router, prefix="/api/portfolios", tags=["台账型组合"])
app.include_router(dashboard.router, prefix="/api/dashboard", tags=["仪表盘"])

@app.get("/")
def read_root():
    return {"message": "Welcome to InvestRing API"}

@app.get("/health")
def health_check():
    """健康检查端点，供 Docker 和 CI/CD 使用"""
    return {"status": "healthy"}
