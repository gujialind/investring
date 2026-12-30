"""产品级非披露日取价例外表 nav_price_exception（#1198）。

例外键是**名义取价日**（`price_date`），不是实际取价日：命中已确认例外时，快照取价
沿用该日之前最近一个已入库净值，实际取价日由解析层算出并落在
`portfolio_position.actual_price_date`（0035）。沿用值永不写入 `price_record`（#701）。

唯一键 `(product_code, market, price_date)` 兼作幂等键：自动发现（PR2）重复产出候选
不新增行。`status` 承载状态机（candidate / confirmed / rejected / revoked），只有
confirmed 影响取价。

可逆（条件拒绝降级，零写入整体中止，0019/0022/0025/0027 同族）：downgrade 先探测表内
是否已有任何行——登记过的例外是解释已生成快照估值的记账事实，命中即在任何 DDL 之前
RuntimeError；空表 → drop table，完整可逆。

幂等：`_has_table` 守卫建表（兼容 create_all 已建目标态与 MySQL DDL 部分成功）。
字符集与全库统一口径一致（utf8mb4 / utf8mb4_general_ci，与
app/constants/db_charset.py 同步；迁移自包含，不 import app 代码）。
"""

from alembic import op
import sqlalchemy as sa


revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

TABLE = "nav_price_exception"
# 与 app/constants/db_charset.py 同步（迁移自包含，不 import app 代码）。
CHARSET = "utf8mb4"
COLLATE = "utf8mb4_general_ci"

EXCEPTION = sa.table(TABLE, sa.column("id", sa.Integer()))


def _has_table(bind) -> bool:
    return sa.inspect(bind).has_table(TABLE)


def upgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("product_code", sa.String(20), nullable=False),
        sa.Column("market", sa.String(20), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("treatment", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("source_ref", sa.String(500), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(50), nullable=True),
        sa.Column("confirmed_by", sa.String(50), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["product_code", "market"], ["product.code", "product.market"],
            name="fk_nav_price_exception_product", ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "product_code", "market", "price_date",
            name="uq_nav_price_exception_key",
        ),
        mysql_charset=CHARSET, mysql_collate=COLLATE,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if not _has_table(bind):
        return
    # 探测先行、零写入整体中止：登记过的例外解释着已落库快照的沿用估值，不能销毁。
    if bind.execute(
        sa.select(sa.literal(1)).select_from(EXCEPTION).limit(1)
    ).first() is not None:
        raise RuntimeError(
            "0034 拒绝降级：nav_price_exception 已有登记行；这些行解释已生成快照的沿用估值，"
            "不能销毁；本迁移未修改任何数据，请前滚或另获授权处置"
        )
    op.drop_table(TABLE)
