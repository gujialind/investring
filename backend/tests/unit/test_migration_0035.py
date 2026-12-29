"""#1198：在 pytest 自有库验证迁移 0035（portfolio_position 实际取价日与沿用标记）的往返与幂等。"""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

PATH = Path(__file__).resolve().parents[2] / (
    "alembic/versions/0035_portfolio_position_carry_forward.py"
)
spec = importlib.util.spec_from_file_location("migration_0035", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)

TABLE = "portfolio_position"
ACTUAL_PRICE_DATE = "actual_price_date"
CARRIED_FORWARD = "carried_forward"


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
    # 恢复目标态（MySQL DDL 隐式提交）
    with test_engine.begin() as conn:
        if not {ACTUAL_PRICE_DATE, CARRIED_FORWARD} <= _columns(conn):
            _run(migration.upgrade, conn)


def test_revision_and_down_revision():
    assert migration.revision == "0035"
    assert migration.down_revision == "0034"
    assert "from app.models" not in PATH.read_text()


def test_upgrade_adds_columns_idempotently(migration_conn):
    _run(migration.downgrade, migration_conn)
    assert not {ACTUAL_PRICE_DATE, CARRIED_FORWARD} & _columns(migration_conn)

    _run(migration.upgrade, migration_conn)
    _run(migration.upgrade, migration_conn)

    assert {ACTUAL_PRICE_DATE, CARRIED_FORWARD} <= _columns(migration_conn)


def test_downgrade_drops_columns_and_upgrade_restores(migration_conn):
    _run(migration.downgrade, migration_conn)
    assert not {ACTUAL_PRICE_DATE, CARRIED_FORWARD} & _columns(migration_conn)

    _run(migration.upgrade, migration_conn)
    assert {ACTUAL_PRICE_DATE, CARRIED_FORWARD} <= _columns(migration_conn)


def test_insert_without_columns_defaults_to_not_carried_forward(migration_conn):
    """不带新列写入时库级默认生效：沿用标记 0、实际取价日 NULL，语义即「未沿用」。"""
    if not {ACTUAL_PRICE_DATE, CARRIED_FORWARD} <= _columns(migration_conn):
        _run(migration.upgrade, migration_conn)

    product = migration_conn.execute(
        sa.text("SELECT code, market FROM product LIMIT 1")
    ).first()
    portfolio = migration_conn.execute(
        sa.text("SELECT code FROM portfolio LIMIT 1")
    ).first()
    if product is None or portfolio is None:
        pytest.skip("当前库缺 product / portfolio 行，无法构造持仓行")

    migration_conn.execute(
        sa.text(
            f"INSERT INTO {TABLE} "
            "(portfolio_code, product_code, market, snapshot_date, shares, market_value) "
            "VALUES (:portfolio_code, :product_code, :market, '2025-06-09', 100, 100)"
        ),
        {
            "portfolio_code": portfolio[0],
            "product_code": product[0],
            "market": product[1],
        },
    )

    row = migration_conn.execute(
        sa.text(
            f"SELECT {CARRIED_FORWARD}, {ACTUAL_PRICE_DATE} FROM {TABLE} "
            f"WHERE portfolio_code = :portfolio_code AND snapshot_date = '2025-06-09'"
        ),
        {"portfolio_code": portfolio[0]},
    ).first()
    assert row[0] in (0, False)
    assert row[1] is None
