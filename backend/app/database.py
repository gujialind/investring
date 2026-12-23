import re
from contextlib import contextmanager

from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from app.config import get_settings

settings = get_settings()

# Database engine with connection pool configuration
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
    echo=settings.debug,
    hide_parameters=True,  # 密码与 API Key 摘要不能进入 SQL 日志或异常文本。
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    pool_recycle=3600,
)

# SQLite WAL mode configuration (for backward compatibility)
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_conn, connection_record):
    if settings.database_url.startswith("sqlite"):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# 声明式 `Base` 现在定义在 `app/models/base.py`（连同全库建表字符集钩子，issue #433）：
# 模型从包内导入它，避免 `app.database` → `app.models.base` → `app.models/__init__`
# → 某模型 → `app.database` 这条循环。`from app.database import Base` 不再可用，
# 需要 Base 的非模型代码请改 `from app.models.base import Base`。
# 为什么字符集钩子必须挂在 Base 的类体里（而不是 MetaData 参数或 before_create 事件），
# 理由见该模块 docstring。


_INCOME_SORT_VALUES = ("return_desc", "return_asc")
_CONSISTENT_READ_FLAG = "products_read_consistent_snapshot"
_HOLDINGS_BY_PRODUCT_PATH = "/api/positions/portfolio/{portfolio_code}/holdings/by-product"


def _is_income_sorted_products_request(request: Request) -> bool:
    if request.method != "GET":
        return False
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    if path.rstrip("/") != "/api/products":
        return False
    return request.query_params.get("sort") in _INCOME_SORT_VALUES


def _is_holdings_by_product_request(request: Request) -> bool:
    """#1169：组合详情页按产品视图（五档收益聚合取数）同样需要一致读快照。

    路由模板兼容两种形态：完整挂载路径与 include_router 前的相对路径
    （不同 FastAPI 版本 scope["route"].path 口径不同）；无 route 或模板
    不识别时按实际 URL 形态兜底（组合码段不含 `/`）。
    by-platform 视图不取行情摘要，不在本判定内。
    """
    if request.method != "GET":
        return False
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if path and path.rstrip("/") in (
        _HOLDINGS_BY_PRODUCT_PATH,
        "/portfolio/{portfolio_code}/holdings/by-product",
    ):
        return True
    return re.fullmatch(
        r"/api/positions/portfolio/[^/]+/holdings/by-product/?", request.url.path
    ) is not None


@contextmanager
def _consistent_read_session(bind_engine=None):
    target_engine = bind_engine or engine
    if target_engine.dialect.name != "mysql":
        db = SessionLocal(bind=target_engine) if bind_engine is not None else SessionLocal()
        try:
            yield db
        finally:
            db.close()
        return
    connection = target_engine.connect()
    try:
        connection.execution_options(isolation_level="REPEATABLE READ")
        db = SessionLocal(bind=connection)
        db.info[_CONSISTENT_READ_FLAG] = True
        try:
            yield db
        finally:
            db.close()
    finally:
        connection.close()


def begin_consistent_read_snapshot(db: Session) -> None:
    """首次 DB 查询前建立本次请求的只读一致快照（#1077 产品列表 / #1169 持仓按产品）。

    只对 `_consistent_read_session` 标记过的会话（MySQL RR）生效；SQLite 或未标记
    会话为 no-op。commit 结束会话可能已开启的隐式事务，`SET TRANSACTION READ ONLY`
    作用于下一个事务，使本次请求的全部读取（含缓存版本读）共用同一 RR 快照。
    """
    if not db.info.get(_CONSISTENT_READ_FLAG):
        return
    db.commit()
    db.connection().exec_driver_sql("SET TRANSACTION READ ONLY")


def get_db(request: Request):
    if _is_income_sorted_products_request(request) or _is_holdings_by_product_request(request):
        with _consistent_read_session() as db:
            yield db
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
