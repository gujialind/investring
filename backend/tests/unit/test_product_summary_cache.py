"""#1077：产品摘要进程内缓存的纯单元测试（不需要数据库/HTTP）。

覆盖 spec §8.1-A：键维度区分、hit/miss、deepcopy 隔离、可注入时钟的 TTL、
OrderedDict LRU、开关旁路、16/32 线程同键 single-flight、异常不缓存且释放
inflight、stats 与 clear 语义、进程单例 provider。
"""

import threading
from datetime import date
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.constants.return_periods import HOLDING_RETURN_KEYS
from app.services import product_summary_cache as psc
from app.services.product_summary_cache import (
    HOLDING_SCHEMA_VERSION,
    HOLDING_SUMMARY_NAMESPACE,
    SCHEMA_VERSION,
    ProductSummaryCache,
    _fresh_stats,
    build_product_set_key,
    build_summary_cache_key,
    get_cached_holding_summaries,
    get_cached_product_summaries,
    get_holding_summary_cache,
    get_summary_cache,
    reset_holding_summary_cache,
    reset_summary_cache,
)


def _product(code="000001.OF", market="CN_OTC"):
    return SimpleNamespace(code=code, market=market)


def _bundle(value=1.0):
    return {
        ("000001.OF", "CN_OTC"): {
            "latest_value": value,
            "latest_value_date": date(2026, 12, 1),
            "interval_returns": {"y1": value},
            "return_reasons": {"y1": None},
        }
    }


# --------------------------------------------------------------------------- 键


class TestCacheKey:
    def test_product_set_normalized_sorted_and_scalar_only(self):
        products_a = [_product("B", "M2"), _product("A", "M1"), _product("A", "M0")]
        products_b = [_product("A", "M0"), _product("A", "M1"), _product("B", "M2")]
        assert build_product_set_key(products_a) == (
            ("A", "M0"), ("A", "M1"), ("B", "M2"),
        )
        # 不同 ORM 返回顺序 → 同键。
        assert build_product_set_key(products_a) == build_product_set_key(products_b)

    def test_key_distinguishes_set_version_and_schema(self):
        base_products = [_product("A", "M"), _product("B", "M")]
        key_v1 = build_summary_cache_key(1, base_products)
        key_v1_reordered = build_summary_cache_key(1, list(reversed(base_products)))
        assert key_v1 == key_v1_reordered
        assert key_v1[0] == "product_summary"
        assert key_v1[1] == SCHEMA_VERSION
        assert key_v1[2] == 1

        # 任一 (code, market) 不同 → 不同键。
        assert build_summary_cache_key(1, [_product("A", "M"), _product("C", "M")]) != key_v1
        # 版本不同 → 不同键（失效主机制）。
        assert build_summary_cache_key(2, base_products) != key_v1
        # schema 版本不同 → 不同键（结构变更隔离）。
        assert build_summary_cache_key(1, base_products, schema_version=2) != key_v1

    def test_empty_product_set_is_stable_key(self):
        assert build_summary_cache_key(0, []) == build_summary_cache_key(0, [])
        assert build_summary_cache_key(0, [])[3] == ()


# --------------------------------------------------------------------- hit/miss


class TestHitMissAndDeepcopy:
    def test_first_load_miss_second_hit(self):
        cache = ProductSummaryCache(ttl_seconds=100, max_entries=10)
        calls = []

        def loader():
            calls.append(1)
            return _bundle()

        key = build_summary_cache_key(0, [_product()])
        first = cache.get_or_load(key, loader)
        second = cache.get_or_load(key, loader)

        assert len(calls) == 1
        assert first == second == _bundle()
        stats = cache.stats
        assert stats["misses"] == 1
        assert stats["hits"] == 1
        assert stats["load_count"] == 1
        assert stats["load_errors"] == 0
        assert stats["load_seconds_total"] >= 0.0

    def test_returned_value_is_deepcopy_isolated(self):
        cache = ProductSummaryCache(ttl_seconds=100)
        key = build_summary_cache_key(0, [_product()])
        cache.get_or_load(key, _bundle)

        mutated = cache.get_or_load(key, lambda: pytest.fail("should hit"))
        mutated[("000001.OF", "CN_OTC")]["interval_returns"]["y1"] = 999.0
        mutated[("000001.OF", "CN_OTC")]["latest_value_date"] = date(2020, 1, 1)

        again = cache.get_or_load(key, lambda: pytest.fail("should hit"))
        assert again[("000001.OF", "CN_OTC")]["interval_returns"]["y1"] == 1.0
        assert again[("000001.OF", "CN_OTC")]["latest_value_date"] == date(2026, 12, 1)

    def test_loader_returned_nested_object_identity_not_handed_out(self):
        # 首次返回也必须是深拷贝：调用方改返回值不污染缓存内部对象。
        cache = ProductSummaryCache(ttl_seconds=100)
        key = build_summary_cache_key(0, [_product()])
        first = cache.get_or_load(key, _bundle)
        first[("000001.OF", "CN_OTC")]["interval_returns"]["y1"] = -1
        second = cache.get_or_load(key, lambda: pytest.fail("should hit"))
        assert second[("000001.OF", "CN_OTC")]["interval_returns"]["y1"] == 1.0


# -------------------------------------------------------------------------- TTL


class TestTtl:
    def test_expiry_with_injectable_clock(self):
        current = [1000.0]
        cache = ProductSummaryCache(
            ttl_seconds=10.0, max_entries=10, time_func=lambda: current[0]
        )
        calls = []

        def loader():
            calls.append(current[0])
            return _bundle(value=float(len(calls)))

        key = build_summary_cache_key(0, [_product()])
        assert cache.get_or_load(key, loader)[("000001.OF", "CN_OTC")]["latest_value"] == 1.0

        current[0] = 1009.0  # 未到期（expires_at=1010，严格 > now）
        assert cache.get_or_load(key, loader)[("000001.OF", "CN_OTC")]["latest_value"] == 1.0
        assert len(calls) == 1

        current[0] = 1010.0  # 到期边界：<= 即过期，重算
        assert cache.get_or_load(key, loader)[("000001.OF", "CN_OTC")]["latest_value"] == 2.0
        assert len(calls) == 2

    def test_ttl_zero_means_never_retain(self):
        cache = ProductSummaryCache(ttl_seconds=0)
        calls = []
        key = build_summary_cache_key(0, [_product()])

        def loader():
            calls.append(1)
            return _bundle()

        cache.get_or_load(key, loader)
        cache.get_or_load(key, loader)
        assert len(calls) == 2
        assert cache.stats["hits"] == 0
        assert len(cache._store) == 0


# -------------------------------------------------------------------------- LRU


class TestLru:
    def test_lru_evicts_least_recently_used_and_counts(self):
        cache = ProductSummaryCache(ttl_seconds=1000, max_entries=2)

        def key_for(code):
            return build_summary_cache_key(0, [_product(code, "M")])

        cache.get_or_load(key_for("A"), lambda: {"A": 1})
        cache.get_or_load(key_for("B"), lambda: {"B": 2})
        # 访问 A，使 B 成为最久未用。
        assert cache.get_or_load(key_for("A"), lambda: pytest.fail("hit")) == {"A": 1}
        # 插入 C → 淘汰 B（访问 A 后 B 在 LRU 头部）。
        cache.get_or_load(key_for("C"), lambda: {"C": 3})
        assert cache.stats["evictions"] == 1

        # B 已被淘汰 → 重新加载一次；A/C 在淘汰 B 后的 [A, C] 中仍命中。
        cache.get_or_load(key_for("A"), lambda: pytest.fail("A still cached"))
        cache.get_or_load(key_for("C"), lambda: pytest.fail("C still cached"))
        reloaded = []
        cache.get_or_load(key_for("B"), lambda: (reloaded.append(1), {"B": 2})[1])
        assert reloaded == [1]
        # 重插 B 使条目再次超过 2 → 这一轮淘汰最久未访问的 A，evictions 累计 2；
        # 剩余键顺序 [C, B]（LRU 头部在前）。
        assert cache.stats["evictions"] == 2
        assert [k[3][0][0] for k in cache._store.keys()] == ["C", "B"]

    def test_clear_resets_entries_and_stats(self):
        cache = ProductSummaryCache(ttl_seconds=100, max_entries=10)
        key = build_summary_cache_key(0, [_product()])
        cache.get_or_load(key, _bundle)
        assert cache.stats["misses"] == 1
        cache.clear()
        assert cache.stats == {
            "hits": 0,
            "misses": 0,
            "evictions": 0,
            "load_errors": 0,
            "load_count": 0,
            "load_seconds_total": 0.0,
            "load_seconds_max": 0.0,
        }
        assert len(cache._store) == 0
        assert cache._inflight_locks == {}


# ------------------------------------------------------------- single-flight/异常


class TestSingleFlightAndErrors:
    @pytest.mark.parametrize("n_threads", [16, 32])
    def test_same_key_loader_runs_once_under_contention(self, n_threads):
        cache = ProductSummaryCache(ttl_seconds=100, max_entries=10)
        key = build_summary_cache_key(3, [_product()])
        barrier = threading.Barrier(n_threads)
        counter = {"loads": 0}
        counter_lock = threading.Lock()
        results = []
        results_lock = threading.Lock()

        def loader():
            with counter_lock:
                counter["loads"] += 1
            # 放大竞态窗口：确保所有线程都已堵在键锁/双检路径上。
            import time as _time

            _time.sleep(0.05)
            return _bundle()

        def worker():
            barrier.wait()
            value = cache.get_or_load(key, loader)
            with results_lock:
                results.append(value)

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
            assert not t.is_alive(), "single-flight 等待线程不得挂死"

        assert counter["loads"] == 1
        assert len(results) == n_threads
        assert all(r == _bundle() for r in results)
        assert cache.stats["misses"] == 1
        assert cache.stats["hits"] == n_threads - 1

    def test_different_keys_load_independently(self):
        cache = ProductSummaryCache(ttl_seconds=100, max_entries=100)
        n = 8
        barrier = threading.Barrier(n)
        calls = []
        calls_lock = threading.Lock()

        def worker(i):
            barrier.wait()
            key = build_summary_cache_key(0, [_product(f"C{i}", "M")])

            def loader():
                with calls_lock:
                    calls.append(i)
                return {f"C{i}": i}

            assert cache.get_or_load(key, loader) == {f"C{i}": i}

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
            assert not t.is_alive()
        assert sorted(calls) == list(range(n))

    def test_loader_exception_propagates_not_cached_and_releases_inflight(self):
        cache = ProductSummaryCache(ttl_seconds=100)
        key = build_summary_cache_key(0, [_product()])

        def bad_loader():
            raise ValueError("boom")

        with pytest.raises(ValueError, match="boom"):
            cache.get_or_load(key, bad_loader)

        assert cache.stats["load_errors"] == 1
        assert cache.stats["misses"] == 1
        assert len(cache._store) == 0
        assert cache._inflight_locks == {}, "异常路径必须释放 inflight 注册表"

        # 后续调用可再次进入 loader 并成功（不被失败状态卡死）。
        assert cache.get_or_load(key, _bundle) == _bundle()
        assert cache.stats["load_errors"] == 1
        assert cache.stats["misses"] == 2

    def test_concurrent_failing_loaders_do_not_deadlock(self):
        n_threads = 16
        cache = ProductSummaryCache(ttl_seconds=100)
        key = build_summary_cache_key(0, [_product()])
        barrier = threading.Barrier(n_threads)
        errors = []
        errors_lock = threading.Lock()

        def worker():
            barrier.wait()
            try:
                cache.get_or_load(key, lambda: (_ for _ in ()).throw(RuntimeError("x")))
            except RuntimeError:
                with errors_lock:
                    errors.append(1)

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
            assert not t.is_alive()
        assert len(errors) == n_threads
        assert cache._inflight_locks == {}


# --------------------------------------------------------------------- 编排入口


class TestWrapperSwitchAndInjection:
    @pytest.fixture(autouse=True)
    def _isolated_singleton(self):
        reset_summary_cache()
        yield
        reset_summary_cache()

    def test_disabled_mode_bypasses_everything(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_enabled", False)

        cache = ProductSummaryCache()
        calls = []

        def loader(db, products):
            # 证明 db 被原样透传；关闭模式下允许 db=None（绝不读版本表）。
            calls.append((db, list(products)))
            return {"ok": True}

        products = [_product()]
        first = get_cached_product_summaries(
            None, products, cache=cache, loader=loader
        )
        second = get_cached_product_summaries(
            None, products, cache=cache, loader=loader
        )
        assert first == second == {"ok": True}
        assert len(calls) == 2  # 每次直调 loader，无缓存
        assert calls[0][0] is None and calls[0][1] == products
        assert cache.stats == _fresh_stats()  # 完全不碰缓存对象

    def test_enabled_mode_reads_version_builds_key_and_caches(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_enabled", True)
        versions = iter([7, 7])
        monkeypatch.setattr(psc, "get_version", lambda db: next(versions))

        cache = ProductSummaryCache()
        calls = []

        def loader(db, products):
            calls.append((db, tuple(sorted((p.code, p.market) for p in products))))
            return _bundle()

        products = [_product()]
        db = object()
        first = get_cached_product_summaries(db, products, cache=cache, loader=loader)
        second = get_cached_product_summaries(db, products, cache=cache, loader=loader)
        assert first == second == _bundle()
        assert len(calls) == 1
        # 版本号确实来自版本服务且进入键（miss 一次、hit 一次）。
        assert cache.stats["misses"] == 1
        assert cache.stats["hits"] == 1

    def test_singleton_provider_reuses_and_reset_rebuilds(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_ttl_seconds", 12)
        monkeypatch.setattr(settings, "product_summary_cache_max_entries", 34)
        reset_summary_cache()

        first = get_summary_cache()
        second = get_summary_cache()
        assert first is second
        assert first._ttl_seconds == 12
        assert first._max_entries == 34

        reset_summary_cache()
        third = get_summary_cache()
        assert third is not first
        reset_summary_cache()


# ---------------------------------------------------------------------------
# #1169 持仓按产品编排入口
# ---------------------------------------------------------------------------


class TestHoldingWrapper:
    @pytest.fixture(autouse=True)
    def _isolated_singletons(self):
        reset_summary_cache()
        reset_holding_summary_cache()
        yield
        reset_summary_cache()
        reset_holding_summary_cache()

    def test_disabled_mode_bypasses_everything(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_enabled", False)

        cache = ProductSummaryCache()
        calls = []

        def loader(db, products):
            calls.append((db, list(products)))
            return {"ok": True}

        products = [_product()]
        first = get_cached_holding_summaries(None, products, cache=cache, loader=loader)
        second = get_cached_holding_summaries(None, products, cache=cache, loader=loader)
        assert first == second == {"ok": True}
        assert len(calls) == 2
        assert calls[0][0] is None and calls[0][1] == products
        assert cache.stats == _fresh_stats()

    def test_enabled_mode_key_namespace_schema_and_version_reuse(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_enabled", True)
        versions = iter([7, 7])
        monkeypatch.setattr(psc, "get_version", lambda db: next(versions))

        cache = ProductSummaryCache()
        calls = []

        def loader(db, products):
            calls.append(1)
            return _bundle()

        products = [_product()]
        db = object()
        first = get_cached_holding_summaries(db, products, cache=cache, loader=loader)
        second = get_cached_holding_summaries(db, products, cache=cache, loader=loader)
        assert first == second == _bundle()
        assert len(calls) == 1
        assert cache.stats["misses"] == 1
        assert cache.stats["hits"] == 1
        key = next(iter(cache._store))
        assert key[0] == HOLDING_SUMMARY_NAMESPACE == "holding_summary"
        assert key[1] == HOLDING_SCHEMA_VERSION
        assert key[2] == 7  # data_version 复用 product_summary 计数

    def test_holding_and_product_entries_isolated_in_shared_cache(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_enabled", True)
        monkeypatch.setattr(psc, "get_version", lambda db: 3)

        shared = ProductSummaryCache()
        products = [_product()]
        db = object()
        holding_loads = []
        product_loads = []

        def holding_loader(db, products):
            holding_loads.append(1)
            return _bundle(value=2.0)

        def product_loader(db, products):
            product_loads.append(1)
            return _bundle(value=1.0)

        h1 = get_cached_holding_summaries(db, products, cache=shared, loader=holding_loader)
        p1 = get_cached_product_summaries(db, products, cache=shared, loader=product_loader)
        assert len(holding_loads) == 1 and len(product_loads) == 1
        assert h1 != p1  # 同集合同版本，不同 namespace → 两条目
        assert len(shared._store) == 2

        get_cached_holding_summaries(db, products, cache=shared, loader=holding_loader)
        get_cached_product_summaries(db, products, cache=shared, loader=product_loader)
        assert len(holding_loads) == 1 and len(product_loads) == 1
        assert shared.stats["hits"] == 2

    def test_default_loader_fixes_holding_shape(self, monkeypatch):
        from app.services import market_data_service as mds

        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_enabled", False)
        captured = {}

        def spy(session, products, **kwargs):
            captured.update(kwargs)
            captured["products"] = list(products)
            return {}

        monkeypatch.setattr(mds, "get_product_market_summaries_aggregated", spy)
        products = [_product()]
        assert get_cached_holding_summaries(None, products) == {}
        assert captured["fields"] == HOLDING_RETURN_KEYS
        assert captured["clip_ytd_to_first"] is True
        assert captured["include_daily_change"] is True
        assert captured["products"] == products

    def test_singleton_provider_reuses_and_reset_rebuilds(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "product_summary_cache_ttl_seconds", 21)
        monkeypatch.setattr(settings, "product_summary_cache_max_entries", 43)
        reset_holding_summary_cache()

        first = get_holding_summary_cache()
        second = get_holding_summary_cache()
        assert first is second
        assert first is not get_summary_cache()  # 与产品列表单例各自独立 LRU
        assert first._ttl_seconds == 21
        assert first._max_entries == 43

        reset_holding_summary_cache()
        third = get_holding_summary_cache()
        assert third is not first
        reset_holding_summary_cache()
