"""#1169：持仓按产品五档摘要缓存与一致读快照接线的集成测试。

覆盖：
- API 命中与「启用缓存 vs 应急关闭」响应 parity；
- 五档 return_period 共享同一摘要条目（键只含版本+产品集合，窗口选择在命中后）；
- 共享版本表 bump（显式 / _bulk_upsert_prices 实际写入）后 miss；
- read-snapshot wiring：两次请求 enter/exit 各一次、第二次价格聚合 SQL=0、
  读路径（含缓存）无 commit、启用时在只读事务内读版本表；
- MySQL RC 真实跨会话交错：持仓行/派生/累计/行情取数全程等于写入前快照，
  下一新请求刷新，连接归还不泄漏隔离状态（dialect）。

默认测试环境由 tests/db_isolation.py 注入 PRODUCT_SUMMARY_CACHE_ENABLED=false；
本文件 autouse 夹具显式打开并在每个用例前后 reset 两个进程单例。
"""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, text

from app import database
from app.config import get_settings
from app.models import PriceRecord, Product
from app.models.portfolio import Portfolio
from app.models.portfolio_position import PortfolioPosition
from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
from app.services.holding_aggregation_service import aggregate_holdings_by_product
from app.services.market_data_service import _bulk_upsert_prices
from app.services.product_summary_cache import (
    get_holding_summary_cache,
    reset_holding_summary_cache,
    reset_summary_cache,
)
from app.services.read_model_version_service import bump_version, get_version
from tests.factories import (
    create_platform,
    create_portfolio,
    create_position_snapshot,
    create_price_record,
    create_product,
    create_value_snapshot,
)
# 复用 #1077 已落地的自包含 wired_app（临时 SQLite + 真实 get_db 接线）。
from tests.integration.test_products_read_snapshot_wiring import (  # noqa: F401
    _wired_client,
    wired_app,
)


D1 = date(2025, 11, 3)
PORT = "H1169_PORT"
PLAT = "H1169_PLAT"


@pytest.fixture(autouse=True)
def _cache_enabled_isolated(monkeypatch):
    monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", True)
    reset_summary_cache()
    reset_holding_summary_cache()
    yield
    reset_summary_cache()
    reset_holding_summary_cache()


def _seed_holdings(db, codes=("H1169A", "H1169B")):
    """组合 + 平台 + 每产品一行持仓快照 + 市值快照 + 两条净值（y1 有值）。"""
    create_portfolio(db, code=PORT, status="active")
    create_platform(db, code=PLAT)
    total_mv = 0.0
    for code in codes:
        create_product(db, code=code, market="CN_OTC", name=f"持仓缓存基金{code}")
        create_position_snapshot(
            db, PORT, code, "CN_OTC", snapshot_date=D1, shares=100.0,
            cost_price=1.0, unit_price=1.2, market_value=120.0, platform_code=PLAT,
        )
        total_mv += 120.0
        for day, value, pct in (
            (date(2024, 12, 1), "1.0000", None),
            (date(2025, 12, 1), "1.2000", 0.5),
        ):
            record = create_price_record(db, code, "CN_OTC", day, float(value))
            record.accumulated_nav = Decimal(value)
            record.pct_change = Decimal(str(pct)) if pct is not None else None
        db.commit()
    create_value_snapshot(
        db, portfolio_code=PORT, snapshot_date=D1,
        total_value=total_mv, total_shares=total_mv, unit_price=1.0,
    )


def _by_product(client, headers, period="y1", code=PORT):
    resp = client.get(
        f"/api/positions/portfolio/{code}/holdings/by-product",
        headers=headers, params={"return_period": period},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _holding_stats():
    return get_holding_summary_cache().stats


class TestApiHitAndParity:
    def test_second_request_hits_and_enabled_matches_disabled(
        self, client, admin_headers, test_db, monkeypatch
    ):
        _seed_holdings(test_db)

        first = _by_product(client, admin_headers)
        assert _holding_stats()["misses"] == 1
        f1 = next(p for p in first["products"] if p["product_code"] == "H1169A")
        assert f1["interval_return"] == 20.0
        assert f1["daily_change_percent"] == 0.5

        second = _by_product(client, admin_headers)
        assert second == first
        assert _holding_stats()["hits"] >= 1

        monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", False)
        bypassed = _by_product(client, admin_headers)
        assert bypassed == first


class TestPeriodsShareOneEntry:
    def test_five_periods_share_entry_and_match_bypass(
        self, client, admin_headers, test_db, monkeypatch
    ):
        _seed_holdings(test_db)
        warm = _by_product(client, admin_headers, period="y1")
        misses_after_warm = _holding_stats()["misses"]
        assert misses_after_warm == 1

        for period in ("m1", "m3", "y1", "y3", "ytd"):
            enabled = _by_product(client, admin_headers, period=period)
            assert _holding_stats()["misses"] == misses_after_warm
            monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", False)
            bypass = _by_product(client, admin_headers, period=period)
            assert enabled == bypass
            monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", True)
        assert warm["return_period"] == "y1"


class TestVersionInvalidation:
    def test_explicit_bump_causes_miss_then_hit(self, client, admin_headers, test_db):
        _seed_holdings(test_db)
        assert _by_product(client, admin_headers)["products"]
        assert _holding_stats()["misses"] == 1

        bump_version(test_db)
        test_db.commit()
        assert _by_product(client, admin_headers)["products"]
        assert _holding_stats()["misses"] == 2
        assert _by_product(client, admin_headers)["products"]
        assert _holding_stats()["misses"] == 2

    def test_price_write_bumps_and_refreshes_latest(self, client, admin_headers, test_db):
        _seed_holdings(test_db)
        first = _by_product(client, admin_headers)
        misses_before = _holding_stats()["misses"]
        version_before = get_version(test_db)

        written, new_count = _bulk_upsert_prices(
            test_db, "H1169A", "CN_OTC",
            [{"trade_date": "20260102", "unit_price": 1.5, "pct_change": 2.0}],
            "test",
        )
        test_db.commit()
        assert written == 1 and new_count == 1
        assert get_version(test_db) == version_before + 1

        after = _by_product(client, admin_headers)
        assert _holding_stats()["misses"] == misses_before + 1
        f1 = next(p for p in after["products"] if p["product_code"] == "H1169A")
        assert f1["latest_value_date"] == "2026-01-02"
        assert f1["daily_change_percent"] == 2.0
        assert after != first


class TestReadSnapshotWiringWithCache:
    def test_two_requests_second_zero_price_sql_and_no_commit(
        self, wired_app, monkeypatch
    ):
        session_factory, headers = wired_app
        engine = database.engine

        # wired_app 只种了产品 WIRE1077；在其库上补组合/持仓/市值快照。
        seed_db = session_factory()
        try:
            create_portfolio(seed_db, code="H1169W", status="active")
            create_platform(seed_db, code="H1169W_PLAT")
            create_position_snapshot(
                seed_db, "H1169W", "WIRE1077", "CN_OTC", snapshot_date=D1,
                shares=100.0, cost_price=1.0, unit_price=1.2, market_value=120.0,
                platform_code="H1169W_PLAT",
            )
            create_value_snapshot(
                seed_db, portfolio_code="H1169W", snapshot_date=D1,
                total_value=120.0, total_shares=120.0, unit_price=1.0,
            )
        finally:
            seed_db.close()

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

        price_sql = []
        all_sql = []

        def _listener(conn, cursor, statement, parameters, context, executemany):
            all_sql.append(statement)
            if "price_record" in statement.lower():
                price_sql.append(statement)

        event.listen(engine, "before_cursor_execute", _listener)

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
                path = "/api/positions/portfolio/H1169W/holdings/by-product"
                first = client.get(
                    path, headers=headers, params={"return_period": "y1"}
                )
                assert first.status_code == 200, first.text
                assert lifecycle == ["enter", "exit"]
                assert len(price_sql) > 0, "首次 miss 必须执行价格聚合 SQL"
                assert any("app_cache_version" in s for s in all_sql), (
                    "启用缓存时应在只读事务内读版本表"
                )
                assert commits == [], "GET 读路径（含缓存与快照接线）不得 commit"
                first_json = first.json()
                assert first_json["products"][0]["interval_return"] == 100.0

                lifecycle.clear()
                price_sql.clear()
                all_sql.clear()

                second = client.get(
                    path, headers=headers, params={"return_period": "y1"}
                )
                assert second.status_code == 200, second.text
                assert lifecycle == ["enter", "exit"], "每次请求都要独立 enter/exit"
                assert price_sql == [], "缓存命中后第二次请求不得执行任何价格聚合 SQL"
                assert commits == [], "缓存命中路径不得产生额外 commit"
                assert second.json() == first_json
        finally:
            event.remove(engine, "before_cursor_execute", _listener)


@pytest.mark.dialect
class TestHoldingsMysqlReadConsistency:
    def test_rc_cross_session_holdings_snapshot_and_isolation_reset(
        self, test_engine, monkeypatch
    ):
        """断言 4：RC 下独立写会话交错，本次响应等于写入前快照，下一新请求刷新。

        本用例关闭结果缓存：命中会绕过行情 SQL，交错触发器无从触发，
        快照一致性必须走完整读路径验证。
        """
        if test_engine.dialect.name != "mysql":
            pytest.skip("真实跨会话事务可见性仅在 MySQL 方言成立")
        from sqlalchemy.orm import Session

        from tests.conftest import TEST_DB_URL

        monkeypatch.setattr(get_settings(), "product_summary_cache_enabled", False)

        port = "H1169RC"
        plat = "H1169RC_PLAT"
        code = "H1169RC_F"
        seed = Session(bind=test_engine)
        try:
            create_portfolio(seed, code=port, status="active")
            create_platform(seed, code=plat)
            create_product(seed, code=code, market="CN_OTC")
            create_position_snapshot(
                seed, port, code, "CN_OTC", snapshot_date=D1, shares=100.0,
                cost_price=1.0, unit_price=1.2, market_value=120.0,
                platform_code=plat,
            )
            create_value_snapshot(
                seed, portfolio_code=port, snapshot_date=D1,
                total_value=120.0, total_shares=120.0, unit_price=1.0,
            )
            for day, value in ((date(2024, 12, 1), "1.0"), (date(2025, 12, 1), "1.2")):
                record = create_price_record(seed, code, "CN_OTC", day, float(value))
                record.accumulated_nav = Decimal(value)
            seed.commit()
        finally:
            seed.close()

        read_engine = create_engine(
            TEST_DB_URL,
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
            isolation_level="READ COMMITTED",
        )

        def fresh_read():
            with database._consistent_read_session(read_engine) as db:
                database.begin_consistent_read_snapshot(db)
                return aggregate_holdings_by_product(db, port, return_period="y1")

        try:
            before = fresh_read()
            triggered = {"done": False}
            statements = []

            def after_execute(conn, cursor, statement, parameters, context, executemany):
                # 首个查询是组合存在性检查（FROM portfolio）；在其完成后交错写入，
                # 后续持仓行/派生/累计/行情读取都必须仍见写入前快照。
                if "FROM portfolio" not in statement or triggered["done"]:
                    return
                triggered["done"] = True
                mutation = Session(bind=test_engine)
                try:
                    mutation.query(PortfolioPosition).filter(
                        PortfolioPosition.portfolio_code == port,
                        PortfolioPosition.product_code == code,
                    ).update(
                        {
                            PortfolioPosition.shares: Decimal("150"),
                            PortfolioPosition.market_value: Decimal("180"),
                        },
                        synchronize_session=False,
                    )
                    mutation.add(PriceRecord(
                        product_code=code, market="CN_OTC",
                        price_date=date(2026, 1, 2),
                        unit_price=Decimal("1.5"), accumulated_nav=Decimal("1.5"),
                        source="test",
                    ))
                    mutation.commit()
                finally:
                    mutation.close()

            def record(conn, cursor, statement, parameters, context, executemany):
                statements.append(statement)

            event.listen(read_engine, "after_cursor_execute", after_execute)
            event.listen(read_engine, "before_cursor_execute", record)
            try:
                with database._consistent_read_session(read_engine) as db:
                    database.begin_consistent_read_snapshot(db)
                    during = aggregate_holdings_by_product(db, port, return_period="y1")
            finally:
                event.remove(read_engine, "after_cursor_execute", after_execute)
                event.remove(read_engine, "before_cursor_execute", record)

            assert triggered["done"] is True
            assert during == before, "RC 交错写入不得混入本次响应（持仓/行情全链路）"
            assert any(
                stmt.strip().upper().startswith("SET TRANSACTION READ ONLY")
                for stmt in statements
            )

            after = fresh_read()
            assert after != before
            card = after["products"][0]
            assert float(card["shares"]) == 150.0
            assert float(card["market_value"]) == 180.0
            assert card["latest_value_date"] == date(2026, 1, 2)

            with read_engine.connect() as conn:
                isolation = conn.execute(
                    text("SELECT @@session.transaction_isolation")
                ).scalar()
            normalized = str(isolation).upper().replace("_", "-").replace(" ", "-")
            assert normalized == "READ-COMMITTED"
        finally:
            cleanup = Session(bind=test_engine)
            try:
                cleanup.query(PriceRecord).filter(
                    PriceRecord.product_code == code
                ).delete(synchronize_session=False)
                cleanup.query(PortfolioPosition).filter(
                    PortfolioPosition.portfolio_code == port
                ).delete(synchronize_session=False)
                cleanup.query(PortfolioValueSnapshot).filter(
                    PortfolioValueSnapshot.portfolio_code == port
                ).delete(synchronize_session=False)
                cleanup.query(Product).filter(Product.code == code).delete(
                    synchronize_session=False
                )
                cleanup.query(Portfolio).filter(Portfolio.code == port).delete(
                    synchronize_session=False
                )
                from app.models.platform import Platform
                cleanup.query(Platform).filter(Platform.code == plat).delete(
                    synchronize_session=False
                )
                cleanup.commit()
            finally:
                cleanup.close()
                read_engine.dispose()