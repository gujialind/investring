from sqlalchemy import BigInteger, Column, DateTime, String, func

from app.models.base import Base


class AppCacheVersion(Base):
    """读模型缓存的共享数据版本（#1077 产品列表收益排序缓存）。

    每个 namespace 一行单调递增版本号；进程内缓存以
    ``(namespace, schema_version, version, 产品集合)`` 为键，写路径在同一事务内
    推进版本，使多 worker / 多进程的本地缓存自动失效（不依赖跨进程消息）。
    本表只做缓存协调，不是业务权威数据；``updated_at`` 仅用于排查，不参与判据。
    """

    __tablename__ = "app_cache_version"

    # 缓存命名空间（本期仅 product_summary）；String(64) 与迁移 0033 对齐。
    namespace = Column(String(64), primary_key=True)
    # 单调版本号：BigInteger 避免长期高频推进溢出；server_default 保证裸 INSERT 安全。
    version = Column(BigInteger, nullable=False, server_default="0", default=0)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
