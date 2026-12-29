"""#1198：在 pytest 自有库验证迁移 0034（nav_price_exception）的往返、幂等与条件拒绝降级。"""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

PATH = Path(__file__).resolve().parents[2] / (
    "alembic/versions/0034_nav_price_exception.py"
)
spec = importlib.util.spec_from_file_location("migration_0034", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)

TABLE = "nav_price_exception"


def _run(fn, conn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


def _has_table(conn) -> bool:
    return sa.inspect(conn).has_table(TABLE)


@pytest.fixture
def migration_conn(test_engine, _seed_base_data):
    with test_engine.connect() as conn:
        try:
            yield conn
        finally:
            conn.rollback()
    # 恢复目标态（MySQL DDL 隐式提交）
    with test_engine.begin() as conn:
        if not _has_table(conn):
            _run(migration.upgrade, conn)


def test_revision_and_down_revision():
    assert migration.revision == "0034"
    assert migration.down_revision == "0033"
    assert "from app.models" not in PATH.read_text()


def test_upgrade_creates_table_with_named_constraints(migration_conn):
    if not _has_table(migration_conn):
        _run(migration.upgrade, migration_conn)

    inspector = sa.inspect(migration_conn)
    columns = {c["name"] for c in inspector.get_columns(TABLE)}
    assert columns == {
        "id", "product_code", "market", "price_date", "treatment", "status",
        "source", "reason", "source_ref", "evidence", "created_by",
        "confirmed_by", "confirmed_at", "created_at", "updated_at",
    }
    unique = {u["name"] for u in inspector.get_unique_constraints(TABLE)}
    assert "uq_nav_price_exception_key" in unique
    fks = {fk["name"] for fk in inspector.get_foreign_keys(TABLE)}
    assert "fk_nav_price_exception_product" in fks


def test_upgrade_is_idempotent(migration_conn):
    _run(migration.upgrade, migration_conn)
    _run(migration.upgrade, migration_conn)
    assert _has_table(migration_conn)


def test_downgrade_drops_empty_table_and_upgrade_restores(migration_conn):
    if not _has_table(migration_conn):
        _run(migration.upgrade, migration_conn)
    migration_conn.execute(sa.text(f"DELETE FROM {TABLE}"))

    _run(migration.downgrade, migration_conn)
    assert not _has_table(migration_conn)

    _run(migration.upgrade, migration_conn)
    assert _has_table(migration_conn)


def test_downgrade_refuses_when_rows_exist(migration_conn):
    if not _has_table(migration_conn):
        _run(migration.upgrade, migration_conn)
    product = migration_conn.execute(
        sa.text("SELECT code, market FROM product LIMIT 1")
    ).first()
    assert product is not None, "种子应至少有一个产品用于外键"
    migration_conn.execute(
        sa.text(
            f"INSERT INTO {TABLE} "
            "(product_code, market, price_date, treatment, status, source) "
            "VALUES (:code, :market, :price_date, 'carry_forward', 'confirmed', 'manual')"
        ),
        {
            "code": product[0],
            "market": product[1],
            "price_date": "2025-06-09",
        },
    )

    with pytest.raises(RuntimeError, match="拒绝降级"):
        _run(migration.downgrade, migration_conn)

    # 零写入整体中止：表与行都还在
    assert _has_table(migration_conn)
    assert migration_conn.execute(
        sa.text(f"SELECT COUNT(*) FROM {TABLE}")
    ).scalar() == 1
