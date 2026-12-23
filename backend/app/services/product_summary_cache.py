"""产品收益摘要的进程内结果缓存（#1077 产品列表 / #1169 持仓按产品）。

缓存对象是 ``market_data_service.get_product_market_summaries_aggregated`` 返回的
**整包纯 dict 摘要**（含全部收益窗口），而不是 ORM 实例或 HTTP 响应：排序方向、
return_period 选择、page/page_size 切片、include_metrics 裁剪全部是命中之后的下游
Python 操作，因此同一产品集合的任意排序/翻页/窗口/指标开关共享同一条目。

两个消费方共用本模块的 LRU/TTL/single-flight 基础设施与 ``app_cache_version``
版本协调，但条目空间隔离（#1169）：

- 产品列表三窗整包：``namespace="product_summary"``、``SCHEMA_VERSION``；
- 持仓按产品五档整包（m1/m3/y1/y3/ytd + ytd clip + 日涨跌）：
  ``namespace="holding_summary"``、``HOLDING_SCHEMA_VERSION``，独立 LRU 单例；
  ``data_version`` 复用 ``product_summary`` 计数——价格/产品写路径已 bump，
  持仓摘要依赖同一份行情数据，无需新迁移或新埋点。

一致性模型（方案决策与 L2 评审留痕见 issue #1077 / PR #1149、issue #1169；业务口径
落点见 ``docs/rules/rule-product.md`` 的 #1077「列表行情与收益」缓存段）：

- 键 = ``(namespace, SCHEMA_VERSION, data_version, 排序后的 (code, market) 集合)``；
- ``data_version`` 来自共享表 ``app_cache_version``，写路径在业务事务内 bump，
  多 worker 各自的进程内缓存靠新版本键自然失效，无需 Redis/消息投递；
- TTL（默认 300s）是未知写入路径/DBA 直改/漏埋点的脏读上限兜底；
- LRU（默认 128 条/worker）给内存硬上限；
- 同键 single-flight 防版本推进瞬间的击穿，全局锁只护元数据，**不持锁执行 loader
  的 DB 查询**；
- 命中返回 ``copy.deepcopy``，调用方误改嵌套 dict 不污染缓存；
- loader 异常不缓存、原样抛出，并释放 inflight 状态。

本模块只用标准库 + SQLAlchemy Session 类型；不 import fastapi/starlette、不
commit/rollback（service 分层守卫）。
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from app.config import get_settings
from app.constants.return_periods import HOLDING_RETURN_KEYS
from app.services.read_model_version_service import (
    SUMMARY_VERSION_NAMESPACE,
    get_version,
)

logger = logging.getLogger(__name__)

#: 摘要结构/口径或缓存装配发生不兼容变化时 +1；发布后旧条目自动不可达。
SCHEMA_VERSION = 1

# 键类型：(命名空间, schema 版本, 数据版本, 排序规范化的产品集合)
ProductSetKey = Tuple[Tuple[str, str], ...]
CacheKey = Tuple[str, int, int, ProductSetKey]
SummaryBundle = Dict[Tuple[str, str], dict]

#: 缓存未命中哨兵（None 是合法缓存值的可能性在此不存在，但用哨兵语义更明确）。
_MISS = object()


def build_product_set_key(products: Sequence[Any]) -> ProductSetKey:
    """把传入聚合函数的全部产品规范化为有序 ``(code, market)`` 元组。

    只取两个标量、不持有 ORM 实例；排序保证不同 ORM 返回顺序/不同筛选写法只要最终
    产品集合相同就得到同一键。
    """
    return tuple(sorted((product.code, product.market) for product in products))


def build_summary_cache_key(
    version: int,
    products: Sequence[Any],
    *,
    schema_version: int = SCHEMA_VERSION,
    namespace: str = SUMMARY_VERSION_NAMESPACE,
) -> CacheKey:
    """构造逻辑缓存键（见模块 docstring 的四元组定义）。"""
    return (
        namespace,
        schema_version,
        int(version),
        build_product_set_key(products),
    )


def _fresh_stats() -> Dict[str, float]:
    """计数器初值；load_seconds_* 为 loader 实际耗时（perf_counter，秒）。"""
    return {
        "hits": 0,
        "misses": 0,
        "evictions": 0,
        "load_errors": 0,
        "load_count": 0,
        "load_seconds_total": 0.0,
        "load_seconds_max": 0.0,
    }


class ProductSummaryCache:
    """OrderedDict + 单把元数据锁 + 每键 single-flight 锁的进程内 LRU/TTL 缓存。

    线程模型：

    - ``_meta_lock`` 只保护 OrderedDict、键锁注册表与 stats，临界区内**绝不**调用
      loader（DB 查询可能耗时秒级，持锁会把所有键的请求串行化）；
    - 每个键一把 ``threading.Lock`` 做 single-flight：并发同键 miss 时只有一个
      线程执行 loader，其余在键锁上等待后 double-check 缓存；不同键互不阻塞；
    - TTL 时钟可注入（测试传 fake clock），生产用 ``time.monotonic``，不受系统
      时间回拨影响。
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 300.0,
        max_entries: int = 128,
        time_func: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = time_func
        # key -> (expires_at_monotonic, data)
        self._store: "OrderedDict[CacheKey, Tuple[float, SummaryBundle]]" = OrderedDict()
        # key -> 每键 single-flight 锁（注册表本身受 _meta_lock 保护）
        self._inflight_locks: Dict[CacheKey, threading.Lock] = {}
        self._meta_lock = threading.Lock()
        self._stats = _fresh_stats()

    # ------------------------------------------------------------------ 统计

    @property
    def stats(self) -> Dict[str, float]:
        """返回统计计数的深拷贝快照，避免调用方改写内部计数器。"""
        with self._meta_lock:
            return copy.deepcopy(self._stats)

    def clear(self) -> None:
        """清空全部条目、inflight 注册表与统计（进程单例 reset / 测试隔离用）。"""
        with self._meta_lock:
            self._store.clear()
            self._inflight_locks.clear()
            self._stats = _fresh_stats()

    # ------------------------------------------------------------------ 内部

    def _read_cache(self, key: CacheKey):
        """命中返回深拷贝；未命中/过期返回 ``_MISS`` 并顺手淘汰过期条目。"""
        now = self._clock()
        with self._meta_lock:
            entry = self._store.get(key)
            if entry is None:
                return _MISS
            expires_at, data = entry
            if expires_at <= now:
                # TTL 到期：惰性删除。版本变化的旧键不会再被访问，由 LRU 自然回收。
                self._store.pop(key, None)
                return _MISS
            self._store.move_to_end(key)
            self._stats["hits"] += 1
            return copy.deepcopy(data)

    def _store_entry(self, key: CacheKey, data: SummaryBundle) -> None:
        # ttl<=0 明确为「立即过期/不保留」语义：每次调用都重算（仍受版本键保护）。
        # max_entries<=0 同理退化为不缓存，便于测试与应急配置。
        if self._ttl_seconds <= 0 or self._max_entries <= 0:
            return
        expires_at = self._clock() + self._ttl_seconds
        with self._meta_lock:
            self._store[key] = (expires_at, data)
            self._store.move_to_end(key)
            while len(self._store) > self._max_entries:
                # popitem(last=False) 淘汰最久未访问（LRU 头部）。
                self._store.popitem(last=False)
                self._stats["evictions"] += 1

    def _run_loader(self, loader: Callable[[], SummaryBundle]) -> SummaryBundle:
        started = time.perf_counter()
        try:
            return loader()
        except Exception:
            # 异常不缓存半成品；计数后原样抛出（不吞异常、不转 HTTP 异常）。
            with self._meta_lock:
                self._stats["load_errors"] += 1
            raise
        finally:
            elapsed = time.perf_counter() - started
            with self._meta_lock:
                self._stats["load_count"] += 1
                self._stats["load_seconds_total"] += elapsed
                if elapsed > self._stats["load_seconds_max"]:
                    self._stats["load_seconds_max"] = elapsed

    # ------------------------------------------------------------------ 入口

    def get_or_load(
        self,
        key: CacheKey,
        loader: Callable[[], SummaryBundle],
    ) -> SummaryBundle:
        """按键取缓存；miss 时在同键 single-flight 锁内调用 ``loader()``。

        返回值始终是缓存数据的深拷贝（loader 首次产出时也不直接交内部对象），
        调用方对结果的任何修改都不会污染后续命中。
        """
        cached = self._read_cache(key)
        if cached is not _MISS:
            return cached

        with self._meta_lock:
            key_lock = self._inflight_locks.get(key)
            if key_lock is None:
                key_lock = threading.Lock()
                self._inflight_locks[key] = key_lock

        with key_lock:
            # double-check：等锁期间 leader 可能已完成加载并写入。
            cached = self._read_cache(key)
            if cached is not _MISS:
                return cached

            with self._meta_lock:
                self._stats["misses"] += 1

            try:
                data = self._run_loader(loader)
                self._store_entry(key, data)
                # 与命中路径一致返回深拷贝，保证「首次加载」和「后续命中」隔离语义相同。
                return copy.deepcopy(data)
            finally:
                # 必须在写入缓存之后再摘除注册表：否则新到者可能拿到一把新键锁、在
                # store 完成前 double-check 失败而并发重算。成功后等待者 double-check
                # 命中；异常时不写缓存，等待者 double-check 仍 miss，自行重试。
                with self._meta_lock:
                    self._inflight_locks.pop(key, None)


# ---------------------------------------------------------------------------
# 进程级单例（uvicorn 每个 worker 进程一份；多 worker 正确性靠共享版本表）
# ---------------------------------------------------------------------------

_default_cache: Optional[ProductSummaryCache] = None
_provider_lock = threading.Lock()


def get_summary_cache() -> ProductSummaryCache:
    """获取按当前 settings 构造的进程单例（首次调用时懒构造）。"""
    global _default_cache
    if _default_cache is None:
        with _provider_lock:
            if _default_cache is None:
                settings = get_settings()
                _default_cache = ProductSummaryCache(
                    ttl_seconds=settings.product_summary_cache_ttl_seconds,
                    max_entries=settings.product_summary_cache_max_entries,
                )
    return _default_cache


def reset_summary_cache() -> None:
    """清空并摘除进程单例（测试隔离 / 配置变更后重建用；运行期配置不改不热更）。"""
    global _default_cache
    with _provider_lock:
        if _default_cache is not None:
            _default_cache.clear()
        _default_cache = None


def get_cached_product_summaries(
    db,
    products: Sequence[Any],
    *,
    cache: Optional[ProductSummaryCache] = None,
    loader: Optional[Callable[..., SummaryBundle]] = None,
) -> SummaryBundle:
    """产品列表收益排序路径的缓存编排入口（替代直接调用聚合函数）。

    - ``product_summary_cache_enabled=False``（应急开关/测试默认）：**完全旁路**——
      不读版本表、不查缓存、不 deepcopy，直接调用聚合 loader，行为与缓存上线前一致；
    - 开启时：先在当前只读事务内读版本号 → 构造集合键 → 缓存 get_or_load。
    - ``cache`` / ``loader`` 仅测试注入；生产走进程单例与默认聚合函数。
    """
    settings = get_settings()

    def _default_loader(session, product_sequence):
        # 函数内局部 import：①避免 product_service ↔ market_data_service ↔ 本模块的
        # 循环导入；②测试 monkeypatch market_data_service 的聚合函数属性时此处能
        # 取到替换值（既有故障注入测试依赖该 patch 点）。
        from app.services.market_data_service import (
            get_product_market_summaries_aggregated,
        )

        return get_product_market_summaries_aggregated(session, product_sequence)

    active_loader = loader if loader is not None else _default_loader

    if not settings.product_summary_cache_enabled:
        # 应急旁路：保持与 756d744 逐字一致的调用栈/SQL/事务，不依赖 app_cache_version
        # 表存在（回滚安全性：即使 0033 已 downgrade，关闭开关后仍正常）。
        return active_loader(db, products)

    active_cache = cache if cache is not None else get_summary_cache()
    # 版本读与产品/count 查询、（未命中时）聚合 SQL 同处请求的 RR 只读事务快照。
    version = get_version(db)
    key = build_summary_cache_key(version, products)
    return active_cache.get_or_load(key, lambda: active_loader(db, products))


# ---------------------------------------------------------------------------
# #1169 持仓按产品五档摘要：独立条目空间 + 独立 LRU 单例，版本计数复用 product_summary
# ---------------------------------------------------------------------------

#: 持仓摘要缓存命名空间：内容形状（五档 + clip + 日涨跌）与产品列表三窗整包不同，
#: 条目互不可达；data_version 仍读 product_summary 行（写路径已 bump）。
HOLDING_SUMMARY_NAMESPACE = "holding_summary"

#: 持仓摘要结构/口径或缓存装配发生不兼容变化时 +1（与产品列表 SCHEMA_VERSION 独立）。
HOLDING_SCHEMA_VERSION = 1

_default_holding_cache: Optional[ProductSummaryCache] = None
_holding_provider_lock = threading.Lock()


def get_holding_summary_cache() -> ProductSummaryCache:
    """持仓摘要进程单例（与产品列表单例各自独立 LRU，互不挤占；配置旋钮共用）。"""
    global _default_holding_cache
    if _default_holding_cache is None:
        with _holding_provider_lock:
            if _default_holding_cache is None:
                settings = get_settings()
                _default_holding_cache = ProductSummaryCache(
                    ttl_seconds=settings.product_summary_cache_ttl_seconds,
                    max_entries=settings.product_summary_cache_max_entries,
                )
    return _default_holding_cache


def reset_holding_summary_cache() -> None:
    """清空并摘除持仓摘要进程单例（测试隔离 / 配置变更后重建用）。"""
    global _default_holding_cache
    with _holding_provider_lock:
        if _default_holding_cache is not None:
            _default_holding_cache.clear()
        _default_holding_cache = None


def get_cached_holding_summaries(
    db,
    products: Sequence[Any],
    *,
    cache: Optional[ProductSummaryCache] = None,
    loader: Optional[Callable[..., SummaryBundle]] = None,
) -> SummaryBundle:
    """持仓按产品读侧的缓存编排入口（#1169，替代旧全历史摘要直调）。

    形状固定为五档 + ytd clip + 日涨跌（``HOLDING_RETURN_KEYS``），与旧
    ``get_product_market_summaries(fields=HOLDING_RETURN_KEYS,
    clip_ytd_to_first=True, include_daily_change=True)`` 逐字段等价。
    开关/TTL/LRU/single-flight/版本协调与产品列表共用基础设施；
    ``product_summary_cache_enabled=False`` 时完全旁路（不读版本表、不缓存）。
    ``cache`` / ``loader`` 仅测试注入。
    """
    settings = get_settings()

    def _default_loader(session, product_sequence):
        # 函数内局部 import：避免模块环依赖，并保留测试 monkeypatch 聚合函数的替换点。
        from app.services.market_data_service import (
            get_product_market_summaries_aggregated,
        )

        return get_product_market_summaries_aggregated(
            session,
            product_sequence,
            fields=HOLDING_RETURN_KEYS,
            clip_ytd_to_first=True,
            include_daily_change=True,
        )

    active_loader = loader if loader is not None else _default_loader

    if not settings.product_summary_cache_enabled:
        return active_loader(db, products)

    active_cache = cache if cache is not None else get_holding_summary_cache()
    # 版本读与持仓聚合 SQL 同处请求的 RR 只读事务快照（路由已接线，#1169）。
    version = get_version(db)
    key = build_summary_cache_key(
        version,
        products,
        schema_version=HOLDING_SCHEMA_VERSION,
        namespace=HOLDING_SUMMARY_NAMESPACE,
    )
    return active_cache.get_or_load(key, lambda: active_loader(db, products))
