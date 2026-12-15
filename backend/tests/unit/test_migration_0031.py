"""#997：0031 三表 dedupe_key 列与唯一索引的幂等、往返和 NULL 语义。"""

import importlib.util
from datetime import date
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


PATH = Path(__file__).resolve().parents[2] / (
    "alembic/versions/0031_add_dedupe_keys.py"
)
spec = importlib.util.spec_from_file_location("migration_0031", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def _run(fn, conn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


def _columns(conn, table):
    return {c["name"]: c for c in sa.inspect(conn).get_columns(table)}


def _unique_names(conn, table):
    inspector = sa.inspect(conn)
    indexes = {
        idx["name"] for idx in inspector.get_indexes(table) if idx.get("unique")
    }
    constraints = {
        item["name"] for item in inspector.get_unique_constraints(table)
    }
    return indexes | constraints


def test_revision_and_no_app_model_imports():
    assert migration.revision == "0031"
    assert migration.down_revision == "0030"
    text = PATH.read_text()
    assert "from app.models" not in text
    assert "ALGORITHM=INPLACE, LOCK=NONE" in text


def test_downgrade_upgrade_round_trip_and_idempotency(tmp_path):
    # 独立空库，避免 SQLite batch rebuild 触碰共享种子库的外键；只建迁移
    # 探测/删除列所需最小三表。
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'migration0031.db'}")
    with engine.begin() as conn:
        for table, _ in migration.TARGETS:
            conn.execute(sa.text(
                f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, status VARCHAR(20))"
            ))
        # 模拟 0030 后状态，再升级到 0031。
        _run(migration.upgrade, conn)
    with engine.connect() as conn:
        _run(migration.downgrade, conn)
        for table, index_name in migration.TARGETS:
            assert "dedupe_key" not in _columns(conn, table)
            assert index_name not in _unique_names(conn, table)

        _run(migration.upgrade, conn)
        _run(migration.upgrade, conn)
        for table, index_name in migration.TARGETS:
            column = _columns(conn, table)["dedupe_key"]
            assert column["nullable"] is True
            assert isinstance(column["type"], sa.String)
            assert column["type"].length == 64
            assert index_name in _unique_names(conn, table)

        _run(migration.downgrade, conn)
        _run(migration.downgrade, conn)
        for table, _ in migration.TARGETS:
            assert "dedupe_key" not in _columns(conn, table)

        # 恢复测试库目标态，供后续测试使用；MySQL DDL 会隐式提交。
        _run(migration.upgrade, conn)
        conn.commit()


def test_multiple_null_keys_allowed_and_single_non_null_unique(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'unique0031.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text("""
            CREATE TABLE trade (
                id INTEGER PRIMARY KEY,
                portfolio_code VARCHAR(20) NOT NULL,
                product_code VARCHAR(20) NOT NULL,
                market VARCHAR(20) NOT NULL,
                trade_type VARCHAR(10) NOT NULL,
                trade_date DATE NOT NULL,
                status VARCHAR(20) NOT NULL,
                transfer_group VARCHAR(40) NOT NULL DEFAULT 'g',
                dedupe_key VARCHAR(64)
            )
        """))
        _run(migration.upgrade, conn)
        # 只验证约束本身；NOT NULL 业务列由现有模型测试另行覆盖。使用 trade
        # 的最小必填集合，避免为三张表构造完整外键数据。
        table = sa.table(
            "trade",
            sa.column("portfolio_code", sa.String),
            sa.column("product_code", sa.String),
            sa.column("market", sa.String),
            sa.column("trade_type", sa.String),
            sa.column("trade_date", sa.Date),
            sa.column("status", sa.String),
            sa.column("dedupe_key", sa.String),
        )
        base = {
            "portfolio_code": "PORT001",
            "product_code": "CASH",
            "market": "",
            "trade_type": "sell",
            "trade_date": date(2025, 1, 2),
            "status": "cancelled",
        }
        conn.execute(table.insert(), [
            {**base, "dedupe_key": None},
            {**base, "dedupe_key": None},
        ])
        conn.execute(table.insert(), {**base, "dedupe_key": "a" * 64})
        try:
            conn.execute(table.insert(), {**base, "dedupe_key": "a" * 64})
        except sa.exc.IntegrityError:
            pass
        else:  # pragma: no cover - 失败时给出明确断言
            raise AssertionError("duplicate non-NULL dedupe_key was accepted")
