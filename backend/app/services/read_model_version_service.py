"""读模型缓存版本表的读写入口（#1077 产品列表收益排序缓存）。

职责边界：

- :func:`get_version` 是**只读**主键 SELECT，供 GET 路径在 RR + READ ONLY 事务内
  调用；行缺失时返回 ``0``（例如尚未执行 0033 种子的 create_all 测试库），不写库。
- :func:`bump_version` 只被**写路径**在业务事务内调用：一条原子
  ``UPDATE ... SET version = version + 1``，缺行时在同一事务内 INSERT 兜底。
- 本模块**绝不 commit/rollback**：版本推进必须与业务写入（价格 upsert、产品
  CRUD）在同一事务内原子提交，提交权归 router / 后台 job 的调用方。
- 不 import fastapi/starlette，不抛 HTTP 异常（service 分层守卫）。

为什么独立成模块：缓存编排（product_summary_cache）与价格/产品写服务都要引用
版本读写；放在独立、无服务层依赖的小模块里，可避免
``market_data_service → product_summary_cache → market_data_service`` 的循环导入。
"""

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.app_cache_version import AppCacheVersion

#: 产品列表收益排序摘要缓存的命名空间（本期唯一消费方）。
SUMMARY_VERSION_NAMESPACE = "product_summary"


def get_version(db: Session, namespace: str = SUMMARY_VERSION_NAMESPACE) -> int:
    """读取命名空间当前版本号；行不存在返回 0。只读，不产生任何写操作。"""
    row = db.execute(
        select(AppCacheVersion.version).where(
            AppCacheVersion.namespace == namespace
        )
    ).first()
    return 0 if row is None else int(row[0])


def bump_version(db: Session, namespace: str = SUMMARY_VERSION_NAMESPACE) -> None:
    """在当前业务事务内把命名空间版本 +1（缺行则 INSERT version=1 兜底）。

    原子递增由数据库完成（``version = version + 1``），不做读-改-写，避免并发
    丢失更新。函数只执行 SQL/flush，**不提交**：调用方的事务提交后，新版本才与
    本批业务数据一起对其他会话可见，从而保证「新版本号 + 新数据」原子落盘。
    """
    result = db.execute(
        update(AppCacheVersion)
        .where(AppCacheVersion.namespace == namespace)
        .values(version=AppCacheVersion.version + 1)
    )
    if result.rowcount and result.rowcount > 0:
        return

    # 缺行兜底：生产由 Alembic 0033 预置 product_summary=0；此分支主要服务
    # create_all 建表但不跑迁移种子的测试/新环境。并发首个写者可能撞主键，
    # 捕获后退化为再执行一次原子 UPDATE（MySQL/SQLite 约束错误不毒化当前事务）。
    try:
        db.execute(
            insert(AppCacheVersion).values(namespace=namespace, version=1)
        )
    except IntegrityError:
        db.execute(
            update(AppCacheVersion)
            .where(AppCacheVersion.namespace == namespace)
            .values(version=AppCacheVersion.version + 1)
        )
