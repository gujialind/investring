"""app_cache_version 读模型缓存版本表 + 预置 product_summary 命名空间（#1077）。

产品列表收益排序的进程内摘要缓存以「共享版本号 + 产品集合」为键：写路径在业务
事务内把本表单行 version+1，多 worker/多进程的本地缓存即因版本键变化而自动失效，
无需 Redis 等跨进程中间件。本期只有 product_summary 一个消费方，表结构允许未来扩展
其他读模型命名空间，但不提前抽象通用框架。

可逆（无损）：本表只是缓存协调状态，不是业务权威数据。downgrade 直接 DROP TABLE：
旧镜像（756d744）完全不读它，保留表对旧代码无害；删除后旧镜像照常运行，新镜像若
回滚到本迁移之前也不再有缓存层。需要时重新 upgrade 建表并预置 version=0。

幂等：_has_table 守卫建表（兼容 create_all 已建目标态与 MySQL DDL 部分成功）；
预置行按「行不存在才插入」守卫，重复 upgrade 不产生重复命名空间行。
字符集与全库统一口径一致（utf8mb4 / utf8mb4_general_ci，与
app/constants/db_charset.py 同步；迁移自包含，不 import app 代码）。
"""

from alembic import op
import sqlalchemy as sa


revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

TABLE = "app_cache_version"
NAMESPACE_COLUMN = "namespace"
DEFAULT_NAMESPACE = "product_summary"
# 与 app/constants/db_charset.py 保持同步（迁移文件自包含，禁止 import app 代码）。
CHARSET = "utf8mb4"
COLLATE = "utf8mb4_general_ci"

# 轻量表定义仅供本迁移 DML 使用；DDL 以 op.create_table 为准。
_VERSION_TABLE = sa.table(
    TABLE,
    sa.column("namespace", sa.String(64)),
    sa.column("version", sa.BigInteger()),
    sa.column("updated_at", sa.DateTime()),
)


def _has_table(bind) -> bool:
    return sa.inspect(bind).has_table(TABLE)


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_table(bind):
        op.create_table(
            TABLE,
            sa.Column("namespace", sa.String(length=64), primary_key=True),
            sa.Column(
                "version",
                sa.BigInteger(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(),
                server_default=sa.func.now(),
                nullable=True,
            ),
            mysql_charset=CHARSET,
            mysql_collate=COLLATE,
        )

    # 预置 product_summary=0：生产由本迁移种子；测试 create_all 路径不种子，
    # 版本服务的 bump_version 对缺行另有 INSERT 兜底。
    existing = bind.execute(
        sa.select(_VERSION_TABLE.c.namespace).where(
            _VERSION_TABLE.c.namespace == DEFAULT_NAMESPACE
        )
    ).first()
    if existing is None:
        bind.execute(
            sa.insert(_VERSION_TABLE).values(
                namespace=DEFAULT_NAMESPACE,
                version=0,
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    # 无损 drop 且幂等：表已不在（含 MySQL DDL 部分成功后的重跑）时直接返回。
    if not _has_table(bind):
        return
    op.drop_table(TABLE)
