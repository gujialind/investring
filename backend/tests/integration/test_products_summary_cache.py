"""#1077：GET /api/products 收益排序摘要缓存的集成测试（spec §8.1-B）。

覆盖：
- API 命中与「启用缓存 vs 应急关闭」响应 parity；
- page/page_size/sort(return_desc/asc)/return_period/include_metrics 共享同一摘要
  条目，但响应各自正确（排序/切片/裁剪在命中后进行）；
- 筛选产品集合键区分、空集合键稳定；
- 共享版本表 bump 后 miss；
- API 产品写（create/update/delete）与 _bulk_upsert_prices 失效；
- read-snapshot wiring 变体：两次收益排序请求 enter/exit 各一次、第二次价格聚合
  SQL=0、无额外 commit（SET TRANSACTION READ ONLY 契约由同文件 fake 用例守）；
- 两个独立 cache 实例共享 DB 版本表模拟两 worker；
- 可注入时钟的 TTL 过期；
- 关闭开关后不查询/不依赖 app_cache_version（drop 表仍 200）。

默认测试环境由 tests/db_isolation.py 注入 PRODUCT_SUMMARY_CACHE_ENABLED=false；
本文件 autouse 夹具显式打开并在每个用例前后 reset 进程单例。
"""

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, text

from app import database
from app.config import get_settings
from app.models import AppCacheVersion, Product
from app.services.market_data_service import (
    _bulk_upsert_prices,
    get_product_market_summaries_aggregated,
)
from app.services.product_summary_cache import (
    ProductSummaryCache,
    get_cached_product_summaries,
    get_summary_cache,
    reset_summary_cache,
)
from app.services.read_model_version_service import bump_version, get_version
from tests.factories import create_price_record, create_product
# 复用 #1077 之前已落地的自包含 wired_app（临时 SQLite + 真实 get_db 接线）。
from tests.integration.test_products_read_snapshot_wiring import (  # noqa: F401
    _wired_client,
    wired_app,
)


# --------------------------------------------------------------------------- 辅助


@pytest.fixture(autouse=True)
def _cache_enabled_isolated(monkeypatch):
    """本文件全部用例默认启用缓存并隔离进程单例；需关闭的用例自行再 patch False。"""
    monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", True)
    reset_summary_cache()
    yield
    reset_summary_cache()


@pytest.fixture
def sql_recorder(test_engine):
    """记录会话引擎上经过 before_cursor_execute 的全部 SQL 文本。"""
    statements = []

    def _listener(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(test_engine, "before_cursor_execute", _listener)
    try:
        yield statements
    finally:
        event.remove(test_engine, "before_cursor_execute", _listener)


def _seed_fund(db, code: str, prices=("2024-12-02", "2025-12-01"), market="CN_OTC"):
    """造一只带两条净值的 OEF（两条不同年度窗口，保证 y1/y3/m3 都有值）。"""
    product = create_product(db, code=code, market=market, name=f"缓存基金{code}")
    for day, value in zip(prices, ("1.0000", "1.2000")):
        create_price_record(db, code, market, date.fromisoformat(day), float(value))
    return product


def _income_list(client, headers, **overrides):
    params = {
        "sort": "return_desc",
        "return_period": "y1",
        "include_metrics": "true",
        "page": 1,
        "page_size": 20,
    }
    params.update(overrides)
    return client.get("/api/products", params=params, headers=headers)


def _cache_stats():
    return get_summary_cache().stats


# --------------------------------------------------------------------- B1 命中/parity


class TestApiHitAndParity:
    def test_second_request_hits_and_enabled_matches_disabled(
        self, client, admin_headers, test_db, monkeypatch
    ):
        _seed_fund(test_db, "910771.OF")
        _seed_fund(test_db, "910772.OF")

        first = _income_list(client, admin_headers, keyword="91077")
        assert first.status_code == 200, first.text
        assert first.json()["total"] == 2
        stats_after_first = _cache_stats()
        assert stats_after_first["misses"] == 1

        second = _income_list(client, admin_headers, keyword="91077")
        assert second.status_code == 200
        assert second.json() == first.json()
        assert _cache_stats()["hits"] >= 1

        # 关闭开关走旧路径：同一数据库状态下响应必须逐字段一致（缓存层不改口径）。
        monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", False)
        bypassed = _income_list(client, admin_headers, keyword="91077")
        assert bypassed.status_code == 200, bypassed.text
        assert bypassed.json() == first.json()


# ------------------------------------------------- B2 维度共享条目但响应各自正确


class TestDimensionsShareOneEntry:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"sort": "return_asc"},
            {"return_period": "m3"},
            {"return_period": "y3"},
            {"include_metrics": "false"},
            {"page": 1, "page_size": 2},
            {"page": 2, "page_size": 2},
            {"page": 3, "page_size": 2},
        ],
    )
    def test_variants_share_single_summary_entry_and_match_bypass(
        self, client, admin_headers, test_db, monkeypatch, overrides
    ):
        for code in ("910781.OF", "910782.OF", "910783.OF", "910784.OF"):
            _seed_fund(test_db, code)

        base = dict(keyword="91078")
        warm = _income_list(client, admin_headers, **base)
        assert warm.status_code == 200, warm.text
        assert warm.json()["total"] == 4
        misses_after_warm = _cache_stats()["misses"]
        assert misses_after_warm == 1

        enabled_resp = _income_list(client, admin_headers, **{**base, **overrides})
        assert enabled_resp.status_code == 200, enabled_resp.text
        # 任何排序/翻页/窗口/指标裁剪都不应产生新的聚合条目（键只含版本+产品集合）。
        assert _cache_stats()["misses"] == misses_after_warm

        # 与旁路模式逐字段对比，证明命中后下游处理（排序/切片/裁剪）结果不变。
        monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", False)
        bypass_resp = _income_list(client, admin_headers, **{**base, **overrides})
        assert bypass_resp.status_code == 200, bypass_resp.text
        assert bypass_resp.json() == enabled_resp.json()

    def test_pagination_slices_correctly_from_shared_bundle(
        self, client, admin_headers, test_db
    ):
        for code in ("910785.OF", "910786.OF", "910787.OF"):
            _seed_fund(test_db, code)

        page1 = _income_list(
            client, admin_headers, keyword="91078", page=1, page_size=2
        ).json()
        page2 = _income_list(
            client, admin_headers, keyword="91078", page=2, page_size=2
        ).json()
        assert page1["total"] == 3
        assert len(page1["items"]) == 2
        assert len(page2["items"]) == 1
        codes_page1 = {i["code"] for i in page1["items"]}
        codes_page2 = {i["code"] for i in page2["items"]}
        assert codes_page1.isdisjoint(codes_page2)


# ------------------------------------------------------- B3 集合键区分/空集合


class TestProductSetKeys:
    def test_filter_sets_distinguished_equivalent_filters_shared_empty_stable(
        self, client, admin_headers, test_db
    ):
        _seed_fund(test_db, "910791.OF")
        _seed_fund(test_db, "910792.OF")
        _seed_fund(test_db, "910793.OF")

        # 单产品集合 A。
        a1 = _income_list(client, admin_headers, keyword="910791")
        assert a1.json()["total"] == 1
        misses = _cache_stats()["misses"]
        assert misses == 1
        # 同集合重复请求 → hit。
        assert _income_list(client, admin_headers, keyword="910791").status_code == 200
        assert _cache_stats()["misses"] == misses

        # 另一个单产品集合 B → 新键 miss。
        assert _income_list(client, admin_headers, keyword="910792").status_code == 200
        assert _cache_stats()["misses"] == misses + 1

        # 三产品大集合 → 新键 miss。
        all_resp = _income_list(client, admin_headers, keyword="91079")
        assert all_resp.json()["total"] == 3
        assert _cache_stats()["misses"] == misses + 2

        # 等价筛选（额外 market 条件不改变最终集合）→ 复用大集合条目。
        same_set = _income_list(
            client, admin_headers, keyword="91079", market="CN_OTC"
        )
        assert same_set.status_code == 200
        assert same_set.json() == all_resp.json()
        assert _cache_stats()["misses"] == misses + 2

        # 空集合：200 + 空 items，空元组键稳定且被缓存（仅首次 miss，第二次 hit）。
        misses_before_empty = _cache_stats()["misses"]
        empty1 = _income_list(client, admin_headers, keyword="ZZ_NO_MATCH_91079")
        assert empty1.status_code == 200
        assert empty1.json()["items"] == []
        assert _cache_stats()["misses"] == misses_before_empty + 1
        empty2 = _income_list(client, admin_headers, keyword="ZZ_NO_MATCH_91079")
        assert empty2.json()["items"] == []
        assert _cache_stats()["misses"] == misses_before_empty + 1  # 第二次命中


# ------------------------------------------------------------- B4 版本 bump 失效


class TestVersionInvalidation:
    def test_explicit_bump_causes_miss_then_hit(self, client, admin_headers, test_db):
        _seed_fund(test_db, "910741.OF")
        assert get_version(test_db) == 0

        warm = _income_list(client, admin_headers, keyword="91074")
        assert warm.status_code == 200
        assert _cache_stats()["misses"] == 1

        bump_version(test_db)
        test_db.commit()
        assert get_version(test_db) == 1

        after_bump = _income_list(client, admin_headers, keyword="91074")
        assert after_bump.status_code == 200
        assert _cache_stats()["misses"] == 2  # 新版本键 → miss
        assert _income_list(client, admin_headers, keyword="91074").status_code == 200
        assert _cache_stats()["misses"] == 2  # 同版本再命中

    def test_api_product_writes_bump_and_invalidate(
        self, client, admin_headers, test_db
    ):
        _seed_fund(test_db, "910761.OF")
        warm = _income_list(client, admin_headers, keyword="91076")
        assert warm.status_code == 200
        assert warm.json()["total"] == 1

        # create：POST 成功后版本推进，下一次收益排序因新键 miss 且能看到新品。
        created = client.post(
            "/api/products",
            headers=admin_headers,
            json={
                "code": "910762.OF",
                "market": "CN_OTC",
                "name": "缓存写失效新品",
                "product_type": "OEF",
                "is_qdii": False,
            },
        )
        assert created.status_code == 200, created.text
        assert get_version(test_db) == 1

        after_create = _income_list(client, admin_headers, keyword="91076")
        assert after_create.status_code == 200
        assert after_create.json()["total"] == 2
        assert _cache_stats()["misses"] == 2

        # update（改名；bump 位于全部更新分支之后，市场迁移分支同一点覆盖）。
        updated = client.put(
            "/api/products/910761.OF/CN_OTC",
            headers=admin_headers,
            json={"name": "缓存写失效改名"},
        )
        assert updated.status_code == 200, updated.text
        assert get_version(test_db) == 2
        after_update = _income_list(client, admin_headers, keyword="91076")
        assert after_update.json()["items"][0]["name"] == "缓存写失效改名"
        assert _cache_stats()["misses"] == 3

        # delete：无引用新品可删；删除后集合缩小且版本再推进。
        deleted = client.delete(
            "/api/products/910762.OF/CN_OTC", headers=admin_headers
        )
        assert deleted.status_code == 200, deleted.text
        assert get_version(test_db) == 3
        after_delete = _income_list(client, admin_headers, keyword="91076")
        assert after_delete.json()["total"] == 1
        assert _cache_stats()["misses"] == 4

    def test_bulk_upsert_prices_bumps_only_after_real_write(
        self, client, admin_headers, test_db
    ):
        _seed_fund(test_db, "910751.OF")
        # 先预热缓存（版本 0 键）。
        assert _income_list(client, admin_headers, keyword="91075").status_code == 200
        misses_before = _cache_stats()["misses"]
        assert get_version(test_db) == 0

        # 空 rows：无写、不 bump。
        assert _bulk_upsert_prices(test_db, "910751.OF", "CN_OTC", [], "test") == (0, 0)
        assert get_version(test_db) == 0

        # 全 skipped（单价缺失/非正）：在 values 构造后早退，无写 SQL、不 bump。
        skipped = [
            {"trade_date": "20251210", "unit_price": None},
            {"trade_date": "20251211", "unit_price": 0},
        ]
        assert _bulk_upsert_prices(test_db, "910751.OF", "CN_OTC", skipped, "test") == (0, 0)
        assert get_version(test_db) == 0

        # 合格行：实际写后 bump（返回写入 2 行、新日期 2 个）。
        rows = [
            {"trade_date": "20251210", "unit_price": 1.23},
            {"trade_date": "20251211", "unit_price": 1.24},
        ]
        written, new_count = _bulk_upsert_prices(
            test_db, "910751.OF", "CN_OTC", rows, "test"
        )
        assert written == 2 and new_count == 2
        assert get_version(test_db) == 1

        # 下一次 API 请求因版本变化 miss。
        resp = _income_list(client, admin_headers, keyword="91075")
        assert resp.status_code == 200
        assert _cache_stats()["misses"] == misses_before + 1


# --------------------------------------------- B5 read-snapshot wiring 变体


class TestReadSnapshotWiringWithCache:
    def test_two_income_requests_second_has_zero_aggregation_sql_and_no_commit(
        self, wired_app, monkeypatch
    ):
        session_factory, headers = wired_app
        engine = database.engine

        # 包装 SessionFactory 统计真实 commit 次数（读路径应为 0；缓存也不得 commit）。
        commits = []
        real_factory = session_factory

        def counting_factory(*args, **kwargs):
            session = real_factory(*args, **kwargs)
            original_commit = session.commit

            def _counting_commit():
                commits.append(1)
                return original_commit()

            session.commit = _counting_commit
            return session

        monkeypatch.setattr(database, "SessionLocal", counting_factory)

        # 记录价格聚合 SQL（命中时应为 0 条涉及 price_record 的语句）。
        price_sql = []
        all_sql = []

        def _listener(conn, cursor, statement, parameters, context, executemany):
            all_sql.append(statement)
            if "price_record" in statement.lower():
                price_sql.append(statement)

        event.listen(engine, "before_cursor_execute", _listener)

        # enter/exit 间谍（与既有 wiring 测试同形态）。
        lifecycle = []
        original_cm = database._consistent_read_session

        @contextmanager
        def spy(bind_engine=None):
            lifecycle.append("enter")
            with original_cm(bind_engine) as session:
                yield session
            lifecycle.append("exit")

        monkeypatch.setattr(database, "_consistent_read_session", spy)

        try:
            with _wired_client() as client:
                first = client.get(
                    "/api/products",
                    headers=headers,
                    params={
                        "sort": "return_desc",
                        "return_period": "y1",
                        "include_metrics": "true",
                        "keyword": "WIRE1077",
                    },
                )
                assert first.status_code == 200, first.text
                assert lifecycle == ["enter", "exit"]
                assert len(price_sql) > 0, "首次 miss 必须执行价格聚合 SQL"
                assert any("app_cache_version" in s for s in all_sql), (
                    "启用缓存时应在只读事务内读版本表"
                )
                assert commits == [], "GET 读路径（含缓存）不得 commit"
                first_json = first.json()

                lifecycle.clear()
                price_sql.clear()
                all_sql.clear()

                second = client.get(
                    "/api/products",
                    headers=headers,
                    params={
                        "sort": "return_desc",
                        "return_period": "y1",
                        "include_metrics": "true",
                        "keyword": "WIRE1077",
                    },
                )
                assert second.status_code == 200, second.text
                assert lifecycle == ["enter", "exit"], "每次请求都要独立 enter/exit"
                assert price_sql == [], "缓存命中后第二次请求不得执行任何价格聚合 SQL"
                assert commits == [], "缓存命中路径不得产生额外 commit"
                assert second.json() == first_json
        finally:
            event.remove(engine, "before_cursor_execute", _listener)

    def test_set_transaction_read_only_contract_unchanged(self):
        """SET TRANSACTION READ ONLY 的触发契约（flagged 会话恰好一次 commit+SET）。

        SQLite 真实接线不会走到 MySQL 专有语句，故用 fake 会话在本文件再钉一次，
        保证缓存改动没有触碰 begin_consistent_read_snapshot。
        """
        from app.database import begin_consistent_read_snapshot, _CONSISTENT_READ_FLAG

        sql_calls = []

        class FakeConnection:
            def exec_driver_sql(self, statement):
                sql_calls.append(statement)

        class FakeSession:
            def __init__(self):
                self.info = {_CONSISTENT_READ_FLAG: True}
                self.calls = []
                self.connection_obj = FakeConnection()

            def commit(self):
                self.calls.append("commit")

            def connection(self):
                self.calls.append("connection")
                return self.connection_obj

        session = FakeSession()
        begin_consistent_read_snapshot(session)
        assert session.calls == ["commit", "connection"]
        assert sql_calls == ["SET TRANSACTION READ ONLY"]


# --------------------------------------------------- B6 两独立 cache 实例（两 worker）


class TestTwoWorkersSharedVersion:
    def test_independent_caches_share_db_version_invalidation(self, test_db):
        _seed_fund(test_db, "910731.OF")
        products = test_db.query(Product).filter(Product.code == "910731.OF").all()

        cache_a = ProductSummaryCache(ttl_seconds=300, max_entries=128)
        cache_b = ProductSummaryCache(ttl_seconds=300, max_entries=128)
        loads = {"a": 0, "b": 0}

        def make_loader(name):
            def loader(db, product_sequence):
                loads[name] += 1
                return get_product_market_summaries_aggregated(db, product_sequence)

            return loader

        first_a = get_cached_product_summaries(
            test_db, products, cache=cache_a, loader=make_loader("a")
        )
        first_b = get_cached_product_summaries(
            test_db, products, cache=cache_b, loader=make_loader("b")
        )
        # 进程内缓存不共享内存：两个 worker 各自 miss/加载一次，但摘要数据一致。
        assert loads == {"a": 1, "b": 1}
        assert first_a == first_b

        get_cached_product_summaries(test_db, products, cache=cache_a, loader=make_loader("a"))
        get_cached_product_summaries(test_db, products, cache=cache_b, loader=make_loader("b"))
        assert loads == {"a": 1, "b": 1}

        # 写路径 bump 共享版本表 → 两个 worker 的旧版本键同时不可达，各自重新加载。
        bump_version(test_db)
        test_db.commit()
        get_cached_product_summaries(test_db, products, cache=cache_a, loader=make_loader("a"))
        get_cached_product_summaries(test_db, products, cache=cache_b, loader=make_loader("b"))
        assert loads == {"a": 2, "b": 2}


# ----------------------------------------------------------------------- B7 TTL


class TestTtlIntegration:
    def test_ttl_expiry_reloads_without_version_change(self, test_db):
        _seed_fund(test_db, "910721.OF")
        products = test_db.query(Product).filter(Product.code == "910721.OF").all()

        clock = [1000.0]
        cache = ProductSummaryCache(
            ttl_seconds=10.0, max_entries=16, time_func=lambda: clock[0]
        )
        loads = []

        def loader(db, product_sequence):
            loads.append(1)
            return get_product_market_summaries_aggregated(db, product_sequence)

        get_cached_product_summaries(test_db, products, cache=cache, loader=loader)
        get_cached_product_summaries(test_db, products, cache=cache, loader=loader)
        assert len(loads) == 1

        clock[0] += 11.0  # 超过 TTL：版本未变也重新加载
        get_cached_product_summaries(test_db, products, cache=cache, loader=loader)
        assert len(loads) == 2


# ------------------------------------------------- B8 关闭开关不依赖版本表


class TestDisabledSwitch:
    # 含 MySQL 专有 DDL 隔离分支（独立 AUTOCOMMIT engine DROP + finally 重建，
    # 规避隐式提交销毁 SAVEPOINT / 跨用例污染），按 dialect marker 守卫显式声明；
    # marker 当前不触发 SQLite skip，函数内的 SQLite 同连接 DROP 分支仍在全量双跑中覆盖。
    @pytest.mark.dialect
    def test_disabled_never_reads_version_table_and_survives_drop(
        self, client, admin_headers, test_db, test_engine, sql_recorder, monkeypatch
    ):
        monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", False)
        _seed_fund(test_db, "910711.OF")

        first = _income_list(client, admin_headers, keyword="91071")
        assert first.status_code == 200, first.text
        second = _income_list(client, admin_headers, keyword="91071")
        assert second.status_code == 200
        assert second.json() == first.json()

        version_sql = [
            s for s in sql_recorder if "app_cache_version" in s.lower()
        ]
        assert version_sql == [], "关闭模式不得查询 app_cache_version"
        # 关闭模式每次都直调聚合：第二次请求仍有价格相关 SQL。
        assert any("price_record" in s.lower() for s in sql_recorder)

        # 模拟 0033 已 downgrade 的缺表库：关闭模式完全不依赖该表，缺表后请求仍 200
        # 且响应逐字段一致。DDL 连接方式必须按方言隔离——
        # MySQL：DDL 会隐式提交，若在 test_db 的共享 savepoint 连接上 DROP，会销毁
        # SAVEPOINT 导致 teardown 1305；且显式测试库跨用例保留，真删表会让后续用例
        # 的版本 UPDATE 报 1146。故用独立 engine 的 AUTOCOMMIT 连接执行，并在 finally
        # 用模型 DDL 恢复表结构。
        # SQLite：DDL 事务化，共享连接内 DROP 随 teardown 外层事务 ROLLBACK 无损恢复；
        # 独立连接反而会与 test_db 未提交写事务互锁（database is locked），故沿用同连接。
        is_mysql = test_engine.dialect.name == "mysql"
        ddl_engine = create_engine(test_engine.url, pool_pre_ping=True) if is_mysql else None
        try:
            if is_mysql:
                assert ddl_engine is not None
                with ddl_engine.connect().execution_options(
                    isolation_level="AUTOCOMMIT"
                ) as ddl_conn:
                    ddl_conn.execute(text("DROP TABLE IF EXISTS app_cache_version"))
            else:
                test_db.execute(text("DROP TABLE app_cache_version"))

            # 只审计缺表请求「新增」的 SQL：SQLite 分支的 DROP DDL 本身也会被
            # sql_recorder 录到（语句文本含表名），它是测试动作而非请求读表。
            recorded_before_request = len(sql_recorder)
            after_drop = _income_list(client, admin_headers, keyword="91071")
            assert after_drop.status_code == 200, after_drop.text
            assert after_drop.json() == first.json()
            # 缺表后的请求不得产生任何版本表 SQL（若误读会直接 1146 而非 200）。
            new_version_sql = [
                s for s in sql_recorder[recorded_before_request:]
                if "app_cache_version" in s.lower()
            ]
            assert new_version_sql == [], (
                "缺表场景下关闭模式仍不得查询 app_cache_version"
            )
        finally:
            if ddl_engine is not None:
                # 无论断言成败都恢复 schema，避免污染同一 MySQL 库的后续测试文件；
                # checkfirst 兼容表仍在（如失败发生在 DROP 之前）。只恢复结构即可：
                # 测试会话的 create_all 本就不种子，版本服务对缺行有 UPDATE 0 行后
                # INSERT 兜底 / get_version 缺行返 0 的语义。
                try:
                    AppCacheVersion.__table__.create(
                        bind=ddl_engine, checkfirst=True
                    )
                finally:
                    ddl_engine.dispose()
