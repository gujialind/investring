# ============================================================================
# 集成测试：market-data limit 放宽 / nav-history 拍平 / nav-coverage（issue #60/#62/#63）
# ============================================================================

from datetime import date, timedelta
from decimal import Decimal

import pytest

from tests.factories import create_portfolio
from app.models import NavPriceException, PriceRecord, PortfolioValueSnapshot
from app.services import nav_price_exception_service as exception_service


def _seed_prices(test_db, dates, code="510300.SH", market="CN_EXCHANGE"):
    """为指定产品批量写入价格记录"""
    for d in dates:
        test_db.add(PriceRecord(
            product_code=code, market=market, price_date=d,
            unit_price=Decimal("1.2345"), source="test",
        ))
    test_db.commit()


class TestPriceDataLimit:
    """issue #60: price-data limit 上限放宽到 1000"""

    def test_limit_1000_returns_all_records(self, client, viewer_headers, test_db):
        """limit=1000 应返回 200，条数 = min(1000, 实际条数)"""
        dates = [date(2025, 3, 3) + timedelta(days=i) for i in range(10)]
        _seed_prices(test_db, dates)
        resp = client.get(
            "/api/market-data/products/510300.SH/CN_EXCHANGE/price-data",
            params={"limit": 1000, "start_date": "2025-03-03", "end_date": "2025-03-31"},
            headers=viewer_headers,
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 10

    def test_limit_1001_rejected_422(self, client, viewer_headers):
        """limit=1001 超出上限应返回 422"""
        resp = client.get(
            "/api/market-data/products/510300.SH/CN_EXCHANGE/price-data",
            params={"limit": 1001},
            headers=viewer_headers,
        )
        assert resp.status_code == 422


class TestNavHistoryFlat:
    """issue #62: nav-history 返回单层列表，date 更名为 snapshot_date"""

    def test_nav_history_returns_flat_list(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="P_NAVH", status="active")
        for i, d in enumerate([date(2025, 1, 6), date(2025, 1, 7)]):
            test_db.add(PortfolioValueSnapshot(
                portfolio_code="P_NAVH", snapshot_date=d,
                total_value=Decimal("100000") + i * 1000,
                total_shares=Decimal("100000"),
                unit_price=Decimal("1") + Decimal("0.01") * i,
            ))
        test_db.commit()

        resp = client.get("/api/portfolios/P_NAVH/nav-history", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body, list)
        assert len(body) == 2
        # 单层结构：行内含 snapshot_date，且无旧的 date 字段与外层包装
        assert body[0]["snapshot_date"] == "2025-01-06"
        assert "date" not in body[0]
        assert body[0]["unit_price"] == 1.0
        assert body[1]["snapshot_date"] == "2025-01-07"

    def test_nav_history_portfolio_not_found_404(self, client, admin_headers):
        resp = client.get("/api/portfolios/NO_SUCH_P/nav-history", headers=admin_headers)
        assert resp.status_code == 404


class TestNavCoverage:
    """issue #63: nav-coverage 覆盖校验端点"""

    # 2025-01-06(一) ~ 2025-01-10(五)，conftest 日历中均为交易日
    WEEK = [date(2025, 1, 6) + timedelta(days=i) for i in range(5)]

    def test_full_coverage(self, client, viewer_headers, test_db):
        """区间内全部交易日均有净值：coverage=1.0，missing 为空"""
        _seed_prices(test_db, self.WEEK, code="000300.OF", market="CN_OTC")
        resp = client.get(
            "/api/market-data/products/000300.OF/CN_OTC/nav-coverage",
            params={"start_date": "2025-01-06", "end_date": "2025-01-10"},
            headers=viewer_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["product_code"] == "000300.OF"
        assert data["market"] == "CN_OTC"
        assert data["total_trading_days"] == 5
        assert data["synced_days"] == 5
        assert data["coverage"] == 1.0
        assert data["missing_dates"] == []

    def test_partial_missing(self, client, viewer_headers, test_db):
        """缺 2025-01-08：missing_dates 精确列出，coverage=0.8"""
        seeded = [d for d in self.WEEK if d != date(2025, 1, 8)]
        _seed_prices(test_db, seeded, code="000300.OF", market="CN_OTC")
        resp = client.get(
            "/api/market-data/products/000300.OF/CN_OTC/nav-coverage",
            params={"start_date": "2025-01-06", "end_date": "2025-01-10"},
            headers=viewer_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_trading_days"] == 5
        assert data["synced_days"] == 4
        assert data["coverage"] == 0.8
        assert data["missing_dates"] == ["2025-01-08"]

    def test_product_not_found_404(self, client, viewer_headers):
        resp = client.get(
            "/api/market-data/products/NO_SUCH.OF/CN_OTC/nav-coverage",
            params={"start_date": "2025-01-06"},
            headers=viewer_headers,
        )
        assert resp.status_code == 404

    def test_start_after_end_422(self, client, viewer_headers):
        resp = client.get(
            "/api/market-data/products/000300.OF/CN_OTC/nav-coverage",
            params={"start_date": "2025-01-10", "end_date": "2025-01-06"},
            headers=viewer_headers,
        )
        assert resp.status_code == 422
        detail = resp.json()["detail"]
        assert detail["error"] == "INVALID_DATE_RANGE"

    def test_no_trading_days_coverage_none(self, client, viewer_headers, test_db):
        """区间只含周末（无交易日）：total=0，coverage 为 null"""
        resp = client.get(
            "/api/market-data/products/000300.OF/CN_OTC/nav-coverage",
            params={"start_date": "2025-01-04", "end_date": "2025-01-05"},
            headers=viewer_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_trading_days"] == 0
        assert data["synced_days"] == 0
        assert data["coverage"] is None
        assert data["missing_dates"] == []


# ============================================================================
# #1198 PR3：覆盖盘点排除已确认的产品级非披露日例外并单列
# ============================================================================
# 口径：只排除「例外已确认 且 该日仍无 price_record」且落在盘点分母（SSE 交易日）内的
# 日期；排除后仍满足 synced_days + len(missing_dates) == total_trading_days。

COVERAGE_PRODUCT_CODE = "000300.OF"
COVERAGE_MARKET = "CN_OTC"
# 2025-01-06(一) ~ 2025-01-10(五)，conftest 日历中均为交易日
COVERAGE_WEEK = [date(2025, 1, 6) + timedelta(days=i) for i in range(5)]
COVERAGE_GAP = date(2025, 1, 8)
COVERAGE_SECOND_GAP = date(2025, 1, 9)
# 周六：不在盘点分母内，例外日落这里既不排除也不单列
COVERAGE_NON_TRADING_DAY = date(2025, 1, 4)


def _coverage_prices(test_db, dates):
    _seed_prices(
        test_db, dates, code=COVERAGE_PRODUCT_CODE, market=COVERAGE_MARKET
    )


def _register_exception(
    test_db,
    price_date,
    *,
    status=exception_service.STATUS_CONFIRMED,
    treatment=exception_service.TREATMENT_CARRY_FORWARD,
):
    """直接落一行例外：confirmed 之外的三态与未知 treatment 只有这一条路能造。"""
    test_db.add(NavPriceException(
        product_code=COVERAGE_PRODUCT_CODE,
        market=COVERAGE_MARKET,
        price_date=price_date,
        treatment=treatment,
        status=status,
        source=exception_service.SOURCE_MANUAL,
        reason="基金合同非披露日（测试）",
    ))
    test_db.commit()


def _coverage(client, headers):
    resp = client.get(
        f"/api/market-data/products/{COVERAGE_PRODUCT_CODE}/{COVERAGE_MARKET}/nav-coverage",
        params={"start_date": "2025-01-06", "end_date": "2025-01-10"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.json()
    return resp.json()


def _assert_conservation(data):
    assert data["synced_days"] + len(data["missing_dates"]) == data["total_trading_days"]


class TestNavCoverageNonDisclosureException:
    """已确认例外从 missing_dates 与分母一并排除并单列；未登记缺口仍照报"""

    def test_confirmed_exception_excluded_from_missing_and_denominator(
        self, client, viewer_headers, test_db
    ):
        """走真实登记入口：缺口日不再报缺，分母同步扣掉，覆盖率回到 1.0"""
        _coverage_prices(test_db, [d for d in COVERAGE_WEEK if d != COVERAGE_GAP])
        exception_service.create_manual(
            test_db,
            product_code=COVERAGE_PRODUCT_CODE,
            market=COVERAGE_MARKET,
            price_date=COVERAGE_GAP,
            reason="基金合同非披露日（公告 2025-01-02）",
        )
        test_db.commit()

        data = _coverage(client, viewer_headers)
        assert data["missing_dates"] == []
        assert data["registered_non_disclosure_dates"] == [COVERAGE_GAP.isoformat()]
        assert data["total_trading_days"] == 4
        assert data["synced_days"] == 4
        assert data["coverage"] == 1.0
        _assert_conservation(data)

    def test_registered_gap_excluded_while_unregistered_gap_still_reported(
        self, client, viewer_headers, test_db
    ):
        """只排除已登记的那一天：未登记缺口照报，不掩盖同步故障"""
        _coverage_prices(
            test_db,
            [d for d in COVERAGE_WEEK if d not in (COVERAGE_GAP, COVERAGE_SECOND_GAP)],
        )
        _register_exception(test_db, COVERAGE_GAP)

        data = _coverage(client, viewer_headers)
        assert data["missing_dates"] == [COVERAGE_SECOND_GAP.isoformat()]
        assert data["registered_non_disclosure_dates"] == [COVERAGE_GAP.isoformat()]
        assert data["total_trading_days"] == 4
        assert data["synced_days"] == 3
        assert data["coverage"] == 0.75
        _assert_conservation(data)

    def test_exception_with_real_nav_not_excluded(self, client, viewer_headers, test_db):
        """真实净值优先：例外日已有净值 → 不排除也不单列（例外只授予「允许回退」）"""
        _coverage_prices(test_db, COVERAGE_WEEK)
        _register_exception(test_db, COVERAGE_GAP)

        data = _coverage(client, viewer_headers)
        assert data["missing_dates"] == []
        assert data["registered_non_disclosure_dates"] == []
        assert data["total_trading_days"] == 5
        assert data["synced_days"] == 5
        assert data["coverage"] == 1.0
        _assert_conservation(data)

    @pytest.mark.parametrize("status", [
        exception_service.STATUS_CANDIDATE,
        exception_service.STATUS_REJECTED,
        exception_service.STATUS_REVOKED,
    ])
    def test_unconfirmed_statuses_do_not_exclude(
        self, client, viewer_headers, test_db, status
    ):
        """候选 / 已驳回 / 已撤销都不生效：缺口照报（候选须人工确认）"""
        _coverage_prices(test_db, [d for d in COVERAGE_WEEK if d != COVERAGE_GAP])
        _register_exception(test_db, COVERAGE_GAP, status=status)

        data = _coverage(client, viewer_headers)
        assert data["missing_dates"] == [COVERAGE_GAP.isoformat()]
        assert data["registered_non_disclosure_dates"] == []
        assert data["total_trading_days"] == 5
        assert data["synced_days"] == 4
        assert data["coverage"] == 0.8
        _assert_conservation(data)

    def test_unknown_treatment_does_not_exclude(self, client, viewer_headers, test_db):
        """已确认但 treatment 非 carry_forward 不排除（与取价解析同判据）"""
        _coverage_prices(test_db, [d for d in COVERAGE_WEEK if d != COVERAGE_GAP])
        _register_exception(test_db, COVERAGE_GAP, treatment="freeze_valuation")

        data = _coverage(client, viewer_headers)
        assert data["missing_dates"] == [COVERAGE_GAP.isoformat()]
        assert data["registered_non_disclosure_dates"] == []
        assert data["total_trading_days"] == 5
        _assert_conservation(data)

    def test_exception_outside_denominator_not_listed(
        self, client, viewer_headers, test_db
    ):
        """例外日不在盘点分母内（非 SSE 交易日）→ 不排除也不单列，分母不变"""
        _coverage_prices(test_db, [d for d in COVERAGE_WEEK if d != COVERAGE_GAP])
        _register_exception(test_db, COVERAGE_NON_TRADING_DAY)

        data = _coverage(client, viewer_headers)
        assert data["missing_dates"] == [COVERAGE_GAP.isoformat()]
        assert data["registered_non_disclosure_dates"] == []
        assert data["total_trading_days"] == 5
        assert data["synced_days"] == 4
        _assert_conservation(data)

    def test_no_exception_keeps_counts_and_reports_empty_list(
        self, client, viewer_headers, test_db
    ):
        """无例外时既有口径不变，新键恒为空列表"""
        _coverage_prices(test_db, [d for d in COVERAGE_WEEK if d != COVERAGE_GAP])

        data = _coverage(client, viewer_headers)
        assert data["registered_non_disclosure_dates"] == []
        assert data["missing_dates"] == [COVERAGE_GAP.isoformat()]
        assert data["total_trading_days"] == 5
        assert data["synced_days"] == 4
        assert data["coverage"] == 0.8
        _assert_conservation(data)

    def test_all_trading_days_excluded_yields_null_coverage(
        self, client, viewer_headers, test_db
    ):
        """整周交易日全部被 confirmed 例外排除且无净值：excluded == trading_days。

        与 TestNavCoverage.test_no_trading_days_coverage_none 区分：后者交易日集合
        本身为空，不经过「trading_days 非空但减法后分母为 0」的排除路径（L2 Nit 补形）。
        """
        for d in COVERAGE_WEEK:
            _register_exception(test_db, d)

        data = _coverage(client, viewer_headers)
        assert data["total_trading_days"] == 0
        assert data["synced_days"] == 0
        assert data["coverage"] is None
        assert data["missing_dates"] == []
        assert data["registered_non_disclosure_dates"] == [
            d.isoformat() for d in COVERAGE_WEEK
        ]
        _assert_conservation(data)
