"""#997：三类录入记录增加版本化自然键哈希及唯一索引。

三列均可空：NULL 表示 cancelled、allow_duplicate、子记录或尚未回填。
MySQL 的多个 NULL 不冲突，因此本迁移可先建唯一索引，再由独立脚本按
D1-A 回填历史活跃记录；不在 Alembic 中做大批 DML。

幂等：列、唯一索引/唯一约束分别探测，兼容 create_all 已建目标态及 MySQL
DDL 非事务导致的部分成功。downgrade 删除索引和列；丢失的 key 可在重新
升级后由回填脚本重建，但运行期新写入的 key 无法仅凭 Alembic 恢复。
"""

from alembic import op
import sqlalchemy as sa


revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

TARGETS = (
    ("subscription", "uq_subscription_dedupe_key"),
    ("share_change_event", "uq_share_change_event_dedupe_key"),
    ("trade", "uq_trade_dedupe_key"),
)
COLUMN = "dedupe_key"


def _table_names(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _has_column(bind, table: str) -> bool:
    return COLUMN in {col["name"] for col in sa.inspect(bind).get_columns(table)}


def _unique_kind(bind, table: str, name: str) -> str | None:
    inspector = sa.inspect(bind)
    for index in inspector.get_indexes(table):
        if index.get("name") == name and index.get("unique"):
            return "index"
    for constraint in inspector.get_unique_constraints(table):
        if constraint.get("name") == name:
            return "constraint"
    return None


def _create_unique_index(bind, table: str, index_name: str) -> None:
    if bind.dialect.name == "mysql":
        # MySQL 8.4：二级唯一索引可在线创建；显式 LOCK=NONE，若无法在线完成
        # 应失败而不是退化为阻塞写。标识符来自本文件常量，不接受外部输入。
        op.execute(
            f"ALTER TABLE `{table}` ADD UNIQUE INDEX `{index_name}` "
            f"(`{COLUMN}`), ALGORITHM=INPLACE, LOCK=NONE"
        )
    else:
        op.create_index(index_name, table, [COLUMN], unique=True)


def _drop_unique(bind, table: str, index_name: str) -> None:
    kind = _unique_kind(bind, table, index_name)
    if kind == "constraint" and bind.dialect.name != "mysql":
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_constraint(index_name, type_="unique")
    elif kind is not None:
        # MySQL 的 UNIQUE KEY 由 get_unique_constraints 也可能报告为 constraint；
        # 实际删除统一走 DROP INDEX，不能生成 MySQL 不支持的 DROP CONSTRAINT。
        op.drop_index(index_name, table_name=table)


def upgrade() -> None:
    bind = op.get_bind()
    tables = _table_names(bind)
    for table, index_name in TARGETS:
        if table not in tables:
            continue
        if not _has_column(bind, table):
            op.add_column(table, sa.Column(COLUMN, sa.String(length=64), nullable=True))
        if _unique_kind(bind, table, index_name) is None:
            _create_unique_index(bind, table, index_name)


def downgrade() -> None:
    bind = op.get_bind()
    tables = _table_names(bind)
    for table, index_name in reversed(TARGETS):
        if table not in tables:
            continue
        _drop_unique(bind, table, index_name)
        if _has_column(bind, table):
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table(table) as batch_op:
                    batch_op.drop_column(COLUMN)
            else:
                op.drop_column(table, COLUMN)
