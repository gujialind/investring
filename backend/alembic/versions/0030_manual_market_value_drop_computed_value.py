"""manual_market_value 删除 computed_value（#976）。

`computed_value` 是写入瞬间按「从 0 累计、全量 confirmed、不含任何更新」算出的旧口径
值，与页面「可用现金」（快照基线 + 增量）不同源，唯一用途是解释手动更新；#976 起该
职责由审计 `new_value.reference_cash`（提交时参照值）承担，列整体退役。

**不可逆数据丢失**：upgrade 的 DROP COLUMN 会丢弃全部历史数值；downgrade 只重建
可空 Numeric(15,4) 列，不恢复数值。历史审计行里的 computed_value 旧键保留（审计不可
改），新记录不再写入该键。

幂等设计：upgrade/downgrade 均先查列存在性（兼容 create_all 目标态，同 0029）。
"""
from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

TABLE = "manual_market_value"
COLUMN = "computed_value"


def _has_column(bind) -> bool:
    inspector = sa.inspect(bind)
    return COLUMN in {col["name"] for col in inspector.get_columns(TABLE)}


def upgrade():
    bind = op.get_bind()
    if _has_column(bind):
        op.drop_column(TABLE, COLUMN)


def downgrade():
    bind = op.get_bind()
    if not _has_column(bind):
        op.add_column(TABLE, sa.Column(COLUMN, sa.Numeric(15, 4), nullable=True))