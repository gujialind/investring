"""#1077：0032 price_record 覆盖索引的声明对齐、幂等与往返。"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


PATH = Path(__file__).resolve().parents[2] / (
    "alembic/versions/0032_price_record_covering_index.py"
)
spec = importlib.util.spec_from_file_location("migration_0032", PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def _run(fn, conn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


def _index_names(conn):
    return {idx["name"] for idx in sa.inspect(conn).get_indexes(migration.TABLE)}


def _index_columns(conn, name):
    for idx in sa.inspect(conn).get_indexes(migration.TABLE):
        if idx["name"] == name:
            return list(idx["column_names"])
    return None


def test_revision_and_no_app_model_imports():
    assert migration.revision == "0032"
    assert migration.down_revision == "0031"
    text = PATH.read_text(encoding="utf-8")
    assert "from app.models" not in text
    assert "ALGORITHM=INPLACE, LOCK=NONE" in text


def test_model_declares_same_covering_index():
    from app.models.price_record import PriceRecord

    index = next(
        (item for item in PriceRecord.__table__.indexes if item.name == migration.INDEX_NAME),
        None,
    )
    assert index is not None, "模型缺少迁移声明的覆盖索引"
    assert [column.name for column in index.columns] == list(migration.COLUMNS)


def test_upgrade_downgrade_round_trip_and_idempotency(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'migration0032.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE price_record ("
            "id INTEGER PRIMARY KEY, "
            "product_code VARCHAR(20) NOT NULL, "
            "market VARCHAR(20) NOT NULL, "
            "price_date DATE NOT NULL, "
            "unit_price NUMERIC(10, 4) NOT NULL, "
            "accumulated_nav NUMERIC(10, 4))"
        ))

    with engine.connect() as conn:
        _run(migration.downgrade, conn)
        assert migration.INDEX_NAME not in _index_names(conn)

        _run(migration.upgrade, conn)
        _run(migration.upgrade, conn)
        assert migration.INDEX_NAME in _index_names(conn)
        assert _index_columns(conn, migration.INDEX_NAME) == list(migration.COLUMNS)

        _run(migration.downgrade, conn)
        _run(migration.downgrade, conn)
        assert migration.INDEX_NAME not in _index_names(conn)

        _run(migration.upgrade, conn)
        conn.commit()
        assert migration.INDEX_NAME in _index_names(conn)
