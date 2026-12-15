"""#595：持仓聚合 API（组合详情页「按产品 / 按平台」双视图）。

覆盖：跨平台聚合与平台切片、现金聚合卡、在途计入总市值但不出卡、
#598 累计收益三粒度接入与无市值快照降级（其余字段不受影响）、过滤规则、
双日 daily_profit 跨平台求和、LOF 一码多市场独立成卡（#461）、行级缺成本
时持有收益整体置 None、INVALID_AMOUNT 存量数据错误原样 422、
空组合 / 未知组合 / viewer 读权限、显式 snapshot_date 查询参数（#672：
有效历史日返回该日数据、无数据日 404、格式非法 422、缺省仍取最新日）。
"""

import pytest
from datetime import date
from decimal import Decimal

from tests.factories import (
    create_platform,
    create_portfolio,
    create_position_snapshot,
    create_product,
    create_price_record,
    create_trade,
    create_value_snapshot,
)

D0 = date(2025, 11, 2)
D1 = date(2025, 11, 3)
D2 = date(2025, 11, 4)
D3_FUTURE = date(2025, 11, 5)
PORT = "HAGG_PORT"
PA, PB = "HAGG_A", "HAGG_B"
F1, F1M = "HAGG_F1", "CN_OTC"
F2, F2M = "HAGG_F2", "CN_EXCHANGE"
SD_PORT, SD_PLAT = "HAGG_SD", "HAGG_SD_PLAT"


@pytest.fixture
def base_portfolio(test_db):
    """两平台三产品（含现金）+ 在途行，最新快照日 D1，带市值快照与确认交易。

    F1 跨平台：A(120, 100份@1.0) + B(60, 50份@1.0)；F2 仅 A(300, 200份@2.0)；
    CASH：A 1000 + B 500；IN_TRANSIT_BUY A 300（计入总市值、不出产品卡）。
    总市值 2280。confirmed 买入：F1/A 100、F1/B 50、F2/A 400（confirm_date=D1）。
    """
    create_portfolio(test_db, code=PORT, status="active")
    create_platform(test_db, code=PA, name="平台A")
    create_platform(test_db, code=PB, name="平台B")
    create_product(test_db, code=F1, market=F1M, name="聚合基金一号")
    create_product(test_db, code=F2, market=F2M, name="聚合基金二号", product_type="ETF")

    create_position_snapshot(
        test_db, PORT, F1, F1M, snapshot_date=D1, shares=100.0, cost_price=1.0,
        unit_price=1.2, market_value=120.0, platform_code=PA,
    )
    create_position_snapshot(
        test_db, PORT, F1, F1M, snapshot_date=D1, shares=50.0, cost_price=1.0,
        unit_price=1.2, market_value=60.0, platform_code=PB,
    )
    create_position_snapshot(
        test_db, PORT, F2, F2M, snapshot_date=D1, shares=200.0, cost_price=2.0,
        unit_price=1.5, market_value=300.0, platform_code=PA,
    )
    create_position_snapshot(
        test_db, PORT, "CASH", "", snapshot_date=D1, cash_amount=1000.0,
        unit_price=None, cost_price=None, market_value=1000.0, platform_code=PA,
    )
    create_position_snapshot(
        test_db, PORT, "CASH", "", snapshot_date=D1, cash_amount=500.0,
        unit_price=None, cost_price=None, market_value=500.0, platform_code=PB,
    )
    create_position_snapshot(
        test_db, PORT, "IN_TRANSIT_BUY", "", snapshot_date=D1, cash_amount=300.0,
        unit_price=None, cost_price=None, market_value=300.0, platform_code=PA,
    )
    create_value_snapshot(
        test_db, portfolio_code=PORT, snapshot_date=D1,
        total_value=2280.0, total_shares=2280.0, unit_price=1.0,
    )
    for product, market, platform, actual in (
        (F1, F1M, PA, 100.0), (F1, F1M, PB, 50.0), (F2, F2M, PA, 400.0),
    ):
        create_trade(
            test_db, portfolio_code=PORT, product_code=product, market=market,
            platform_code=platform, trade_type="buy", status="confirmed",
            trade_date=D1, confirm_date=D1, amount=actual, actual_amount=actual,
        )
    # 双层账本闭环：申购存入（sub_ 前缀 CASH buy）+ 调仓买入扣款（rebal_ 前缀
    # CASH sell）配对腿，使现金累计收益口径 ≈ 0（与生产写入方形态一致）。
    for platform, deposit, outflow in ((PA, 1500.0, 500.0), (PB, 550.0, 50.0)):
        create_trade(
            test_db, portfolio_code=PORT, product_code="CASH", market="",
            platform_code=platform, trade_type="buy", status="confirmed",
            trade_date=D1, confirm_date=D1, amount=deposit, actual_amount=deposit,
            transfer_group=f"sub_hagg_{platform}",
        )
        create_trade(
            test_db, portfolio_code=PORT, product_code="CASH", market="",
            platform_code=platform, trade_type="sell", status="confirmed",
            trade_date=D1, confirm_date=D1, amount=outflow, actual_amount=outflow,
            transfer_group=f"rebal_hagg_{platform}",
        )
    return PORT


@pytest.fixture
def two_day_portfolio(test_db):
    """#672 独立组合：D1/D2 两日各有持仓行 + 市值快照 + confirmed 买入。

    D1：F1 100 份、市值 100、当日 confirmed 买入 100 → 累计收益 0；
    D2：F1 150 份、市值 165、当日再 confirmed 买入 50 → 累计收益 165−150=15。
    两日市值与累计收益均可区分，且 D0（首快照前一日）无任何数据。
    """
    create_portfolio(test_db, code=SD_PORT, status="active")
    create_platform(test_db, code=SD_PLAT)
    create_product(test_db, code=F1, market=F1M)
    for day, shares, mv, unit in ((D1, 100.0, 100.0, 1.0), (D2, 150.0, 165.0, 1.1)):
        create_position_snapshot(
            test_db, SD_PORT, F1, F1M, snapshot_date=day, shares=shares,
            cost_price=1.0, unit_price=unit, market_value=mv,
            platform_code=SD_PLAT,
        )
        create_value_snapshot(
            test_db, portfolio_code=SD_PORT, snapshot_date=day,
            total_value=mv, total_shares=mv, unit_price=1.0,
        )
    for day, amount in ((D1, 100.0), (D2, 50.0)):
        create_trade(
            test_db, portfolio_code=SD_PORT, product_code=F1, market=F1M,
            platform_code=SD_PLAT, trade_type="buy", status="confirmed",
            trade_date=day, confirm_date=day, amount=amount, actual_amount=amount,
        )
    return SD_PORT


def _by_product(client, headers, code=PORT, snapshot_date=None, return_period=None):
    params = {}
    if snapshot_date:
        params["snapshot_date"] = snapshot_date.isoformat()
    if return_period:
        params["return_period"] = return_period
    resp = client.get(f"/api/positions/portfolio/{code}/holdings/by-product",
                      headers=headers, params=params)
    assert resp.status_code == 200
    return resp.json()


def _by_platform(client, headers, code=PORT, snapshot_date=None):
    params = {"snapshot_date": snapshot_date.isoformat()} if snapshot_date else None
    resp = client.get(f"/api/positions/portfolio/{code}/holdings/by-platform",
                      headers=headers, params=params)
    assert resp.status_code == 200
    return resp.json()


class TestByProduct:
    def test_aggregates_across_platforms_with_slices(
        self, client, admin_headers, base_portfolio
    ):
        data = _by_product(client, admin_headers)
        assert data["portfolio_code"] == PORT
        assert data["snapshot_date"] == str(D1)
        assert data["total_market_value"] == 2280.0
        # 排序：市值降序 CASH(1500) > F2(300) > F1(180)
        assert [p["product_code"] for p in data["products"]] == ["CASH", F2, F1]

        f1 = data["products"][2]
        assert f1["market"] == F1M
        assert f1["product_name"] == "聚合基金一号"
        assert f1["market_value"] == 180.0
        assert f1["shares"] == 150.0
        assert f1["cash_amount"] is None
        assert f1["holding_profit"] == 30.0          # 180 − 150×1.0
        assert f1["holding_profit_percent"] == 20.0  # 30/150
        assert f1["ratio"] == 0.0789                 # 180/2280
        assert f1["cumulative_profit"] == 30.0       # #598：180 − 150
        # 维度元数据（create_product 默认字典值）
        assert f1["asset_class_code"] == "ASSET_STOCK"
        assert f1["asset_class_name"] == "股票"
        assert f1["region_name"] == "中国"
        # 平台切片（按市值降序：A 120 → B 60）
        assert [(s["platform_code"], s["market_value"]) for s in f1["platforms"]] == [
            (PA, 120.0), (PB, 60.0),
        ]
        assert f1["platforms"][0]["platform_name"] == "平台A"
        assert f1["platforms"][0]["shares"] == 100.0
        assert f1["platforms"][0]["holding_profit"] == 20.0
        assert f1["platforms"][0]["cumulative_profit"] == 20.0   # 120 − 100
        assert f1["platforms"][0]["daily_profit"] is None         # 首日无日收益
        assert f1["platforms"][0]["ratio_in_product"] == 0.6667  # 120/180
        assert f1["platforms"][1]["cumulative_profit"] == 10.0   # 60 − 50
        assert f1["platforms"][1]["ratio_in_product"] == 0.3333

        f2 = data["products"][1]
        assert f2["market_value"] == 300.0
        assert f2["holding_profit"] == -100.0        # 300 − 200×2.0
        assert f2["holding_profit_percent"] == -25.0
        assert f2["cumulative_profit"] == -100.0     # 300 − 400

    def test_cash_aggregate_card(self, client, admin_headers, base_portfolio):
        data = _by_product(client, admin_headers)
        cash = data["products"][0]
        assert cash["product_code"] == "CASH"
        assert cash["market"] == ""
        assert cash["market_value"] == 1500.0
        assert cash["shares"] is None
        assert cash["cash_amount"] == 1500.0
        assert cash["ratio"] == 0.6579               # 1500/2280
        assert cash["asset_class_code"] == "ASSET_CASH"
        assert cash["holding_profit"] == 0.0         # 存入/扣款闭环后现金收益 ≈ 0
        assert cash["cumulative_profit"] == 0.0      # 1500 − 净存入 1500（#598）
        assert [(s["platform_code"], s["cash_amount"]) for s in cash["platforms"]] == [
            (PA, 1000.0), (PB, 500.0),
        ]

    def test_in_transit_excluded_from_cards_but_counted_in_total(
        self, client, admin_headers, base_portfolio
    ):
        data = _by_product(client, admin_headers)
        codes = {p["product_code"] for p in data["products"]}
        assert "IN_TRANSIT_BUY" not in codes
        assert data["total_market_value"] == 2280.0  # 含在途 300
        assert data["in_transit_market_value"] == 300.0  # 单独发布，供前端在途聚合卡

    def test_cumulative_none_without_value_snapshot(
        self, client, admin_headers, test_db, base_portfolio, caplog
    ):
        # 删掉市值快照后累计收益降级 None，视图其余字段不受影响；
        # 该降级不是哑的——#672 S1：非 strict 路径记 WARNING（含组合码与日期）
        import logging
        from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
        test_db.query(PortfolioValueSnapshot).filter(
            PortfolioValueSnapshot.portfolio_code == PORT
        ).delete()
        test_db.commit()
        with caplog.at_level(logging.WARNING):
            data = _by_product(client, admin_headers)
        assert f"组合 {PORT} 在 {D1} 有持仓行但无组合市值快照" in caplog.text
        assert data["total_market_value"] == 2280.0
        f1 = next(p for p in data["products"] if p["product_code"] == F1)
        assert f1["holding_profit"] == 30.0       # 持有收益不受降级影响
        assert f1["ratio"] == 0.0789              # 占比不受降级影响
        assert f1["daily_profit"] is None
        for p in data["products"]:
            assert p["cumulative_profit"] is None
            for s in p["platforms"]:
                assert s["cumulative_profit"] is None

    def test_invalid_amount_propagates_as_422(
        self, client, admin_headers, test_db, base_portfolio
    ):
        """存量 confirmed 交易缺 actual_amount：累计收益不吞错，原样 422。"""
        create_trade(
            test_db, portfolio_code=PORT, product_code=F1, market=F1M,
            platform_code=PA, trade_type="buy", status="confirmed",
            trade_date=D1, confirm_date=D1, amount=100.0, actual_amount=None,
        )
        for path in ("by-product", "by-platform"):
            resp = client.get(
                f"/api/positions/portfolio/{PORT}/holdings/{path}",
                headers=admin_headers,
            )
            assert resp.status_code == 422
            assert resp.json()["detail"]["error"] == "INVALID_AMOUNT"

    def test_zero_value_and_zero_shares_filtered(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="HAGG_Z", status="active")
        create_platform(test_db, code="HAGG_Z_PLAT")
        create_product(test_db, code=F1, market=F1M)
        create_product(test_db, code=F2, market=F2M, product_type="ETF")
        # 市值 0 的基金行、份额 0 但市值非 0 的脏数据行、市值 0 的现金行 → 全部不展示
        create_position_snapshot(
            test_db, "HAGG_Z", F1, F1M, snapshot_date=D1, shares=0.0,
            cost_price=1.0, market_value=0.0, platform_code="HAGG_Z_PLAT",
        )
        create_position_snapshot(
            test_db, "HAGG_Z", F2, F2M, snapshot_date=D1, shares=0.0,
            cost_price=1.0, market_value=100.0, platform_code="HAGG_Z_PLAT",
        )
        create_position_snapshot(
            test_db, "HAGG_Z", "CASH", "", snapshot_date=D1, cash_amount=0.0,
            unit_price=None, cost_price=None, market_value=0.0,
            platform_code="HAGG_Z_PLAT",
        )
        data = _by_product(client, admin_headers, code="HAGG_Z")
        assert data["products"] == []
        assert data["total_market_value"] == 100.0

    def test_lof_one_code_multi_market_kept_separate(
        self, client, admin_headers, test_db
    ):
        """LOF 一码多市场（#461）：两市场各自成卡，不跨市场聚合/摊派。"""
        create_portfolio(test_db, code="HAGG_LOF", status="active")
        create_platform(test_db, code="HAGG_LOF_PLAT")
        create_product(test_db, code="HAGG_LOF_F", market="CN_OTC",
                       name="LOF场外", product_type="LOF")
        create_product(test_db, code="HAGG_LOF_F", market="CN_EXCHANGE",
                       name="LOF场内", product_type="LOF")
        create_position_snapshot(
            test_db, "HAGG_LOF", "HAGG_LOF_F", "CN_OTC", snapshot_date=D1,
            shares=100.0, cost_price=1.0, unit_price=1.0, market_value=100.0,
            platform_code="HAGG_LOF_PLAT",
        )
        create_position_snapshot(
            test_db, "HAGG_LOF", "HAGG_LOF_F", "CN_EXCHANGE", snapshot_date=D1,
            shares=200.0, cost_price=2.0, unit_price=2.0, market_value=400.0,
            platform_code="HAGG_LOF_PLAT",
        )
        data = _by_product(client, admin_headers, code="HAGG_LOF")
        cards = {p["market"]: p for p in data["products"]}
        assert set(cards) == {"CN_OTC", "CN_EXCHANGE"}  # 错误实现会合成一张卡
        assert cards["CN_OTC"]["market_value"] == 100.0
        assert cards["CN_EXCHANGE"]["market_value"] == 400.0
        assert cards["CN_OTC"]["shares"] == 100.0
        assert cards["CN_EXCHANGE"]["shares"] == 200.0
        plat = _by_platform(client, admin_headers, code="HAGG_LOF")
        assert plat["platforms"][0]["product_count"] == 2

    def test_row_missing_cost_nones_profit(self, client, admin_headers, test_db):
        """行级缺成本价：产品卡/切片/平台卡的持有收益整体置 None，不发布部分和。"""
        create_portfolio(test_db, code="HAGG_NC", status="active")
        create_platform(test_db, code="HAGG_NC_A")
        create_platform(test_db, code="HAGG_NC_B")
        create_product(test_db, code=F1, market=F1M)
        create_position_snapshot(
            test_db, "HAGG_NC", F1, F1M, snapshot_date=D1, shares=100.0,
            cost_price=None, unit_price=1.2, market_value=120.0,
            platform_code="HAGG_NC_A",
        )
        create_position_snapshot(
            test_db, "HAGG_NC", F1, F1M, snapshot_date=D1, shares=50.0,
            cost_price=1.0, unit_price=1.2, market_value=60.0,
            platform_code="HAGG_NC_B",
        )
        data = _by_product(client, admin_headers, code="HAGG_NC")
        f1 = data["products"][0]
        assert f1["market_value"] == 180.0           # 市值仍完整合计
        assert f1["shares"] == 150.0
        assert f1["holding_profit"] is None          # 不发布只含 B 平台的部分和
        assert f1["holding_profit_percent"] is None
        slices = {s["platform_code"]: s for s in f1["platforms"]}
        assert slices["HAGG_NC_A"]["holding_profit"] is None
        assert slices["HAGG_NC_B"]["holding_profit"] == 10.0  # 60 − 50×1.0
        plat = _by_platform(client, admin_headers, code="HAGG_NC")
        plats = {p["platform_code"]: p for p in plat["platforms"]}
        assert plats["HAGG_NC_A"]["holding_profit"] is None
        assert plats["HAGG_NC_B"]["holding_profit"] == 10.0

    def test_daily_profit_aggregated_on_second_day(
        self, client, admin_headers, test_db
    ):
        create_portfolio(test_db, code="HAGG_D", status="active")
        create_platform(test_db, code="HAGG_D_PLAT")
        create_platform(test_db, code="HAGG_D_PLAT2")
        create_product(test_db, code=F1, market=F1M)
        # 跨平台两行：「取首行代替求和」的实现过不了下面的合计断言
        for day, mv1, mv2 in ((D1, 100.0, 50.0), (D2, 110.0, 55.0)):
            create_position_snapshot(
                test_db, "HAGG_D", F1, F1M, snapshot_date=day, shares=100.0,
                cost_price=1.0, unit_price=1.0, market_value=mv1,
                platform_code="HAGG_D_PLAT",
            )
            create_position_snapshot(
                test_db, "HAGG_D", F1, F1M, snapshot_date=day, shares=50.0,
                cost_price=1.0, unit_price=1.0, market_value=mv2,
                platform_code="HAGG_D_PLAT2",
            )
        data = _by_product(client, admin_headers, code="HAGG_D")
        assert data["snapshot_date"] == str(D2)
        f1 = data["products"][0]
        assert f1["market_value"] == 165.0
        assert f1["daily_profit"] == 15.0            # (110−100) + (55−50)
        # #595 步骤④：平台切片也需 daily_profit（精确派生，非估算）
        slices = {s["platform_code"]: s for s in f1["platforms"]}
        assert slices["HAGG_D_PLAT"]["daily_profit"] == 10.0   # 110−100
        assert slices["HAGG_D_PLAT2"]["daily_profit"] == 5.0   # 55−50

    def test_empty_portfolio_returns_empty(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="HAGG_E", status="active")
        data = _by_product(client, admin_headers, code="HAGG_E")
        assert data["snapshot_date"] is None
        assert data["total_market_value"] == 0.0
        assert data["in_transit_market_value"] == 0.0
        assert data["products"] == []

    def test_unknown_portfolio_404(self, client, admin_headers, test_db):
        resp = client.get("/api/positions/portfolio/HAGG_NOPE/holdings/by-product",
                          headers=admin_headers)
        assert resp.status_code == 404

    def test_viewer_can_read(self, client, viewer_headers, base_portfolio):
        resp = client.get(f"/api/positions/portfolio/{PORT}/holdings/by-product",
                          headers=viewer_headers)
        assert resp.status_code == 200

    def test_product_interval_return_daily_change_and_cash_not_applicable(
        self, client, admin_headers, test_db, base_portfolio
    ):
        # 行情锚点独立于持仓快照日 D1：用 2026 年行情验证两个日期不混用。
        for day, nav, pct in (
            (date(2025, 12, 1), "1.9000", None),
            (date(2025, 12, 15), "2.0000", None),
            (date(2026, 1, 2), "2.2000", 1.2345),
        ):
            record = create_price_record(test_db, F1, F1M, day, float(nav))
            record.accumulated_nav = Decimal(nav)
            record.pct_change = Decimal(str(pct)) if pct is not None else None
            test_db.commit()

        data = _by_product(client, admin_headers)
        assert data["return_period"] == "y1"
        f1 = next(p for p in data["products"] if p["product_code"] == F1)
        # y1 要求覆盖一年窗口；最新行情不足一年时显式历史不足，不能显示 0。
        assert f1["interval_return"] is None
        assert f1["return_reason"] == "history_insufficient"
        assert f1["return_as_of"] == "2026-01-02"
        assert f1["latest_value_date"] == "2026-01-02"
        assert f1["daily_change_percent"] == 1.2345
        assert f1["nav_lag_days"] == 0
        assert f1["return_basis"] == "accumulated"

        m1 = _by_product(client, admin_headers, return_period="m1")
        f1_m1 = next(p for p in m1["products"] if p["product_code"] == F1)
        assert m1["return_period"] == "m1"
        assert f1_m1["interval_return"] == 10.0
        assert f1_m1["return_reason"] is None
        assert f1_m1["daily_change_percent"] == 1.2345

        cash = next(p for p in data["products"] if p["product_code"] == "CASH")
        assert cash["interval_return"] is None
        assert cash["return_reason"] == "not_applicable"
        assert cash["daily_change_percent"] is None

    def test_ytd_clips_to_first_nav_and_all_five_periods_are_accepted(
        self, client, admin_headers, test_db, base_portfolio
    ):
        record = create_price_record(
            test_db, F1, F1M, date(2026, 1, 2), 2.0,
        )
        record.accumulated_nav = Decimal("2")
        latest = create_price_record(
            test_db, F1, F1M, date(2026, 12, 1), 2.4,
        )
        latest.accumulated_nav = Decimal("2.4")
        test_db.commit()

        for period in ("m1", "m3", "y1", "y3", "ytd"):
            resp = client.get(
                f"/api/positions/portfolio/{PORT}/holdings/by-product",
                headers=admin_headers, params={"return_period": period},
            )
            assert resp.status_code == 200
            assert resp.json()["return_period"] == period

        ytd = _by_product(client, admin_headers, return_period="ytd")
        f1 = next(p for p in ytd["products"] if p["product_code"] == F1)
        assert f1["interval_return"] == 20.0
        assert f1["return_reason"] is None

        invalid = client.get(
            f"/api/positions/portfolio/{PORT}/holdings/by-product",
            headers=admin_headers, params={"return_period": "m6"},
        )
        assert invalid.status_code == 422

    def test_invalid_nav_base_is_explicit_reason_not_zero(
        self, client, admin_headers, test_db, base_portfolio
    ):
        for day, nav in (
            (date(2022, 12, 1), "0"),
            (date(2025, 12, 1), "0"),
            (date(2025, 12, 2), "2"),
        ):
            record = create_price_record(test_db, F1, F1M, day, 1.0)
            record.accumulated_nav = Decimal(nav)
        test_db.commit()

        data = _by_product(client, admin_headers, return_period="y1")
        f1 = next(p for p in data["products"] if p["product_code"] == F1)
        assert f1["interval_return"] is None
        assert f1["return_reason"] == "invalid_base"


class TestByPlatform:
    def test_platform_aggregates(self, client, admin_headers, base_portfolio):
        data = _by_platform(client, admin_headers)
        assert data["snapshot_date"] == str(D1)
        assert data["total_market_value"] == 2280.0
        # 排序：市值降序 A(1720，含在途 300) > B(560)
        assert [p["platform_code"] for p in data["platforms"]] == [PA, PB]

        a = data["platforms"][0]
        assert a["platform_name"] == "平台A"
        assert a["platform_type"] == "第三方平台"     # 与 platform 表映射一致
        assert a["market_value"] == 1720.0
        assert a["cash_balance"] == 1000.0
        assert a["in_transit_market_value"] == 300.0  # 本平台在途（#641）
        assert a["product_count"] == 2               # 只计非现金非在途（F1、F2）
        assert a["holding_profit"] == -80.0          # 20 + (−100) + 现金 0
        assert a["cumulative_profit"] == -80.0       # 20 − 100 + 现金 0
        assert a["ratio"] == 0.7544                  # 1720/2280

        b = data["platforms"][1]
        assert b["market_value"] == 560.0
        assert b["cash_balance"] == 500.0
        # B2 反例的关键断言（#641）：无在途的平台是 0.0——有值且为 0，
        # 不是 None、不是缺字段，消费方无需判空也不会借组合级的数
        assert b["in_transit_market_value"] == 0.0
        assert b["product_count"] == 1
        assert b["holding_profit"] == 10.0
        assert b["cumulative_profit"] == 10.0        # 10 + 现金 0
        assert b["ratio"] == 0.2456

    def test_platform_in_transit_sums_to_portfolio_level(
        self, client, admin_headers, base_portfolio
    ):
        """Σ(平台级在途) == 组合级 in_transit_market_value（#641 两粒度一致性）"""
        by_platform = _by_platform(client, admin_headers)
        by_product = _by_product(client, admin_headers)
        platform_sum = sum(
            p["in_transit_market_value"] for p in by_platform["platforms"]
        )
        assert platform_sum == by_product["in_transit_market_value"] == 300.0

    def test_cumulative_none_without_value_snapshot(
        self, client, admin_headers, test_db, base_portfolio, caplog
    ):
        import logging
        from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
        test_db.query(PortfolioValueSnapshot).filter(
            PortfolioValueSnapshot.portfolio_code == PORT
        ).delete()
        test_db.commit()
        with caplog.at_level(logging.WARNING):
            data = _by_platform(client, admin_headers)
        assert f"组合 {PORT} 在 {D1} 有持仓行但无组合市值快照" in caplog.text
        a = next(p for p in data["platforms"] if p["platform_code"] == PA)
        assert a["holding_profit"] == -80.0          # 持有收益不受降级影响
        for p in data["platforms"]:
            assert p["cumulative_profit"] is None
            assert p["market_value"] > 0

    def test_zero_value_platform_filtered(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="HAGG_ZP", status="active")
        create_platform(test_db, code="HAGG_ZP_A")
        create_platform(test_db, code="HAGG_ZP_B")
        create_product(test_db, code=F1, market=F1M)
        create_position_snapshot(
            test_db, "HAGG_ZP", "CASH", "", snapshot_date=D1, cash_amount=0.0,
            unit_price=None, cost_price=None, market_value=0.0,
            platform_code="HAGG_ZP_A",
        )
        create_position_snapshot(
            test_db, "HAGG_ZP", F1, F1M, snapshot_date=D1, shares=100.0,
            cost_price=1.0, market_value=120.0, platform_code="HAGG_ZP_B",
        )
        data = _by_platform(client, admin_headers, code="HAGG_ZP")
        assert [p["platform_code"] for p in data["platforms"]] == ["HAGG_ZP_B"]

    def test_empty_portfolio_returns_empty(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="HAGG_EP", status="active")
        data = _by_platform(client, admin_headers, code="HAGG_EP")
        assert data["snapshot_date"] is None
        assert data["total_market_value"] == 0.0
        assert data["platforms"] == []

    def test_unknown_portfolio_404(self, client, admin_headers, test_db):
        resp = client.get("/api/positions/portfolio/HAGG_NOPE/holdings/by-platform",
                          headers=admin_headers)
        assert resp.status_code == 404

    def test_viewer_can_read(self, client, viewer_headers, base_portfolio):
        resp = client.get(f"/api/positions/portfolio/{PORT}/holdings/by-platform",
                          headers=viewer_headers)
        assert resp.status_code == 200


class TestExplicitSnapshotDate:
    """#672：显式 snapshot_date 返回该日数据；无数据日 404；格式非法 422；缺省仍取最新日。"""

    def test_by_product_valid_history_date(self, client, admin_headers, two_day_portfolio):
        data = _by_product(client, admin_headers, code=SD_PORT, snapshot_date=D1)
        assert data["snapshot_date"] == str(D1)
        assert data["total_market_value"] == 100.0
        f1 = data["products"][0]
        assert f1["market_value"] == 100.0
        assert f1["shares"] == 100.0
        assert f1["cumulative_profit"] == 0.0   # 截至 D1：100 − 100，不含 D2 流水
        # S7：历史日的当日收益基准是**行级**前一日，不是组合最新日——
        # D1 是首快照日、无前日基准；若基准被改成组合级最新日会在此翻红
        assert f1["daily_profit"] is None

    def test_by_product_explicit_latest_equals_default(
        self, client, admin_headers, two_day_portfolio
    ):
        # 钉「显式最新日 == 缺省」的一致性（修复前参数被忽略时两者也同源，
        # 本用例防的是日后把显式分支改出不同结果）
        default = _by_product(client, admin_headers, code=SD_PORT)
        explicit = _by_product(client, admin_headers, code=SD_PORT, snapshot_date=D2)
        assert default == explicit
        assert default["snapshot_date"] == str(D2)

    def test_by_platform_default_returns_latest_and_explicit_equals_default(
        self, client, admin_headers, two_day_portfolio
    ):
        default = _by_platform(client, admin_headers, code=SD_PORT)
        assert default["snapshot_date"] == str(D2)
        assert default["total_market_value"] == 165.0
        plat = default["platforms"][0]
        assert plat["cumulative_profit"] == 15.0   # 165 − 150
        explicit = _by_platform(client, admin_headers, code=SD_PORT, snapshot_date=D2)
        assert default == explicit

    def test_by_product_default_returns_latest(self, client, admin_headers, two_day_portfolio):
        data = _by_product(client, admin_headers, code=SD_PORT)
        assert data["snapshot_date"] == str(D2)
        assert data["total_market_value"] == 165.0
        f1 = data["products"][0]
        assert f1["cumulative_profit"] == 15.0  # 165 − 150

    def test_by_product_date_before_first_snapshot_404(
        self, client, admin_headers, two_day_portfolio
    ):
        resp = client.get(
            f"/api/positions/portfolio/{SD_PORT}/holdings/by-product",
            headers=admin_headers, params={"snapshot_date": str(D0)},
        )
        assert resp.status_code == 404
        detail = resp.json()["detail"]
        assert detail["error"] == "NOT_FOUND"
        assert SD_PORT in detail["message"]
        assert str(D0) in detail["message"]

    def test_by_platform_valid_history_date(self, client, admin_headers, two_day_portfolio):
        data = _by_platform(client, admin_headers, code=SD_PORT, snapshot_date=D1)
        assert data["snapshot_date"] == str(D1)
        assert data["total_market_value"] == 100.0
        plat = data["platforms"][0]
        assert plat["platform_code"] == SD_PLAT
        assert plat["market_value"] == 100.0
        assert plat["cumulative_profit"] == 0.0

    def test_by_platform_date_before_first_snapshot_404(
        self, client, admin_headers, two_day_portfolio
    ):
        resp = client.get(
            f"/api/positions/portfolio/{SD_PORT}/holdings/by-platform",
            headers=admin_headers, params={"snapshot_date": str(D0)},
        )
        assert resp.status_code == 404
        detail = resp.json()["detail"]
        assert detail["error"] == "NOT_FOUND"
        assert SD_PORT in detail["message"]
        assert str(D0) in detail["message"]

    def test_explicit_date_without_value_snapshot_404(
        self, client, admin_headers, test_db, base_portfolio
    ):
        """有持仓行但无市值快照：strict 模式下 NotFoundError 上抛，不降级 None。

        与既有 TestByProduct::test_cumulative_none_without_value_snapshot /
        TestByPlatform::test_cumulative_none_without_value_snapshot（缺省路径降级）对照。
        """
        from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
        test_db.query(PortfolioValueSnapshot).filter(
            PortfolioValueSnapshot.portfolio_code == PORT
        ).delete()
        test_db.commit()
        for path in ("by-product", "by-platform"):
            resp = client.get(
                f"/api/positions/portfolio/{PORT}/holdings/{path}",
                headers=admin_headers, params={"snapshot_date": str(D1)},
            )
            assert resp.status_code == 404
            detail = resp.json()["detail"]
            assert detail["error"] == "NOT_FOUND"
            assert "无市值快照" in detail["message"]

    def test_invalid_date_format_422(self, client, admin_headers, two_day_portfolio):
        for path in ("by-product", "by-platform"):
            resp = client.get(
                f"/api/positions/portfolio/{SD_PORT}/holdings/{path}",
                headers=admin_headers, params={"snapshot_date": "abc"},
            )
            assert resp.status_code == 422
            # FastAPI RequestValidationError：响应体是数组，确认 422 来自本参数
            assert resp.json()["detail"][0]["loc"] == ["query", "snapshot_date"]

    def test_default_path_no_fallback_when_latest_lacks_value_snapshot(
        self, client, admin_headers, test_db, two_day_portfolio
    ):
        """最新日（D2）缺市值快照、更早日（D1）有：缺省路径降级 None，**不回退 D1**。

        静默回退历史日会让前端拿到「更早日期的收益数字」而非无数据提示；
        同一用例并列钉 #672 非对称语义：同日不传 → 200+None，显式传 → 404。
        """
        from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
        test_db.query(PortfolioValueSnapshot).filter(
            PortfolioValueSnapshot.portfolio_code == SD_PORT,
            PortfolioValueSnapshot.snapshot_date == D2,
        ).delete()
        test_db.commit()
        data = _by_product(client, admin_headers, code=SD_PORT)
        assert data["snapshot_date"] == str(D2)          # 不回退到更早快照日
        f1 = data["products"][0]
        assert f1["market_value"] == 165.0               # 持仓视图照常
        assert f1["cumulative_profit"] is None           # 降级，不得输出 D1 的 0.0
        resp = client.get(
            f"/api/positions/portfolio/{SD_PORT}/holdings/by-product",
            headers=admin_headers, params={"snapshot_date": str(D2)},
        )
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "NOT_FOUND"

    def test_future_and_out_of_range_dates_404(
        self, client, admin_headers, two_day_portfolio
    ):
        """晚于最新快照日（未来日）显式传 → 404，不「超界静默给最新日」（两端点）。"""
        for path in ("by-product", "by-platform"):
            for bad in (str(D3_FUTURE), str(D0)):
                resp = client.get(
                    f"/api/positions/portfolio/{SD_PORT}/holdings/{path}",
                    headers=admin_headers, params={"snapshot_date": bad},
                )
                assert resp.status_code == 404
                assert resp.json()["detail"]["error"] == "NOT_FOUND"

    def test_explicit_date_invalid_amount_still_422(
        self, client, admin_headers, test_db, base_portfolio
    ):
        """strict 只上抛 NotFoundError：缺 actual_amount 的 INVALID_AMOUNT 显式日同样原样 422。"""
        create_trade(
            test_db, portfolio_code=PORT, product_code=F1, market=F1M,
            platform_code=PA, trade_type="buy", status="confirmed",
            trade_date=D1, confirm_date=D1, amount=100.0, actual_amount=None,
        )
        for path in ("by-product", "by-platform"):
            resp = client.get(
                f"/api/positions/portfolio/{PORT}/holdings/{path}",
                headers=admin_headers, params={"snapshot_date": str(D1)},
            )
            assert resp.status_code == 422
            assert resp.json()["detail"]["error"] == "INVALID_AMOUNT"

    def test_explicit_date_only_zero_rows_returns_empty_200(
        self, client, admin_headers, test_db
    ):
        """当日仅剩零额行 → 200 + 空列表（与「无行 → 404」并列钉死两种空态）。"""
        create_portfolio(test_db, code="HAGG_ZE", status="active")
        create_platform(test_db, code="HAGG_ZE_A")
        create_position_snapshot(
            test_db, "HAGG_ZE", "CASH", "", snapshot_date=D1, cash_amount=0.0,
            unit_price=None, cost_price=None, market_value=0.0,
            platform_code="HAGG_ZE_A",
        )
        create_value_snapshot(
            test_db, portfolio_code="HAGG_ZE", snapshot_date=D1,
            total_value=0.0, total_shares=1000.0, unit_price=0.0,
        )
        for path, key in (("by-product", "products"), ("by-platform", "platforms")):
            resp = client.get(
                f"/api/positions/portfolio/HAGG_ZE/holdings/{path}",
                headers=admin_headers, params={"snapshot_date": str(D1)},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["snapshot_date"] == str(D1)
            assert data["total_market_value"] == 0.0
            assert data[key] == []
