"""portfolio_position 增加实际取价日与沿用标记（#1198）。

名义取价日无净值且命中已确认的产品级非披露日例外时，快照取价沿用该日之前最近一个
已入库净值；`actual_price_date` 记被沿用日、`carried_forward` 标记该行沿用。存量行
`actual_price_date` 留空、`carried_forward` 取默认 0，语义即「未沿用」——快照三表只增
不改，加列不改既有行语义。

两列与 0034 的例外表同批：否则会出现「已沿用但快照行无行级追溯」的窗口，而
`audit_log` 只保留 90 天（`log_cleanup`），事后无法补。

可逆（无损）：两列只承载派生追溯信息，downgrade 直接删列；已生成的沿用估值仍在
`unit_price` / `market_value` 中，删列只丢「这个价是哪天的」这一层解释。
幂等：upgrade/downgrade 均先查列存在性（兼容 create_all 目标态，同 0030）。
"""

from alembic import op
import sqlalchemy as sa


revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

TABLE = "portfolio_position"
ACTUAL_PRICE_DATE = "actual_price_date"
CARRIED_FORWARD = "carried_forward"


def _has_column(bind, column: str) -> bool:
    inspector = sa.inspect(bind)
    return column in {col["name"] for col in inspector.get_columns(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_column(bind, ACTUAL_PRICE_DATE):
        op.add_column(TABLE, sa.Column(ACTUAL_PRICE_DATE, sa.Date(), nullable=True))
    if not _has_column(bind, CARRIED_FORWARD):
        op.add_column(
            TABLE,
            sa.Column(
                CARRIED_FORWARD, sa.Boolean(), nullable=False,
                server_default=sa.text("0"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind, CARRIED_FORWARD):
        op.drop_column(TABLE, CARRIED_FORWARD)
    if _has_column(bind, ACTUAL_PRICE_DATE):
        op.drop_column(TABLE, ACTUAL_PRICE_DATE)
