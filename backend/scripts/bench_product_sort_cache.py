#!/usr/bin/env python3
"""#1077 产品收益排序缓存 / #1169 持仓按产品聚合的 MySQL 8.4 可复现基准。

（验证脚本，不被 app/ 运行时导入。）

前置：目标库已 ``python -m app.bootstrap prepare`` 到最新迁移（含 0033），账号有
CREATE/DELETE/INSERT/SELECT 权限。seed 只清理/写入 ``BENCH%`` 前缀的产品、净值与
一个 ``BENCH_ADMIN`` 用户（``--with-portfolio`` 另含 ``BENCH_PORT`` 组合/平台/持仓
快照），不触碰其他数据，但仍建议使用专用基准库。

用法（从仓库根，DATABASE_URL 指向基准库）：
  export DATABASE_URL='mysql+pymysql://USER:PASSWORD@127.0.0.1:3306/ir_bench?charset=utf8mb4'
  python backend/scripts/bench_product_sort_cache.py seed --products 134 --days 2500
  python backend/scripts/bench_product_sort_cache.py service --cold 30 --hot 100
  # 另起 uvicorn（同 DATABASE_URL 与 PRODUCT_SUMMARY_CACHE_ENABLED=true）后：
  python backend/scripts/bench_product_sort_cache.py http --base-url http://127.0.0.1:8000 --hot 100
  # #1169 持仓形态（PORT005 同形态：45 只 × 约 2257 行）：
  python backend/scripts/bench_product_sort_cache.py seed --products 45 --days 2257 --with-portfolio
  python backend/scripts/bench_product_sort_cache.py holdings --cold 10 --hot 50

service 模式走真实 router 同款依赖：_consistent_read_session + SET TRANSACTION READ
ONLY + product_service.get_product_page；holdings 模式同款快照接线 +
holding_aggregation_service.aggregate_holdings_by_product（五档逐档计时）。
用 SQLAlchemy 事件统计真实 SQL 条数。脚本强制 DEBUG=false（关闭 SQL echo，避免
日志 I/O 污染计时）与缓存开关开启。
"""
from __future__ import annotations

import argparse
import os
import random
import statistics
import sys
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

if not os.environ.get("DATABASE_URL"):
    raise SystemExit(
        "请先 export DATABASE_URL 指向已 bootstrap prepare 的 MySQL 基准库（参见脚本 docstring）"
    )
# 仅本地基准用的非生产占位密钥；外部已设置 SECRET_KEY 时不覆盖。
os.environ.setdefault("SECRET_KEY", "local-bench-only-secret-key-0123456789abcdef")
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ["DEBUG"] = "false"  # 关闭 SQL echo，避免日志 I/O 污染计时
os.environ["PRODUCT_SUMMARY_CACHE_ENABLED"] = "true"
os.environ["PRODUCT_SUMMARY_CACHE_TTL_SECONDS"] = "300"
os.environ["PRODUCT_SUMMARY_CACHE_MAX_ENTRIES"] = "128"

from sqlalchemy import event  # noqa: E402

from app.database import _consistent_read_session, engine  # noqa: E402
from app.models.investor import Investor  # noqa: E402
from app.models.platform import Platform  # noqa: E402
from app.models.portfolio import Portfolio  # noqa: E402
from app.models.portfolio_position import PortfolioPosition  # noqa: E402
from app.models.portfolio_value_snapshot import PortfolioValueSnapshot  # noqa: E402
from app.models.price_record import PriceRecord  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.services import product_service  # noqa: E402
from app.services.holding_aggregation_service import aggregate_holdings_by_product  # noqa: E402
from app.services.product_summary_cache import (  # noqa: E402
    get_holding_summary_cache,
    get_summary_cache,
    reset_holding_summary_cache,
    reset_summary_cache,
)
from app.services.read_model_version_service import bump_version  # noqa: E402
from app.utils.security import get_password_hash  # noqa: E402


ADMIN_CODE = "BENCH_ADMIN"
ADMIN_PASSWORD = "bench-admin-2026"
CODE_PREFIX = "BENCH"
PORTFOLIO_CODE = "BENCH_PORT"
PLATFORM_CODE = "BENCH_PLAT"


class SqlCollector:
    def __init__(self) -> None:
        self.records: list[dict] = []
        event.listen(engine, "after_cursor_execute", self._after)

    def _after(self, conn, cursor, statement, parameters, context, executemany):
        self.records.append({
            "sql": " ".join(statement.split()),
            "rowcount": cursor.rowcount,
            "executemany": bool(executemany),
        })

    def reset(self) -> None:
        self.records.clear()

    @staticmethod
    def _kind(sql: str) -> str:
        low = sql.lower()
        if "app_cache_version" in low:
            return "version"
        if "price_record" in low:
            return "price"
        if " from product" in low or low.startswith("select count(*)") and "product" in low:
            return "product"
        return "other"

    def summary(self) -> dict:
        by_kind: dict[str, int] = {}
        price_rows = 0
        samples = []
        for r in self.records:
            kind = self._kind(r["sql"])
            by_kind[kind] = by_kind.get(kind, 0) + 1
            if kind == "price":
                price_rows += max(0, int(r["rowcount"] or 0))
                samples.append({"rowcount": r["rowcount"], "sql_prefix": r["sql"][:180]})
        return {"total": len(self.records), "by_kind": by_kind, "price_rows": price_rows, "price_samples": samples}


def percentile(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    xs = sorted(values)
    k = (len(xs) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def print_timing(name: str, values_ms: list[float]) -> None:
    if not values_ms:
        print(f"{name}: n=0 无样本，跳过统计")
        return
    print(
        f"{name}: n={len(values_ms)} P50={percentile(values_ms, .50):.1f}ms "
        f"P95={percentile(values_ms, .95):.1f}ms P99={percentile(values_ms, .99):.1f}ms "
        f"mean={statistics.mean(values_ms):.1f}ms max={max(values_ms):.1f}ms"
    )


def seed(args) -> None:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        like = f"{CODE_PREFIX}%"
        db.query(PriceRecord).filter(PriceRecord.product_code.like(like)).delete(synchronize_session=False)
        db.query(PortfolioPosition).filter(
            PortfolioPosition.portfolio_code == PORTFOLIO_CODE
        ).delete(synchronize_session=False)
        db.query(PortfolioValueSnapshot).filter(
            PortfolioValueSnapshot.portfolio_code == PORTFOLIO_CODE
        ).delete(synchronize_session=False)
        db.query(Product).filter(Product.code.like(like)).delete(synchronize_session=False)
        db.query(Portfolio).filter(Portfolio.code == PORTFOLIO_CODE).delete(synchronize_session=False)
        db.query(Platform).filter(Platform.code == PLATFORM_CODE).delete(synchronize_session=False)
        admin = db.query(Investor).filter(Investor.code == ADMIN_CODE).first()
        if admin is None:
            admin = Investor(code=ADMIN_CODE, name="基准管理员", role="admin")
            db.add(admin)
        admin.password_hash = get_password_hash(ADMIN_PASSWORD)
        db.commit()

        end = date(2026, 12, 18)
        days: list[date] = []
        cur = end
        while len(days) < args.days:
            if cur.weekday() < 5:
                days.append(cur)
            cur -= timedelta(days=1)
        days.reverse()
        print(f"date_span={days[0].isoformat()}..{days[-1].isoformat()} trading_weekdays={len(days)}")

        total_rows = 0
        batch: list[dict] = []
        final_navs: dict[str, float] = {}
        started = time.perf_counter()
        for i in range(args.products):
            code = f"{CODE_PREFIX}{i:04d}"
            db.add(Product(
                code=code,
                market="CN_OTC",
                name=f"基准产品{i:03d}",
                product_type="OEF",
                asset_class_code=None,
                region_code=None,
                style_code=None,
                size_code=None,
                segment_code=None,
                confirm_days=1,
                nav_lag_days=0,
                is_active=True,
                data_source="bench",
                data_source_status="success",
            ))
            db.flush()  # 确保 bulk_insert_mappings 的价格行能命中 product 外键
            rng = random.Random(20261219 + i)
            nav = 1.0 + (i % 17) * 0.013
            pre_close = nav
            edge = max(1, len(days) // 10)
            for day_index, d in enumerate(days):
                nav = max(0.2, nav * (1.0 + rng.uniform(-0.018, 0.018)))
                # #1169 断言 3 的三覆盖率形态：全非空 / 全 NULL（回退单位口径）/
                # 部分 NULL（首尾各 10% 为空，仍累计口径、走非空过滤臂）。
                if args.accum_shape == "none":
                    accum = None
                elif args.accum_shape == "partial":
                    accum = round(nav, 4) if edge <= day_index < len(days) - edge else None
                else:
                    accum = round(nav, 4)
                batch.append({
                    "product_code": code,
                    "market": "CN_OTC",
                    "price_date": d,
                    "unit_price": round(nav, 4),
                    "accumulated_nav": accum,
                    "pre_close": round(pre_close, 4),
                    "pct_change": round((nav / pre_close - 1.0) * 100.0, 4),
                    "source": "bench",
                })
                pre_close = nav
                if len(batch) >= 10000:
                    db.bulk_insert_mappings(PriceRecord, batch)
                    db.commit()
                    total_rows += len(batch)
                    batch.clear()
            final_navs[code] = nav
            db.commit()
        if batch:
            db.bulk_insert_mappings(PriceRecord, batch)
            db.commit()
            total_rows += len(batch)
        if args.with_portfolio:
            # #1169 持仓形态：BENCH_PORT 持有全部 BENCH 产品（最新种子日快照），
            # 与生产 PORT005「45 只可见非现金持仓」同形态（--products 45）。
            db.add(Portfolio(
                code=PORTFOLIO_CODE, name="基准组合", status="active", kind="nav",
            ))
            db.add(Platform(code=PLATFORM_CODE, name="基准平台", platform_type="第三方平台"))
            db.flush()
            total_mv = 0.0
            for code, nav in final_navs.items():
                mv = round(100.0 * nav, 4)
                total_mv += mv
                db.add(PortfolioPosition(
                    portfolio_code=PORTFOLIO_CODE, platform_code=PLATFORM_CODE,
                    product_code=code, market="CN_OTC", snapshot_date=days[-1],
                    shares=Decimal("100"), cost_price=Decimal("1.0"),
                    unit_price=Decimal(str(round(nav, 4))),
                    market_value=Decimal(str(mv)),
                ))
            db.add(PortfolioValueSnapshot(
                portfolio_code=PORTFOLIO_CODE, snapshot_date=days[-1],
                total_value=Decimal(str(round(total_mv, 4))),
                total_shares=Decimal(str(round(total_mv, 4))),
                unit_price=Decimal("1.0"),
            ))
            db.commit()
            print(f"portfolio={PORTFOLIO_CODE} positions={len(final_navs)} snapshot_date={days[-1]}")
        bump_version(db)
        db.commit()
        elapsed = time.perf_counter() - started
        print(f"seeded products={args.products} price_rows={total_rows} accum_shape={args.accum_shape} elapsed={elapsed:.1f}s")
        print("login=", {"code": ADMIN_CODE, "password": ADMIN_PASSWORD})
    finally:
        db.close()


def service_once(collector: SqlCollector, *, cold: bool) -> tuple[float, int, int, dict]:
    if cold:
        reset_summary_cache()
    collector.reset()
    started = time.perf_counter()
    with _consistent_read_session() as db:
        # 与 routers/products.py 的收益排序入口一致；MySQL 上会发 SET TRANSACTION READ ONLY。
        from app.database import begin_consistent_read_snapshot
        begin_consistent_read_snapshot(db)
        query = db.query(Product).filter(
            Product.product_type.notin_(product_service.VIRTUAL_PRODUCT_TYPES)
        )
        total = query.count()
        items, summaries = product_service.get_product_page(
            db,
            query,
            page=1,
            page_size=20,
            include_metrics=True,
            sort="return_desc",
            return_period="y1",
        )
        page_len = len(items)
        summary_len = len(summaries)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return elapsed_ms, total, page_len, summary_len, collector.summary()


def service_bench(args) -> None:
    collector = SqlCollector()
    cold_ms: list[float] = []
    cold_sql = None
    cold_counts = []
    for i in range(args.cold):
        ms, total, page_len, summary_len, sql = service_once(collector, cold=True)
        cold_ms.append(ms)
        cold_counts.append(sql["by_kind"].get("price", 0))
        if i == 0:
            cold_sql = sql
        print(f"cold {i + 1:02d}/{args.cold}: {ms:.1f}ms total={total} page={page_len} summaries={summary_len} sql={sql['by_kind']}")
    print_timing("COLD", cold_ms)
    print("cold_price_sql_counts=", sorted(set(cold_counts)), "first_sql=", cold_sql)

    # 热路径预热（含一次正常 miss 建条目），随后全部计时样本都应命中。
    for i in range(max(3, args.warmup)):
        service_once(collector, cold=False)

    hot_ms: list[float] = []
    hot_price_sql = []
    hot_sql = None
    for i in range(args.hot):
        ms, total, page_len, summary_len, sql = service_once(collector, cold=False)
        hot_ms.append(ms)
        hot_price_sql.append(sql["by_kind"].get("price", 0))
        if i == args.hot - 1:
            hot_sql = sql
    print_timing("HOT ", hot_ms)
    print("hot_price_sql_counts=", sorted(set(hot_price_sql)), "last_sql=", hot_sql)
    cache = get_summary_cache()
    print("cache_stats=", cache.stats)


def http_bench(args) -> None:
    import httpx

    base = args.base_url.rstrip("/")
    with httpx.Client(base_url=base, timeout=60.0) as client:
        login = client.post("/api/auth/login", json={"code": ADMIN_CODE, "password": ADMIN_PASSWORD})
        login.raise_for_status()
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        params = {
            "sort": "return_desc",
            "return_period": "y1",
            "page": 1,
            "page_size": 20,
            "include_metrics": "true",
        }
        for _ in range(args.warmup):
            r = client.get("/api/products", params=params, headers=headers)
            r.raise_for_status()
        times = []
        for i in range(args.hot):
            t0 = time.perf_counter()
            r = client.get("/api/products", params=params, headers=headers)
            r.raise_for_status()
            times.append((time.perf_counter() - t0) * 1000.0)
            if i == 0:
                body = r.json()
                print("first_hot_status=", r.status_code, "total=", body.get("total"), "items=", len(body.get("items", [])))
    print_timing("HTTP_HOT", times)


def holdings_once(collector: SqlCollector, *, cold: bool, return_period: str) -> tuple[float, int, dict]:
    if cold:
        reset_holding_summary_cache()
    collector.reset()
    started = time.perf_counter()
    with _consistent_read_session() as db:
        # 与 routers/positions.py 的 holdings/by-product 入口一致（#1169）。
        from app.database import begin_consistent_read_snapshot
        begin_consistent_read_snapshot(db)
        result = aggregate_holdings_by_product(
            db, PORTFOLIO_CODE, return_period=return_period
        )
        products_len = len(result["products"])
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return elapsed_ms, products_len, collector.summary()


def holdings_bench(args) -> None:
    collector = SqlCollector()
    periods = args.periods.split(",")
    for period in periods:
        cold_ms: list[float] = []
        cold_sql = None
        cold_counts = []
        n: int | None = None
        for i in range(args.cold):
            ms, n, sql = holdings_once(collector, cold=True, return_period=period)
            cold_ms.append(ms)
            cold_counts.append(sql["by_kind"].get("price", 0))
            if i == 0:
                cold_sql = sql
        if not cold_ms:
            print(f"[{period}] COLD 跳过（--cold={args.cold}，无冷样本）")
        else:
            print(f"[{period}] COLD n={n}")
            print_timing(f"[{period}] COLD", cold_ms)
            print(
                f"[{period}] cold_price_sql_counts=",
                sorted(set(cold_counts)),
                "first_sql=",
                cold_sql,
            )

        for _ in range(max(3, args.warmup)):
            holdings_once(collector, cold=False, return_period=period)
        hot_ms: list[float] = []
        hot_price_sql = []
        hot_sql = None
        for i in range(args.hot):
            ms, n, sql = holdings_once(collector, cold=False, return_period=period)
            hot_ms.append(ms)
            hot_price_sql.append(sql["by_kind"].get("price", 0))
            if i == args.hot - 1:
                hot_sql = sql
        print_timing(f"[{period}] HOT ", hot_ms)
        print(f"[{period}] hot_price_sql_counts=", sorted(set(hot_price_sql)), "last_sql=", hot_sql)
    print("holding_cache_stats=", get_holding_summary_cache().stats)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_seed = sub.add_parser("seed")
    p_seed.add_argument("--products", type=int, default=134)
    p_seed.add_argument("--days", type=int, default=2500)
    p_seed.add_argument("--with-portfolio", action="store_true",
                        help="另建 BENCH_PORT 组合持有全部基准产品（#1169 holdings 模式前置）")
    p_seed.add_argument("--accum-shape", choices=["all", "none", "partial"], default="all",
                        help="累计净值覆盖率形态（#1169 断言 3）：全非空/全 NULL/首尾各 10%% 空")
    p_seed.set_defaults(func=seed)

    p_service = sub.add_parser("service")
    p_service.add_argument("--cold", type=int, default=30)
    p_service.add_argument("--hot", type=int, default=100)
    p_service.add_argument("--warmup", type=int, default=3)
    p_service.set_defaults(func=service_bench)

    p_http = sub.add_parser("http")
    p_http.add_argument("--base-url", default="http://127.0.0.1:8000")
    p_http.add_argument("--hot", type=int, default=100)
    p_http.add_argument("--warmup", type=int, default=5)
    p_http.set_defaults(func=http_bench)

    p_holdings = sub.add_parser("holdings")
    p_holdings.add_argument("--cold", type=int, default=10)
    p_holdings.add_argument("--hot", type=int, default=50)
    p_holdings.add_argument("--warmup", type=int, default=3)
    p_holdings.add_argument("--periods", default="m1,m3,y1,y3,ytd")
    p_holdings.set_defaults(func=holdings_bench)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
