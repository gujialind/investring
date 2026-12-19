"""#1077：0033 app_cache_version 建表、预置版本行、幂等与无损 downgrade 往返。

形态对齐 test_migration_0032：直接按文件路径加载迁移模块，在临时 SQLite 上用
Alembic Operations 上下文执行 upgrade/downgrade；字符集口径额外用 MySQL 方言编译
模型 DDL 与迁移常量核对（真实 MySQL 往返由 CI 的 downgrade/upgrade 作业覆盖）。
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable


PATH = Path(__file__).resolve().parents[2] / (
    "alembic/versions/0033_app_cache_version.py"
)
spec = importlib.util.spec_from_file_location("migration_0033", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def _run(fn, conn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


def _has_table(conn) -> bool:
    return sa.inspect(conn).has_table(migration.TABLE)


def _rows(conn):
    return conn.execute(
        sa.text(
            f"SELECT namespace, version FROM {migration.TABLE} ORDER BY namespace"
        )
    ).fetchall()


def test_revision_and_self_contained_charset_constants():
    assert migration.revision == "0033"
    assert migration.down_revision == "0032"
    text = PATH.read_text(encoding="utf-8")
    # 迁移自包含纪律：不 import app 代码（0032 测试同守卫）。
    assert "from app.models" not in text
    assert migration.CHARSET == "utf8mb4"
    assert migration.COLLATE == "utf8mb4_general_ci"
    assert migration.DEFAULT_NAMESPACE == "product_summary"


def test_model_registered_and_mysql_ddl_carries_utf8mb4():
    from app.models.app_cache_version import AppCacheVersion

    table = AppCacheVersion.__table__
    assert table.name == migration.TABLE
    # 主键 = namespace；version 为 BigInteger NOT NULL。
    assert [c.name for c in table.primary_key.columns] == ["namespace"]
    version_col = table.c.version
    assert isinstance(version_col.type, sa.BigInteger)
    assert version_col.nullable is False

    ddl = str(
        CreateTable(table).compile(dialect=mysql.dialect())
    ).replace("\n", "")
    assert "CHARSET=utf8mb4" in ddl, ddl
    assert "COLLATE utf8mb4_general_ci" in ddl, ddl


def test_up_seed_idempotent_downgrade_drop_and_reupgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'migration0033.db'}")

    with engine.connect() as conn:
        # 全新库：upgrade 建表并预置 product_summary=0。
        _run(migration.upgrade, conn)
        assert _has_table(conn)
        assert _rows(conn) == [("product_summary", 0)]

        # 重复 upgrade：建表守卫 + 预置行存在性守卫，均 no-op，不插重复行。
        _run(migration.upgrade, conn)
        _run(migration.upgrade, conn)
        assert _rows(conn) == [("product_summary", 0)]
        conn.commit()

        inspector = sa.inspect(conn)
        columns = {c["name"]: c for c in inspector.get_columns(migration.TABLE)}
        assert set(columns) == {"namespace", "version", "updated_at"}
        pk = inspector.get_pk_constraint(migration.TABLE)
        assert pk["constrained_columns"] == ["namespace"]

        # downgrade 无损 drop 且幂等（重复 downgrade 不报错）。
        _run(migration.downgrade, conn)
        assert not _has_table(conn)
        _run(migration.downgrade, conn)
        assert not _has_table(conn)
        conn.commit()

        # 重新 upgrade：可完整重建并重新预置（证明往返可逆）。
        _run(migration.upgrade, conn)
        assert _has_table(conn)
        assert _rows(conn) == [("product_summary", 0)]
        conn.commit()

    engine.dispose()


def test_upgrade_is_idempotent_when_table_preexists_without_seed(tmp_path):
    """模拟 create_all 已建目标态但未种子：upgrade 不重复建表、只补预置行。"""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'migration0033_pre.db'}")
    from app.models.base import Base
    import app.models  # noqa: F401  注册全量模型

    Base.metadata.create_all(
        engine, tables=[Base.metadata.tables[migration.TABLE]]
    )

    with engine.connect() as conn:
        assert _has_table(conn)
        assert _rows(conn) == []
        _run(migration.upgrade, conn)
        assert _rows(conn) == [("product_summary", 0)]
        # 再跑一次仍只有一行。
        _run(migration.upgrade, conn)
        assert _rows(conn) == [("product_summary", 0)]
        conn.commit()
    engine.dispose()
