# ============================================================================
# 集成测试：组合管理 (test_portfolios.py)
# ============================================================================

import pytest
from datetime import date, datetime, timedelta

from tests.factories import (
    create_portfolio,
    create_investor,
    create_investor_holding,
    create_subscription,
    create_value_snapshot,
)
from app.models.portfolio import Portfolio


class TestPortfolioCRUD:
    """组合 CRUD API 测试"""

    def test_create_portfolio(self, client, admin_headers, test_db):
        """创建组合应为 draft 状态"""
        resp = client.post(
            "/api/portfolios",
            json={"code": "P_NEW", "name": "新组合", "description": "测试"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["code"] == "P_NEW"
        assert data["status"] == "draft"

    def test_create_duplicate_portfolio_fails(self, client, admin_headers, test_db):
        """创建重复组合应失败"""
        create_portfolio(test_db, code="P_DUP")
        resp = client.post(
            "/api/portfolios",
            json={"code": "P_DUP", "name": "重复"},
            headers=admin_headers,
        )
        assert resp.status_code == 400

    def test_list_portfolios(self, client, admin_headers, test_db):
        """获取组合列表"""
        resp = client.get("/api/portfolios", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data

    def test_list_portfolios_filter_by_status(self, client, admin_headers, test_db):
        """按状态筛选组合"""
        create_portfolio(test_db, code="P_ACT_F", status="active")
        create_portfolio(test_db, code="P_DR_F", status="draft")
        resp = client.get("/api/portfolios?status=active", headers=admin_headers)
        assert resp.status_code == 200
        items = resp.json()["items"]
        for item in items:
            assert item["status"] == "active"

    def test_get_portfolio_detail(self, client, admin_headers, test_db):
        """获取组合详情"""
        create_portfolio(test_db, code="P_DETAIL", name="详情组合")
        resp = client.get("/api/portfolios/P_DETAIL", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["code"] == "P_DETAIL"

    def test_get_nonexistent_portfolio_404(self, client, admin_headers):
        """不存在的组合应返回 404"""
        resp = client.get("/api/portfolios/NO_SUCH", headers=admin_headers)
        assert resp.status_code == 404

    def test_update_portfolio(self, client, admin_headers, test_db):
        """更新组合信息"""
        create_portfolio(test_db, code="P_UPD", name="旧名")
        resp = client.put(
            "/api/portfolios/P_UPD",
            json={"name": "新名称", "description": "更新描述"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "新名称"

    def test_viewer_can_list_portfolios(self, client, viewer_headers):
        """viewer 可以查看组合列表"""
        resp = client.get("/api/portfolios", headers=viewer_headers)
        assert resp.status_code == 200

    def test_viewer_cannot_create_portfolio(self, client, viewer_headers):
        """viewer 不能创建组合"""
        resp = client.post(
            "/api/portfolios",
            json={"code": "P_V", "name": "viewer组合"},
            headers=viewer_headers,
        )
        assert resp.status_code == 403


class TestPortfolioStatus:
    """组合状态流转测试"""

    def test_close_portfolio(self, client, admin_headers, test_db):
        """关闭活跃组合"""
        create_portfolio(test_db, code="P_CLOSE", status="active")
        resp = client.post("/api/portfolios/P_CLOSE/close", headers=admin_headers)
        assert resp.status_code == 200
        port = test_db.query(Portfolio).filter(Portfolio.code == "P_CLOSE").first()
        assert port.status == "closed"

    def test_close_draft_portfolio_rejected(self, client, admin_headers, test_db):
        """#820 口径 Q2：close 只对 active 开放——draft 直接关闭会造出既不能删
        也不再使用的空壳，收紧后返回 422 PORTFOLIO_NOT_ACTIVE 且状态不变。
        """
        create_portfolio(test_db, code="P_DR_CL", status="draft")
        resp = client.post("/api/portfolios/P_DR_CL/close", headers=admin_headers)
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"]["error"] == "PORTFOLIO_NOT_ACTIVE"

        port = test_db.query(Portfolio).filter(Portfolio.code == "P_DR_CL").first()
        assert port.status == "draft"
        assert port.closed_at is None

    def test_close_already_closed_keeps_existing_code(self, client, admin_headers, test_db):
        """闸门顺序（#820）：已关闭优先于「非 active」——重复关闭仍报既有码，
        新增的 PORTFOLIO_NOT_ACTIVE 不得把这条换成别的码。
        """
        create_portfolio(test_db, code="P_CL_TWICE", status="closed")
        resp = client.post("/api/portfolios/P_CL_TWICE/close", headers=admin_headers)
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"]["error"] == "PORTFOLIO_ALREADY_CLOSED"

    def test_close_active_with_pending_reports_pending(self, client, admin_headers, test_db):
        """active + pending 申赎 → 仍走 PENDING_TRANSACTIONS_EXIST（新增的状态闸门
        排在它之前，不能把这条数据约束判成状态问题）。
        """
        create_portfolio(test_db, code="P_CL_PEND", status="active")
        create_subscription(test_db, portfolio_code="P_CL_PEND", investor_code="ADMIN")

        resp = client.post("/api/portfolios/P_CL_PEND/close", headers=admin_headers)
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "PENDING_TRANSACTIONS_EXIST"
        assert "1 笔申赎" in detail["message"]

        port = test_db.query(Portfolio).filter(Portfolio.code == "P_CL_PEND").first()
        assert port.status == "active"

    def test_reactivate_closed_portfolio(self, client, admin_headers, test_db):
        """重新激活已关闭组合"""
        create_portfolio(test_db, code="P_REACT", status="closed")
        resp = client.post("/api/portfolios/P_REACT/reactivate", headers=admin_headers)
        assert resp.status_code == 200
        port = test_db.query(Portfolio).filter(Portfolio.code == "P_REACT").first()
        assert port.status == "active"


class TestPortfolioListOrdering:
    """GET /api/portfolios 确定性分页顺序：created_at DESC, code DESC（#1182）"""

    @staticmethod
    def _expected_codes(db, status=None):
        query = db.query(Portfolio)
        if status:
            query = query.filter(Portfolio.status == status)
        rows = query.all()
        rows.sort(key=lambda p: (p.created_at, p.code), reverse=True)
        return [p.code for p in rows]

    @staticmethod
    def _fetch_all_pages(client, headers, page_size, status=None, expected_total=None):
        items = []
        page = 1
        while True:
            params = {"page": page, "page_size": page_size}
            if status is not None:
                params["status"] = status
            resp = client.get("/api/portfolios", params=params, headers=headers)
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert set(data.keys()) == {"items", "total", "page", "page_size"}
            assert data["page"] == page
            assert data["page_size"] == page_size
            if expected_total is not None:
                assert data["total"] == expected_total
            if not data["items"]:
                break
            items.extend(data["items"])
            if len(items) >= data["total"]:
                break
            page += 1
        return items

    def test_multi_page_order_and_completeness(self, client, admin_headers, test_db):
        """超过单页大小且含部分同秒时间戳：逐页顺序与 created_at DESC, code DESC 一致、不重不漏"""
        base = datetime(2025, 3, 1, 12, 0, 0)
        # 时间戳非单调插入，部分相邻记录共享 created_at，且 code 顺序与时间顺序刻意不一致
        offsets = [0, 3, 1, 3, 2, 0, 5, 4, 5, 2, 1, 0, 6, 4, 6, 1, 0, 7, 3, 7, 2, 5, 0]
        statuses = ["draft", "active", "closed"]
        for i, sec in enumerate(offsets):
            p = create_portfolio(
                test_db, code=f"SORT_MP_{i:02d}", status=statuses[i % 3]
            )
            p.created_at = base + timedelta(seconds=sec)
        test_db.commit()

        expected = self._expected_codes(test_db)
        expected_total = test_db.query(Portfolio).count()
        items = self._fetch_all_pages(
            client, admin_headers, page_size=6, expected_total=expected_total
        )
        codes = [i["code"] for i in items]
        assert codes == expected
        assert len(codes) == len(set(codes))
        assert set(codes) == set(expected)

    def test_same_created_at_code_desc_across_page_boundaries(
        self, client, admin_headers, test_db
    ):
        """全部同秒 created_at 且跨多个分页边界：严格按 code DESC 排序"""
        same_ts = datetime(2025, 4, 2, 9, 30, 0)
        # 升序插入使 SQLite rowid 扫描序与 InnoDB 主键扫描序均为 code ASC，
        # 与期望 code DESC 相反：无论去掉整条 order_by 还是只去掉 code 兜底都会失败
        for i in range(23):
            p = create_portfolio(test_db, code=f"SORT_TS_{i:02d}")
            p.created_at = same_ts
        test_db.commit()

        # 23 条同秒记录以 page_size=5 跨 5 页，组内多次跨页
        items = self._fetch_all_pages(client, admin_headers, page_size=5)
        codes = [i["code"] for i in items]
        group_codes = [c for c in codes if c.startswith("SORT_TS_")]
        assert group_codes == sorted(
            (f"SORT_TS_{i:02d}" for i in range(23)), reverse=True
        )
        assert len(codes) == len(set(codes))
        assert codes == self._expected_codes(test_db)

    @pytest.mark.parametrize("status", [None, "draft", "active", "closed"])
    def test_status_filter_order_and_total_stable(
        self, client, admin_headers, test_db, status
    ):
        """无过滤与 draft/active/closed 过滤下：不串状态、total 口径一致、跨页顺序稳定"""
        base = datetime(2025, 5, 1, 8, 0, 0)
        for i in range(18):
            # 每 3 条一组共享同一秒时间戳，code 步进置换使插入序与同秒 code 序不一致
            p = create_portfolio(
                test_db,
                code=f"SORT_ST_{(i * 7) % 18:02d}",
                status=("draft", "active", "closed")[i % 3],
            )
            p.created_at = base + timedelta(minutes=i // 3)
        test_db.commit()

        query = test_db.query(Portfolio)
        if status:
            query = query.filter(Portfolio.status == status)
        expected_total = query.count()

        items = self._fetch_all_pages(
            client, admin_headers, page_size=4, status=status,
            expected_total=expected_total,
        )
        codes = [i["code"] for i in items]
        assert codes == self._expected_codes(test_db, status=status)
        assert len(codes) == expected_total
        assert len(set(codes)) == expected_total
        if status:
            assert all(item["status"] == status for item in items)

    def test_new_portfolio_first_on_page_one_after_over_100_existing(
        self, client, admin_headers, test_db
    ):
        """库内已有 >100 个较早组合时，新建草稿/已关闭组合出现在第 1 页，最新草稿居首位"""
        base = datetime(2025, 1, 1, 0, 0, 0)
        for i in range(105):
            p = create_portfolio(test_db, code=f"SORT_OLD_{i:03d}", status="draft")
            p.created_at = base + timedelta(minutes=i)
        test_db.commit()

        # 经真实 POST 创建新草稿（created_at 取库默认当前时间，晚于预置批次）
        resp = client.post(
            "/api/portfolios",
            json={"code": "SORT_NEW_DRAFT", "name": "超百条后新建草稿"},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text

        page1 = client.get(
            "/api/portfolios", params={"page": 1, "page_size": 100},
            headers=admin_headers,
        ).json()
        assert page1["total"] >= 106
        assert page1["items"][0]["code"] == "SORT_NEW_DRAFT"

        # 已关闭组合同样按最新 created_at 进入第 1 页（显式晚于预置批次的时间戳）
        closed = create_portfolio(test_db, code="SORT_NEW_CLOSED", status="closed")
        closed.created_at = base + timedelta(days=1000)
        test_db.commit()
        page1_closed = client.get(
            "/api/portfolios",
            params={"page": 1, "page_size": 100, "status": "closed"},
            headers=admin_headers,
        ).json()
        assert page1_closed["items"][0]["code"] == "SORT_NEW_CLOSED"
        page1_all = client.get(
            "/api/portfolios", params={"page": 1, "page_size": 100},
            headers=admin_headers,
        ).json()
        page1_codes = {item["code"] for item in page1_all["items"]}
        assert "SORT_NEW_DRAFT" in page1_codes
        assert "SORT_NEW_CLOSED" in page1_codes


class TestPortfolioListAggregates:
    """组合列表聚合字段测试（issue #69）"""

    def test_list_with_snapshots_returns_aggregates(self, client, admin_headers, test_db):
        """有快照的组合应返回 total_value / cumulative_return / investor_count"""
        create_portfolio(test_db, code="P_AGG", status="active")
        create_investor(test_db, code="INV_AGG1", name="聚合投资人1")
        create_investor(test_db, code="INV_AGG2", name="聚合投资人2")
        create_value_snapshot(test_db, "P_AGG", date(2025, 1, 6), 10000.0, 10000.0, 1.0)
        create_value_snapshot(test_db, "P_AGG", date(2025, 1, 7), 11000.0, 10000.0, 1.1)
        create_investor_holding(test_db, "P_AGG", "INV_AGG1", date(2025, 1, 7), 6000.0)
        create_investor_holding(test_db, "P_AGG", "INV_AGG2", date(2025, 1, 7), 4000.0)

        resp = client.get("/api/portfolios", headers=admin_headers)
        assert resp.status_code == 200
        items = {item["code"]: item for item in resp.json()["items"]}
        agg = items["P_AGG"]
        assert agg["total_value"] == 11000.0
        assert agg["cumulative_return"] == pytest.approx(10.0, abs=1e-4)
        assert agg["investor_count"] == 2

    def test_list_draft_without_snapshot_returns_none(self, client, admin_headers, test_db):
        """无快照的 draft 组合聚合字段为 None/0"""
        create_portfolio(test_db, code="P_AGG_DR", status="draft")
        resp = client.get("/api/portfolios", headers=admin_headers)
        assert resp.status_code == 200
        items = {item["code"]: item for item in resp.json()["items"]}
        agg = items["P_AGG_DR"]
        assert agg["total_value"] is None
        assert agg["cumulative_return"] is None
        assert agg["investor_count"] == 0

    def test_investor_count_excludes_zero_shares(self, client, admin_headers, test_db):
        """investor_count 不计最新快照日份额为 0 的投资人"""
        create_portfolio(test_db, code="P_AGG_Z", status="active")
        create_investor(test_db, code="INV_AGG_Z1", name="持仓投资人")
        create_investor(test_db, code="INV_AGG_Z2", name="清仓投资人")
        create_value_snapshot(test_db, "P_AGG_Z", date(2025, 1, 6), 5000.0, 5000.0, 1.0)
        create_investor_holding(test_db, "P_AGG_Z", "INV_AGG_Z1", date(2025, 1, 6), 5000.0)
        create_investor_holding(test_db, "P_AGG_Z", "INV_AGG_Z2", date(2025, 1, 6), 0.0)

        resp = client.get("/api/portfolios", headers=admin_headers)
        assert resp.status_code == 200
        items = {item["code"]: item for item in resp.json()["items"]}
        assert items["P_AGG_Z"]["investor_count"] == 1


class TestPortfolioDetailDerivedFields:
    """组合详情派生字段 total_value / total_profit（issue #99）"""

    def test_detail_returns_total_value_and_profit(self, client, admin_headers, test_db):
        """total_profit = 最新快照总资产 − 净投入（confirmed 申购 − confirmed 赎回）"""
        create_portfolio(test_db, code="P_DER", status="active")
        create_investor(test_db, code="INV_DER", name="派生投资人")
        create_value_snapshot(test_db, "P_DER", date(2025, 1, 6), 10000.0, 10000.0, 1.0)
        create_value_snapshot(test_db, "P_DER", date(2025, 1, 7), 11500.0, 10000.0, 1.15)
        create_subscription(
            test_db, "P_DER", "INV_DER", sub_type="subscribe", amount=10000.0,
            apply_date=date(2025, 1, 6), confirm_date=date(2025, 1, 6), status="confirmed",
        )
        create_subscription(
            test_db, "P_DER", "INV_DER", sub_type="redeem", amount=3000.0,
            apply_date=date(2025, 1, 7), confirm_date=date(2025, 1, 7), status="confirmed",
        )
        # 边界：confirm_date == 最新快照日（01-07）的记录须计入净投入（防 <= 误改为 <）；
        # pending 申赎不计入净投入
        create_subscription(
            test_db, "P_DER", "INV_DER", sub_type="subscribe", amount=99999.0,
            apply_date=date(2025, 1, 7), status="pending",
        )

        resp = client.get("/api/portfolios/P_DER", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_value"] == 11500.0
        # 11500 − (10000 − 3000) = 4500
        assert data["total_profit"] == 4500.0

    def test_detail_draft_returns_none_totals(self, client, admin_headers, test_db):
        """无快照的 draft 组合 total_value / total_profit 为 None"""
        create_portfolio(test_db, code="P_DER_DR", status="draft")
        resp = client.get("/api/portfolios/P_DER_DR", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_value"] is None
        assert data["total_profit"] is None

    def test_future_subscribe_excluded_from_profit(self, client, admin_headers, test_db):
        """#250：confirm_date > 最新快照日的 confirmed 申购不计入净投入"""
        create_portfolio(test_db, code="P_DER_FS", status="active")
        create_investor(test_db, code="INV_DER_FS", name="截断投资人")
        create_value_snapshot(test_db, "P_DER_FS", date(2025, 1, 7), 11000.0, 10000.0, 1.1)
        create_subscription(
            test_db, "P_DER_FS", "INV_DER_FS", sub_type="subscribe", amount=10000.0,
            apply_date=date(2025, 1, 6), confirm_date=date(2025, 1, 7), status="confirmed",
        )
        # 确认日晚于最新快照日：窗口期内不计入净投入
        create_subscription(
            test_db, "P_DER_FS", "INV_DER_FS", sub_type="subscribe", amount=5000.0,
            apply_date=date(2025, 1, 7), confirm_date=date(2025, 1, 8), status="confirmed",
        )

        resp = client.get("/api/portfolios/P_DER_FS", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_value"] == 11000.0
        # 11000 − 10000 = 1000（未修复时为 11000 − 15000 = −4000，多计亏损）
        assert data["total_profit"] == 1000.0

    def test_future_redeem_excluded_from_profit(self, client, admin_headers, test_db):
        """#250：confirm_date > 最新快照日的 confirmed 赎回不计入净投入（收益不虚增）"""
        create_portfolio(test_db, code="P_DER_FR", status="active")
        create_investor(test_db, code="INV_DER_FR", name="截断投资人2")
        create_value_snapshot(test_db, "P_DER_FR", date(2025, 1, 7), 11000.0, 10000.0, 1.1)
        create_subscription(
            test_db, "P_DER_FR", "INV_DER_FR", sub_type="subscribe", amount=10000.0,
            apply_date=date(2025, 1, 6), confirm_date=date(2025, 1, 7), status="confirmed",
        )
        create_subscription(
            test_db, "P_DER_FR", "INV_DER_FR", sub_type="redeem", amount=3000.0,
            apply_date=date(2025, 1, 7), confirm_date=date(2025, 1, 8), status="confirmed",
        )

        resp = client.get("/api/portfolios/P_DER_FR", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        # 11000 − 10000 = 1000（未修复时为 11000 − 7000 = 4000，收益虚增）
        assert data["total_profit"] == 1000.0

    def test_profit_normalizes_after_snapshot_generated(self, client, admin_headers, test_db):
        """#250：确认日快照生成后，该批申赎计入净投入，数值恢复正常"""
        create_portfolio(test_db, code="P_DER_FN", status="active")
        create_investor(test_db, code="INV_DER_FN", name="截断投资人3")
        create_value_snapshot(test_db, "P_DER_FN", date(2025, 1, 7), 11000.0, 10000.0, 1.1)
        create_subscription(
            test_db, "P_DER_FN", "INV_DER_FN", sub_type="subscribe", amount=10000.0,
            apply_date=date(2025, 1, 6), confirm_date=date(2025, 1, 7), status="confirmed",
        )
        create_subscription(
            test_db, "P_DER_FN", "INV_DER_FN", sub_type="subscribe", amount=5000.0,
            apply_date=date(2025, 1, 7), confirm_date=date(2025, 1, 8), status="confirmed",
        )
        # 补生成 01-08 快照，两笔申购均应计入
        create_value_snapshot(test_db, "P_DER_FN", date(2025, 1, 8), 16000.0, 15000.0, 1.0667)

        resp = client.get("/api/portfolios/P_DER_FN", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_value"] == 16000.0
        # 16000 − (10000 + 5000) = 1000
        assert data["total_profit"] == 1000.0

    def test_redeem_profit_normalizes_after_snapshot_generated(self, client, admin_headers, test_db):
        """#250：确认日晚于快照日的赎回，快照补齐后计入净投入（赎回方向对称）"""
        create_portfolio(test_db, code="P_DER_FNR", status="active")
        create_investor(test_db, code="INV_DER_FNR", name="截断投资人4")
        create_value_snapshot(test_db, "P_DER_FNR", date(2025, 1, 7), 11000.0, 10000.0, 1.1)
        create_subscription(
            test_db, "P_DER_FNR", "INV_DER_FNR", sub_type="subscribe", amount=10000.0,
            apply_date=date(2025, 1, 6), confirm_date=date(2025, 1, 7), status="confirmed",
        )
        create_subscription(
            test_db, "P_DER_FNR", "INV_DER_FNR", sub_type="redeem", amount=3000.0,
            apply_date=date(2025, 1, 7), confirm_date=date(2025, 1, 8), status="confirmed",
        )
        # 窗口期：赎回未计入，收益不虚增
        resp = client.get("/api/portfolios/P_DER_FNR", headers=admin_headers)
        assert resp.json()["total_profit"] == 1000.0
        # 补生成 01-08 快照后赎回计入：市值同步降至 8000
        create_value_snapshot(test_db, "P_DER_FNR", date(2025, 1, 8), 8000.0, 7000.0, 1.1429)

        resp = client.get("/api/portfolios/P_DER_FNR", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_value"] == 8000.0
        # 8000 − (10000 − 3000) = 1000
        assert data["total_profit"] == 1000.0


class TestPortfolioPerformanceNewPeriods:
    """绩效接口新增区间字段（issue #99）"""

    def test_performance_contains_new_period_keys(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="P_PERF_K", status="active")
        create_value_snapshot(test_db, "P_PERF_K", date(2025, 1, 6), 10000.0, 10000.0, 1.0)
        create_value_snapshot(test_db, "P_PERF_K", date(2025, 1, 7), 10100.0, 10000.0, 1.01)
        resp = client.get("/api/portfolios/P_PERF_K/performance", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        for key in ("return_6m", "return_1y", "return_3y"):
            assert key in data
        # 成立仅 2 天，历史不足窗口期 → None
        assert data["return_6m"] is None
        assert data["return_1y"] is None
        assert data["return_3y"] is None


class TestLatestSnapshotEndpoint:
    """GET /api/portfolios/{code}/snapshots/latest 测试（issue #69）"""

    def test_latest_snapshot(self, client, admin_headers, test_db):
        """返回最新一条市值快照"""
        create_portfolio(test_db, code="P_SNAP_L", status="active")
        create_value_snapshot(test_db, "P_SNAP_L", date(2025, 1, 6), 10000.0, 10000.0, 1.0)
        create_value_snapshot(test_db, "P_SNAP_L", date(2025, 1, 7), 10500.0, 10000.0, 1.05)

        resp = client.get("/api/portfolios/P_SNAP_L/snapshots/latest", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["snapshot_date"] == "2025-01-07"
        assert data["total_value"] == 10500.0
        assert data["unit_price"] == 1.05

    def test_latest_snapshot_no_snapshot_404(self, client, admin_headers, test_db):
        """无快照返回 404"""
        create_portfolio(test_db, code="P_SNAP_N", status="draft")
        resp = client.get("/api/portfolios/P_SNAP_N/snapshots/latest", headers=admin_headers)
        assert resp.status_code == 404

    def test_latest_snapshot_portfolio_not_found(self, client, admin_headers):
        """组合不存在返回 404"""
        resp = client.get("/api/portfolios/NO_SUCH/snapshots/latest", headers=admin_headers)
        assert resp.status_code == 404


class TestPortfolioInvestorsEndpoint:
    """GET /api/portfolios/{code}/investors 测试（issue #69）"""

    def test_investors_from_latest_snapshot(self, client, admin_headers, test_db):
        """返回最新快照日的投资人份额列表"""
        create_portfolio(test_db, code="P_INV_L", status="active")
        create_investor(test_db, code="INV_L1", name="投资人A")
        create_investor(test_db, code="INV_L2", name="投资人B")
        # 旧快照日有三人，最新快照日只剩两人
        create_investor_holding(test_db, "P_INV_L", "INV_L1", date(2025, 1, 6), 3000.0)
        create_investor_holding(test_db, "P_INV_L", "INV_L1", date(2025, 1, 7), 6000.0)
        create_investor_holding(test_db, "P_INV_L", "INV_L2", date(2025, 1, 7), 4000.0)

        resp = client.get("/api/portfolios/P_INV_L/investors", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["investor_code"] == "INV_L1"
        assert data[0]["name"] == "投资人A"
        assert data[0]["shares"] == 6000.0
        assert data[1]["investor_code"] == "INV_L2"

    def test_investors_full_fields_match_table(self, client, admin_headers, test_db):
        """#693：全字段经 API 暴露且与 investor_holding 表行逐字段相等（含恒等关系）"""
        create_portfolio(test_db, code="P_INV_F", status="active")
        create_investor(test_db, code="INV_F1", name="投资人A")
        create_investor(test_db, code="INV_F2", name="投资人B")
        d = date(2025, 3, 3)
        # 手算期望：unit_price=1.3 → market_value = shares × 1.3；
        # total_cost = shares × cost_per_share；profit = market_value − total_cost
        create_investor_holding(
            test_db, "P_INV_F", "INV_F1", d, 6000.0,
            cost_per_share=1.25, frozen_shares=500.0,
            market_value=7800.0, total_cost=7500.0, profit=300.0,
        )
        create_investor_holding(
            test_db, "P_INV_F", "INV_F2", d, 4000.0,
            cost_per_share=1.0, frozen_shares=0.0,
            market_value=5200.0, total_cost=4000.0, profit=1200.0,
        )
        create_value_snapshot(test_db, "P_INV_F", d, 13000.0, 10000.0, 1.3)

        resp = client.get("/api/portfolios/P_INV_F/investors", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert [item["investor_code"] for item in data] == ["INV_F1", "INV_F2"]
        # 整对象相等：同时钉住键集合与逐字段值（期望值手算，不借被测公式）
        assert data[0] == {
            "investor_code": "INV_F1",
            "name": "投资人A",
            "shares": 6000.0,
            "frozen_shares": 500.0,
            "cost_per_share": 1.25,
            "market_value": 7800.0,
            "total_cost": 7500.0,
            "profit": 300.0,
            "profit_percent": 4.0,   # 300 / 7500 × 100
            "ratio": 0.6,            # 6000 / 10000
            # #694：无申赎流水 → 累计收益 = D 日市值；非清仓行
            "cumulative_profit": 7800.0,
            "is_liquidated": False,
        }
        assert data[1]["profit_percent"] == 30.0  # 1200 / 4000 × 100
        assert data[1]["ratio"] == 0.4            # 4000 / 10000
        assert data[1]["cumulative_profit"] == 5200.0
        # 恒等关系在响应上逐行成立
        for item in data:
            assert item["profit"] == item["market_value"] - item["total_cost"]

    def test_investors_null_derived_columns_degrade_to_none(self, client, admin_headers, test_db):
        """#693：历史快照派生列 NULL → None（不被兜底成 0）；ratio 只依赖 shares/total_shares"""
        create_portfolio(test_db, code="P_INV_N", status="active")
        create_investor(test_db, code="INV_N1", name="投资人C")
        d = date(2025, 3, 3)
        create_investor_holding(test_db, "P_INV_N", "INV_N1", d, 1000.0, cost_per_share=None)

        resp = client.get("/api/portfolios/P_INV_N/investors", headers=admin_headers)
        assert resp.status_code == 200
        item = resp.json()[0]
        for key in ("cost_per_share", "market_value", "total_cost", "profit", "profit_percent"):
            assert item[key] is None, key
        assert item["frozen_shares"] == 0.0  # 列 default=0，非 NULL 形态
        # 无当日市值快照行 → ratio 降级 None（脏数据形态，不 404）
        assert item["ratio"] is None

        # 补上同日市值快照：两列均 NOT NULL，派生列 NULL 不影响 ratio 可算
        create_value_snapshot(test_db, "P_INV_N", d, 1500.0, 1000.0, 1.5)
        resp = client.get("/api/portfolios/P_INV_N/investors", headers=admin_headers)
        item = resp.json()[0]
        assert item["ratio"] == 1.0
        assert item["market_value"] is None

    def test_investors_zero_total_cost_percent_none(self, client, admin_headers, test_db):
        """#693：total_cost 为 0 → profit_percent 为 None（不除零、不返回 0）"""
        create_portfolio(test_db, code="P_INV_Z", status="active")
        create_investor(test_db, code="INV_Z1", name="投资人D")
        d = date(2025, 3, 3)
        create_investor_holding(
            test_db, "P_INV_Z", "INV_Z1", d, 1000.0,
            cost_per_share=0.0, market_value=1000.0, total_cost=0.0, profit=1000.0,
        )
        create_value_snapshot(test_db, "P_INV_Z", d, 1000.0, 1000.0, 1.0)

        resp = client.get("/api/portfolios/P_INV_Z/investors", headers=admin_headers)
        assert resp.status_code == 200
        item = resp.json()[0]
        assert item["profit_percent"] is None
        assert item["profit"] == 1000.0
        assert item["ratio"] == 1.0

    def test_investors_liquidated_rows_merged_with_cumulative_profit(
        self, client, admin_headers, test_db,
    ):
        """#694：清仓出资人合并进列表（份额/市值计 0、保留累计收益、排序置后）"""
        create_portfolio(test_db, code="P_INV_Q", status="active")
        create_investor(test_db, code="INV_Q1", name="投资人E")
        create_investor(test_db, code="INV_Q2", name="投资人F")
        d1, d2 = date(2025, 4, 1), date(2025, 4, 2)
        create_subscription(
            test_db, "P_INV_Q", "INV_Q1", "subscribe", amount=6000.0,
            apply_date=d1, confirm_date=d1, status="confirmed",
        )
        create_subscription(
            test_db, "P_INV_Q", "INV_Q2", "subscribe", amount=6000.0,
            apply_date=d1, confirm_date=d1, status="confirmed",
        )
        create_subscription(
            test_db, "P_INV_Q", "INV_Q2", "redeem", amount=6500.0,
            apply_date=d1, confirm_date=d2, status="confirmed",
        )
        create_investor_holding(
            test_db, "P_INV_Q", "INV_Q1", d2, 6000.0,
            cost_per_share=1.0, market_value=6600.0, total_cost=6000.0, profit=600.0,
        )
        create_value_snapshot(test_db, "P_INV_Q", d2, 6600.0, 6000.0, 1.1)

        resp = client.get("/api/portfolios/P_INV_Q/investors", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert [i["investor_code"] for i in data] == ["INV_Q1", "INV_Q2"]
        held, liquidated = data
        assert held["is_liquidated"] is False
        assert held["cumulative_profit"] == 600.0   # 6600 − 6000
        assert liquidated["is_liquidated"] is True
        assert liquidated["name"] == "投资人F"
        assert liquidated["shares"] == 0.0
        assert liquidated["frozen_shares"] == 0.0
        assert liquidated["market_value"] == 0.0
        assert liquidated["ratio"] == 0.0
        assert liquidated["cost_per_share"] is None
        assert liquidated["profit"] is None
        # 清仓者累计收益保留：赎回 6500 − 申购 6000
        assert liquidated["cumulative_profit"] == 500.0

    def test_investors_cumulative_profit_differs_from_profit_after_partial_redeem(
        self, client, admin_headers, test_db,
    ):
        """#694：部分赎回后累计收益 ≠ 持仓收益（钉住两口径差异，防后续误并）"""
        create_portfolio(test_db, code="P_INV_R", status="active")
        create_investor(test_db, code="INV_R1", name="投资人G")
        d1, d2 = date(2025, 4, 1), date(2025, 4, 2)
        create_subscription(
            test_db, "P_INV_R", "INV_R1", "subscribe", amount=10000.0,
            apply_date=d1, confirm_date=d1, status="confirmed",
        )
        create_subscription(
            test_db, "P_INV_R", "INV_R1", "redeem", amount=4200.0,
            apply_date=d1, confirm_date=d2, status="confirmed",
        )
        create_investor_holding(
            test_db, "P_INV_R", "INV_R1", d2, 6000.0,
            cost_per_share=1.0, market_value=6600.0, total_cost=6000.0, profit=600.0,
        )
        create_value_snapshot(test_db, "P_INV_R", d2, 6600.0, 6000.0, 1.1)

        resp = client.get("/api/portfolios/P_INV_R/investors", headers=admin_headers)
        item = resp.json()[0]
        # 持仓收益 = 在手份额浮动盈亏；累计收益 = 市值 + 赎回 − 申购（含已落袋）
        assert item["profit"] == 600.0
        assert item["cumulative_profit"] == 800.0   # 6600 + 4200 − 10000
        assert item["cumulative_profit"] != item["profit"]

    def test_investors_default_path_without_value_snapshot_degrades_cumulative(
        self, client, admin_headers, test_db,
    ):
        """#694：缺省最新日路径无市值快照 → 200 且 cumulative_profit 全 None"""
        create_portfolio(test_db, code="P_INV_D", status="active")
        create_investor(test_db, code="INV_D1", name="投资人H")
        d = date(2025, 4, 2)
        create_subscription(
            test_db, "P_INV_D", "INV_D1", "subscribe", amount=1000.0,
            apply_date=d, confirm_date=d, status="confirmed",
        )
        create_investor_holding(test_db, "P_INV_D", "INV_D1", d, 1000.0)

        resp = client.get("/api/portfolios/P_INV_D/investors", headers=admin_headers)
        assert resp.status_code == 200
        item = resp.json()[0]
        assert item["cumulative_profit"] is None
        assert item["ratio"] is None

    def test_investors_explicit_snapshot_date_strict_404(self, client, admin_headers, test_db):
        """#694：显式 snapshot_date 严格校验——无持仓行 404、无市值快照 404"""
        create_portfolio(test_db, code="P_INV_S", status="active")
        create_investor(test_db, code="INV_S1", name="投资人I")
        d = date(2025, 4, 2)
        resp = client.get(
            f"/api/portfolios/P_INV_S/investors?snapshot_date={d}", headers=admin_headers,
        )
        assert resp.status_code == 404
        assert "无投资人份额快照" in resp.json()["detail"]["message"]

        create_subscription(
            test_db, "P_INV_S", "INV_S1", "subscribe", amount=1000.0,
            apply_date=d, confirm_date=d, status="confirmed",
        )
        create_investor_holding(test_db, "P_INV_S", "INV_S1", d, 1000.0)
        # 有持仓行但无市值快照：strict 路径 NOT_FOUND 上抛不降级
        resp = client.get(
            f"/api/portfolios/P_INV_S/investors?snapshot_date={d}", headers=admin_headers,
        )
        assert resp.status_code == 404
        assert "无市值快照" in resp.json()["detail"]["message"]

        # 补市值快照后显式日期正常返回该日数据
        create_value_snapshot(test_db, "P_INV_S", d, 1000.0, 1000.0, 1.0)
        resp = client.get(
            f"/api/portfolios/P_INV_S/investors?snapshot_date={d}", headers=admin_headers,
        )
        assert resp.status_code == 200
        item = resp.json()[0]
        # 持仓行派生列 NULL → 市值按 0 计：累计 = 0 − 申购 1000
        assert item["cumulative_profit"] == -1000.0
        assert item["ratio"] == 1.0

    def test_investors_empty_without_holdings(self, client, admin_headers, test_db):
        """无投资人快照返回空列表"""
        create_portfolio(test_db, code="P_INV_E", status="draft")
        resp = client.get("/api/portfolios/P_INV_E/investors", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json() == []

    def test_investors_portfolio_not_found(self, client, admin_headers):
        """组合不存在返回 404"""
        resp = client.get("/api/portfolios/NO_SUCH/investors", headers=admin_headers)
        assert resp.status_code == 404


class TestPortfolioDisplayConfig:
    """组合级 display_config（issue #144 创建、#915 子集化）：持仓明细二级组合键维度子集配置"""

    def test_create_with_display_config(self, client, admin_headers):
        """创建时携带配置，GET 往返一致"""
        resp = client.post(
            "/api/portfolios",
            json={
                "code": "P_DC_C",
                "name": "配置组合",
                "display_config": {"ASSET_STOCK": "style"},
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] == {"ASSET_STOCK": "style"}
        detail = client.get("/api/portfolios/P_DC_C", headers=admin_headers)
        assert detail.json()["display_config"] == {"ASSET_STOCK": "style"}

    def test_put_display_config_roundtrip(self, client, admin_headers, test_db):
        """PUT 配置后 GET 返回一致"""
        create_portfolio(test_db, code="P_DC_U")
        resp = client.put(
            "/api/portfolios/P_DC_U",
            json={"display_config": {"ASSET_STOCK": "style", "ASSET_BOND": "region"}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] == {
            "ASSET_STOCK": "style",
            "ASSET_BOND": "region",
        }

    def test_put_null_clears_display_config(self, client, admin_headers, test_db):
        """显式传 null = 清空配置恢复默认"""
        create_portfolio(test_db, code="P_DC_N")
        client.put(
            "/api/portfolios/P_DC_N",
            json={"display_config": {"ASSET_STOCK": "style"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_N",
            json={"display_config": None},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] is None

    def test_put_empty_dict_normalized_to_null(self, client, admin_headers, test_db):
        """空对象 {} 归一为 NULL（与「未配置」保持单一表示）"""
        create_portfolio(test_db, code="P_DC_E")
        client.put(
            "/api/portfolios/P_DC_E",
            json={"display_config": {"ASSET_STOCK": "style"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_E",
            json={"display_config": {}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] is None
        detail = client.get("/api/portfolios/P_DC_E", headers=admin_headers)
        assert detail.json()["display_config"] is None

    def test_create_empty_dict_normalized_to_null(self, client, admin_headers):
        """创建时传 {} 同样归一为 NULL"""
        resp = client.post(
            "/api/portfolios",
            json={"code": "P_DC_EC", "name": "空配置组合", "display_config": {}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] is None

    def test_put_without_display_config_keeps_existing(
        self, client, admin_headers, test_db
    ):
        """不传 display_config 的 PUT 不改动既有配置（exclude_unset 语义）"""
        create_portfolio(test_db, code="P_DC_K")
        client.put(
            "/api/portfolios/P_DC_K",
            json={"display_config": {"ASSET_STOCK": "size"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_K",
            json={"name": "改名不动配置"},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "改名不动配置"
        assert resp.json()["display_config"] == {"ASSET_STOCK": "size"}

    def test_put_name_and_display_config_combined(self, client, admin_headers, test_db):
        """name + display_config 组合更新同时生效"""
        create_portfolio(test_db, code="P_DC_M")
        resp = client.put(
            "/api/portfolios/P_DC_M",
            json={"name": "组合更新", "display_config": {"ASSET_STOCK": "style"}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "组合更新"
        assert resp.json()["display_config"] == {"ASSET_STOCK": "style"}

    @pytest.mark.parametrize(
        "bad_config",
        [
            {"ASSET_STOCK": "duration"},       # 值未在规则矩阵登记
            {"ASSET_BOND": "style"},           # 债券无 style 规则行
            {"REGION_CN": "region"},           # key 非 asset_class 维度值
            {"NO_SUCH_CLASS": "region"},       # key 不存在
            {"ASSET_CASH": "region"},          # 现金大类无规则行，任何配置拒绝
        ],
    )
    def test_put_invalid_display_config_422(
        self, client, admin_headers, test_db, bad_config
    ):
        """非法配置返回 422 INVALID_DISPLAY_CONFIG"""
        create_portfolio(test_db, code="P_DC_BAD")
        resp = client.put(
            "/api/portfolios/P_DC_BAD",
            json={"display_config": bad_config},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_DISPLAY_CONFIG"

    def test_create_invalid_display_config_422(self, client, admin_headers):
        """创建时非法配置 422，且组合未落库"""
        resp = client.post(
            "/api/portfolios",
            json={
                "code": "P_DC_BAD_C",
                "name": "非法配置",
                "display_config": {"ASSET_CASH": "region"},
            },
            headers=admin_headers,
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_DISPLAY_CONFIG"
        gone = client.get("/api/portfolios/P_DC_BAD_C", headers=admin_headers)
        assert gone.status_code == 404

    def test_list_items_carry_display_config(self, client, admin_headers, test_db):
        """列表接口继承自动带出 display_config（已确认决策）"""
        create_portfolio(test_db, code="P_DC_L")
        client.put(
            "/api/portfolios/P_DC_L",
            json={"display_config": {"ASSET_STOCK": "style"}},
            headers=admin_headers,
        )
        resp = client.get("/api/portfolios", headers=admin_headers)
        assert resp.status_code == 200
        item = next(i for i in resp.json()["items"] if i["code"] == "P_DC_L")
        assert item["display_config"] == {"ASSET_STOCK": "style"}

    # ---- #915 维度子集组合键：多值形态（Q1=A 逗号分隔字符串） ----

    def test_put_multi_value_subset_roundtrip(self, client, admin_headers, test_db):
        """多值子集往返一致（股票/债券二维、商品单维）"""
        create_portfolio(test_db, code="P_DC_MV")
        config = {
            "ASSET_STOCK": "region,segment",
            "ASSET_BOND": "region,segment",
            "ASSET_COMMODITY": "segment",
        }
        resp = client.put(
            "/api/portfolios/P_DC_MV",
            json={"display_config": config},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] == config
        detail = client.get("/api/portfolios/P_DC_MV", headers=admin_headers)
        assert detail.json()["display_config"] == config

    def test_create_multi_value_subset_roundtrip(self, client, admin_headers):
        """创建时携带多值子集，GET 往返一致"""
        resp = client.post(
            "/api/portfolios",
            json={
                "code": "P_DC_MVC",
                "name": "多值配置组合",
                "display_config": {"ASSET_STOCK": "region,style,size,segment"},
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] == {
            "ASSET_STOCK": "region,style,size,segment"
        }

    @pytest.mark.parametrize(
        "raw,canonical",
        [
            ("segment,region", "region,segment"),
            ("segment,size,style,region", "region,style,size,segment"),
            (" region , segment ", "region,segment"),
            ("style", "style"),
        ],
    )
    def test_put_subset_normalized_to_canonical_order(
        self, client, admin_headers, test_db, raw, canonical
    ):
        """Q5：顺序无语义，入库归一为固定全序 region→style→size→segment；
        拆分项 strip 后归一，单值表示不变"""
        create_portfolio(test_db, code="P_DC_ORD")
        resp = client.put(
            "/api/portfolios/P_DC_ORD",
            json={"display_config": {"ASSET_STOCK": raw}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] == {"ASSET_STOCK": canonical}
        detail = client.get("/api/portfolios/P_DC_ORD", headers=admin_headers)
        assert detail.json()["display_config"] == {"ASSET_STOCK": canonical}

    def test_put_equivalent_orderings_store_identically(
        self, client, admin_headers, test_db
    ):
        """"segment,region" 与 "region,segment" 语义等价且落库同值"""
        create_portfolio(test_db, code="P_DC_EQ")
        first = client.put(
            "/api/portfolios/P_DC_EQ",
            json={"display_config": {"ASSET_STOCK": "segment,region"}},
            headers=admin_headers,
        )
        second = client.put(
            "/api/portfolios/P_DC_EQ",
            json={"display_config": {"ASSET_STOCK": "region,segment"}},
            headers=admin_headers,
        )
        assert first.status_code == second.status_code == 200
        assert first.json()["display_config"] == second.json()["display_config"]

    def test_put_multi_value_then_empty_dict_normalized_to_null(
        self, client, admin_headers, test_db
    ):
        """归一语义扩展到多值形态：{} → NULL"""
        create_portfolio(test_db, code="P_DC_MVE")
        client.put(
            "/api/portfolios/P_DC_MVE",
            json={"display_config": {"ASSET_STOCK": "region,segment"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_MVE",
            json={"display_config": {}},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] is None

    def test_put_multi_value_then_null_clears(self, client, admin_headers, test_db):
        """归一语义扩展到多值形态：显式 null 清空恢复默认"""
        create_portfolio(test_db, code="P_DC_MVN")
        client.put(
            "/api/portfolios/P_DC_MVN",
            json={"display_config": {"ASSET_STOCK": "region,segment"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_MVN",
            json={"display_config": None},
            headers=admin_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["display_config"] is None

    @pytest.mark.parametrize(
        "bad_value",
        [
            "",                        # 空串
            "   ",                     # 纯空白
            "region,",                 # 拆分后为空
            "region,,segment",         # 拆分后含空项
            "duration",                # 未知维度名
            "region,duration",         # 多值含未知维度名
            "region,region",           # 重复项
            "segment,region,segment",  # 多值重复项
        ],
    )
    def test_put_invalid_subset_422(self, client, admin_headers, test_db, bad_value):
        """非法子集值 422 INVALID_DISPLAY_CONFIG（§4.3 规则 2/3/5/6）"""
        create_portfolio(test_db, code="P_DC_SBAD")
        resp = client.put(
            "/api/portfolios/P_DC_SBAD",
            json={"display_config": {"ASSET_STOCK": bad_value}},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_DISPLAY_CONFIG"

    @pytest.mark.parametrize("bad_value", [123, ["region"], None, True])
    def test_put_non_string_value_rejected_zero_write(
        self, client, admin_headers, test_db, bad_value
    ):
        """非字符串值在 schema 层（Dict[str, str]，契约不变）即 422 拒绝、
        零写入；服务层纵深防御的 INVALID_DISPLAY_CONFIG 断言见下一条"""
        create_portfolio(test_db, code="P_DC_NS")
        client.put(
            "/api/portfolios/P_DC_NS",
            json={"display_config": {"ASSET_STOCK": "style"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_NS",
            json={"display_config": {"ASSET_STOCK": bad_value}},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        detail = client.get("/api/portfolios/P_DC_NS", headers=admin_headers)
        assert detail.json()["display_config"] == {"ASSET_STOCK": "style"}

    @pytest.mark.parametrize("bad_value", [123, ["region"], None, True])
    def test_validate_display_config_non_string_service_level(self, test_db, bad_value):
        """服务层对非字符串值抛 INVALID_DISPLAY_CONFIG（§4.3 规则 2；
        API 层由 schema 先拦，此路径覆盖绕过 schema 的内部调用方）"""
        from app.services.exceptions import BusinessError
        from app.services.portfolio_service import validate_display_config

        with pytest.raises(BusinessError) as excinfo:
            validate_display_config(test_db, {"ASSET_STOCK": bad_value})
        assert excinfo.value.code == "INVALID_DISPLAY_CONFIG"

    @pytest.mark.parametrize(
        "bad_config",
        [
            {"ASSET_BOND": "region,style"},      # 债券无 style 规则行
            {"ASSET_BOND": "style,region"},      # 同上（乱序不改变拒绝）
            {"ASSET_COMMODITY": "region"},       # 商品仅 segment 登记
            {"ASSET_CASH": "region,segment"},    # 现金任何非空配置拒绝
        ],
    )
    def test_put_unregistered_dim_in_subset_422(
        self, client, admin_headers, test_db, bad_config
    ):
        """子集每项必须在该大类规则矩阵登记（§4.3 规则 4）"""
        create_portfolio(test_db, code="P_DC_UR")
        resp = client.put(
            "/api/portfolios/P_DC_UR",
            json={"display_config": bad_config},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_DISPLAY_CONFIG"

    def test_put_invalid_subset_zero_write(self, client, admin_headers, test_db):
        """拒绝即零写入：既有配置保持原值（§7.2 第 4 条）"""
        create_portfolio(test_db, code="P_DC_ZW")
        client.put(
            "/api/portfolios/P_DC_ZW",
            json={"display_config": {"ASSET_STOCK": "style"}},
            headers=admin_headers,
        )
        resp = client.put(
            "/api/portfolios/P_DC_ZW",
            json={"display_config": {"ASSET_STOCK": "region,region"}},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        test_db.expire_all()
        row = test_db.query(Portfolio).filter(Portfolio.code == "P_DC_ZW").first()
        assert row.display_config == {"ASSET_STOCK": "style"}
        detail = client.get("/api/portfolios/P_DC_ZW", headers=admin_headers)
        assert detail.json()["display_config"] == {"ASSET_STOCK": "style"}


class TestPortfolioUpdateNullGuard:
    """PUT 显式 null 收口（#579 口径 A，与 #573 同口径）：
    name / auto_snapshot_enabled 拒绝（NOT NULL 列，修复前被 `is not None` 静默
    跳过、恒 no-op）；description 进 allow（列可空且响应 Optional，null = 清空，
    修复「恒无法清空」缺口）；display_config 的 None=清空 是 #144 既定语义
    （回归由 TestPortfolioDisplayConfig::test_put_null_clears_display_config 持有）"""

    def test_update_explicit_null_name_rejected(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="P_NG1", name="原名称")
        resp = client.put(
            "/api/portfolios/P_NG1", json={"name": None}, headers=admin_headers
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_PARAM"
        assert "name" in resp.json()["detail"]["message"]
        # 拒绝即零写入：行保持原值且仍可读
        test_db.expire_all()
        row = test_db.query(Portfolio).filter(Portfolio.code == "P_NG1").first()
        assert row.name == "原名称"
        assert client.get("/api/portfolios/P_NG1", headers=admin_headers).status_code == 200

    def test_update_explicit_null_auto_snapshot_rejected(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="P_NG2")
        resp = client.put(
            "/api/portfolios/P_NG2",
            json={"auto_snapshot_enabled": None},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_PARAM"
        assert "auto_snapshot_enabled" in resp.json()["detail"]["message"]

    def test_update_mixed_null_rejects_only_non_allow_field(self, client, admin_headers, test_db):
        """allow 口径：description 放行、name 拒绝——报错只点名不可为空的字段"""
        create_portfolio(test_db, code="P_NG3", name="混合")
        resp = client.put(
            "/api/portfolios/P_NG3",
            json={"name": None, "description": None},
            headers=admin_headers,
        )
        assert resp.status_code == 422
        detail = resp.json()["detail"]
        assert detail["error"] == "INVALID_PARAM"
        assert detail["message"] == "字段不可为空: name"
        # 拒绝即零写入：description 也不被部分应用
        test_db.expire_all()
        row = test_db.query(Portfolio).filter(Portfolio.code == "P_NG3").first()
        assert row.description == "测试"

    def test_update_null_description_clears(self, client, admin_headers, test_db):
        """allow 例外：显式 null = 清空描述（修复前 `is not None` 跳过、恒无法清空）"""
        create_portfolio(test_db, code="P_NG4", name="清空测试")
        resp = client.put(
            "/api/portfolios/P_NG4", json={"description": None}, headers=admin_headers
        )
        assert resp.status_code == 200, resp.json()
        assert resp.json()["description"] is None
        test_db.expire_all()
        row = test_db.query(Portfolio).filter(Portfolio.code == "P_NG4").first()
        assert row.description is None
        # 清空后仍可读（响应 Optional，无 #573 式序列化 500）
        assert client.get("/api/portfolios/P_NG4", headers=admin_headers).status_code == 200

    def test_update_omitted_description_unchanged(self, client, admin_headers, test_db):
        """不传 = 不动：哨兵接入后不得退化为「缺省即清空」"""
        create_portfolio(test_db, code="P_NG5", name="不传测试")
        resp = client.put(
            "/api/portfolios/P_NG5", json={"name": "改名"}, headers=admin_headers
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "改名"
        assert resp.json()["description"] == "测试"  # factory 默认值未被误清
