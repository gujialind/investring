"""price_record 覆盖索引（#1077）。

产品列表收益排序的聚合摘要路径需要按 (product_code, market) 读取全历史
accumulated_nav 计数与日期端点；现有唯一索引 uix_price_record 不含
accumulated_nav，S1 计数与 S2/S3 非空端点定位都要回表。新增覆盖索引
(product_code, market, price_date, accumulated_nav) 让这些扫描与定位走索引。

可逆：downgrade 仅删除该索引，不改列、不动业务数据；需要时可重新 upgrade 建回。
幂等：按索引是否存在守卫，兼容 create_all 已建目标态及 MySQL DDL 非事务导致
的部分成功。MySQL 8.4 二级索引在线增删使用 ALGORITHM=INPLACE, LOCK=NONE，
避免阻塞同步写入。
"""

from alembic import op
import sqlalchemy as sa


revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

TABLE = "price_record"
INDEX_NAME = "ix_price_record_cover_nav"
COLUMNS = ("product_code", "market", "price_date", "accumulated_nav")


def _index_exists(bind) -> bool:
    inspector = sa.inspect(bind)
    if TABLE not in inspector.get_table_names():
        return False
    return any(index["name"] == INDEX_NAME for index in inspector.get_indexes(TABLE))


def upgrade() -> None:
    bind = op.get_bind()
    if _index_exists(bind):
        return
    if bind.dialect.name == "mysql":
        columns = ", ".join(f"`{name}`" for name in COLUMNS)
        op.execute(
            f"ALTER TABLE `{TABLE}` ADD INDEX `{INDEX_NAME}` ({columns}), "
            f"ALGORITHM=INPLACE, LOCK=NONE"
        )
    else:
        op.create_index(INDEX_NAME, TABLE, list(COLUMNS))


def downgrade() -> None:
    bind = op.get_bind()
    if not _index_exists(bind):
        return
    if bind.dialect.name == "mysql":
        op.execute(
            f"ALTER TABLE `{TABLE}` DROP INDEX `{INDEX_NAME}`, "
            f"ALGORITHM=INPLACE, LOCK=NONE"
        )
    else:
        op.drop_index(INDEX_NAME, table_name=TABLE)
