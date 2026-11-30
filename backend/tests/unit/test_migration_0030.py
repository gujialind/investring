"""#976：在 pytest 自有库验证迁移 0030（删除 manual_market_value.computed_value）的往返与幂等。"""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

PATH = Path(__file__).resolve().parents[2] / (
    "alembic/versions/0030_manual_market_value_drop_computed_value.py"
)
spec = importlib.util.spec_from_file_location("migration_0030", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)

TABLE = "manual_market_value"
COLUMN = "computed_value"


def _run(fn, conn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


def _columns(conn):
    return {c["name"] for c in sa.inspect(conn).get_columns(TABLE)}


@pytest.fixture
def migration_conn(test_engine, _seed_base_data):
    with test_engine.connect() as conn:
        try:
            yield conn
        finally:
            conn.rollback()
    # 恢复目标态（MySQL DDL 隐式提交）：确保列已删除
    with test_engine.begin() as conn:
        if COLUMN in _columns(conn):
            _run(migration.upgrade, conn)


def test_revision_and_down_revision():
    assert migration.revision == "0030"
    assert migration.down_revision == "0029"
    assert "from app.models" not in PATH.read_text()


def test_upgrade_drops_column_idempotently(migration_conn):
    if COLUMN not in _columns(migration_conn):
        _run(migration.downgrade, migration_conn)
    assert COLUMN in _columns(migration_conn)
    _run(migration.upgrade, migration_conn)
    _run(migration.upgrade, migration_conn)
    assert COLUMN not in _columns(migration_conn)


def test_downgrade_readds_nullable_column(migration_conn):
    _run(migration.downgrade, migration_conn)
    assert COLUMN in _columns(migration_conn)
    col = next(
        c for c in sa.inspect(migration_conn).get_columns(TABLE) if c["name"] == COLUMN
    )
    assert col["nullable"] is True


def test_round_trip(migration_conn):
    _run(migration.upgrade, migration_conn)
    assert COLUMN not in _columns(migration_conn)
    _run(migration.downgrade, migration_conn)
    assert COLUMN in _columns(migration_conn)
    _run(migration.upgrade, migration_conn)
    assert COLUMN not in _columns(migration_conn)


def test_upgrade_without_column_is_noop(migration_conn):
    _run(migration.upgrade, migration_conn)
    _run(migration.upgrade, migration_conn)
    _run(migration.upgrade, migration_conn)
    assert COLUMN not in _columns(migration_conn)