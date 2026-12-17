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


def _is_income_sorted_products_request(request: Request) -> bool:
    if request.method != "GET":
        return False
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    if path.rstrip("/") != "/api/products":
        return False
    return request.query_params.get("sort") in _INCOME_SORT_VALUES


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


def begin_products_read_snapshot(db: Session) -> None:
    if not db.info.get(_CONSISTENT_READ_FLAG):
        return
    db.commit()
    db.connection().exec_driver_sql("SET TRANSACTION READ ONLY")


def get_db(request: Request):
    if _is_income_sorted_products_request(request):
        with _consistent_read_session() as db:
            yield db
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
