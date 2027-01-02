# ============ 集成测试：份额变动事件登记日权益份额只读查询（#999） ============
# 覆盖：
#   - 精确登记日命中；登记日无快照但次日有快照时不回退
#   - 基金级多平台正份额求和（排除零/负份额）；LOF 双市场隔离
#   - 平台级单行；普通平台无行返回 0 + snapshot_found=true；
#     forced_adjustment 无行返回 position_not_found；缺快照优先
#   - 未来合法日/非交易日无快照返回 200 missing_snapshot；缺参/非法日期/非法枚举 422
#   - 组合/产品市场存在性 404、台账组合 422、viewer 200、未认证 401
#   - 只读（不写事件/快照/审计）、路由顺序、与 preview 口径一致

from datetime import date

import pytest

from tests.factories import (
    create_portfolio,
    create_product,
    create_platform,
    create_position_snapshot,
    create_value_snapshot,
    ensure_trading_day,
    create_share_change_event,
)
from app.models.audit_log import AuditLog
from app.models.portfolio_position import PortfolioPosition
from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
from app.models.share_change_event import ShareChangeEvent

ENT = date(2025, 12, 8)          # 权益登记日（有快照）
NEXT = date(2025, 12, 9)         # 次日（用于「不得回退」用例）
EX = date(2025, 12, 10)          # 除息日
FUTURE = date(2030, 1, 1)        # 合法未来日（无快照）
NON_TRADING = date(2025, 12, 13) # 非交易日（无快照）

FUND = "ENT999.OF"
OTHER = "ENT999.B.OF"
LOF = "LOF999.SZ"
LOF_OTHER = "ENT999.OTHER.OF"
URL = "/api/share-change-events/entitlement-shares"


def _params(**overrides):
    params = {
        "portfolio_code": "ENT_PF1",
        "product_code": FUND,
        "market": "CN_OTC",
        "entitlement_date": ENT.isoformat(),
    }
    params.update(overrides)
    return {k: v for k, v in params.items() if v is not None}


def _setup_standard(test_db, portfolio_code="ENT_PF1"):
    create_portfolio(test_db, code=portfolio_code, status="active")
    create_product(test_db, code=FUND, market="CN_OTC", product_type="OEF",
                   asset_class_code="ASSET_STOCK")
    create_product(test_db, code=OTHER, market="CN_OTC", product_type="OEF",
                   asset_class_code="ASSET_STOCK")
    for code in ("ENT_P1", "ENT_P2", "ENT_P3", "ENT_P4"):
        create_platform(test_db, code=code)
    ensure_trading_day(test_db, ENT, is_open=True)
    ensure_trading_day(test_db, NEXT, is_open=True)
    ensure_trading_day(test_db, EX, is_open=True)
    # 同产品同市场：两个正份额平台 + 零份额 + 负份额（后两者不得计入）
    for platform_code, shares in (
        ("ENT_P1", 100.25),
        ("ENT_P2", 50.50),
        ("ENT_P3", 0.0),
        ("ENT_P4", -5.0),
    ):
        create_position_snapshot(
            test_db, portfolio_code, FUND, "CN_OTC", snapshot_date=ENT,
            shares=shares, unit_price=1.0, cost_price=1.0,
            market_value=max(shares, 0.0), platform_code=platform_code,
        )
    # 另一产品持仓行：保证组合在该日有快照，但不计入本产品口径
    create_position_snapshot(
        test_db, portfolio_code, OTHER, "CN_OTC", snapshot_date=ENT,
        shares=10.0, unit_price=1.0, cost_price=1.0, market_value=10.0,
        platform_code="ENT_P1",
    )
    create_value_snapshot(test_db, portfolio_code, ENT,
                          total_value=155.75, total_shares=155.75, unit_price=1.0)


def _setup_lof(test_db, portfolio_code="ENT_LOF"):
    create_portfolio(test_db, code=portfolio_code, status="active")
    create_product(test_db, code=LOF, market="CN_OTC", product_type="LOF",
                   asset_class_code="ASSET_STOCK")
    create_product(test_db, code=LOF, market="CN_EXCHANGE", product_type="LOF",
                   asset_class_code="ASSET_STOCK")
    create_platform(test_db, code="ENT_P1")
    ensure_trading_day(test_db, ENT, is_open=True)
    # 同代码双市场、同平台：OTC 50 / EX 100
    create_position_snapshot(
        test_db, portfolio_code, LOF, "CN_OTC", snapshot_date=ENT,
        shares=50.0, unit_price=1.0, cost_price=1.0, market_value=50.0,
        platform_code="ENT_P1",
    )
    create_position_snapshot(
        test_db, portfolio_code, LOF, "CN_EXCHANGE", snapshot_date=ENT,
        shares=100.0, unit_price=1.0, cost_price=1.0, market_value=100.0,
        platform_code="ENT_P1",
    )
    create_value_snapshot(test_db, portfolio_code, ENT,
                          total_value=150.0, total_shares=150.0, unit_price=1.0)


class TestEntitlementSharesSnapshot:
    def test_platform_level_exact_date_hit(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="cash_dividend", platform_code="ENT_P1"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        assert resp.json() == {
            "entitlement_date": ENT.isoformat(),
            "as_of": ENT.isoformat(),
            "entitlement_shares": 100.25,
            "snapshot_found": True,
            "position_found": True,
            "source": "snapshot",
            "missing_reason": None,
            "position_count": 1,
        }

    def test_fund_level_sums_positive_platforms_only(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="share_split"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["entitlement_shares"] == 150.75  # 100.25 + 50.50，零/负份额排除
        assert body["snapshot_found"] is True
        assert body["position_found"] is True
        assert body["position_count"] == 2
        assert body["source"] == "snapshot"
        assert body["as_of"] == ENT.isoformat()

    def test_does_not_fall_back_to_next_day_snapshot(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="ENT_NEXT", status="active")
        create_product(test_db, code=FUND, market="CN_OTC", product_type="OEF",
                       asset_class_code="ASSET_STOCK")
        create_platform(test_db, code="ENT_P1")
        ensure_trading_day(test_db, NEXT, is_open=True)
        create_position_snapshot(
            test_db, "ENT_NEXT", FUND, "CN_OTC", snapshot_date=NEXT,
            shares=999.0, unit_price=1.0, cost_price=1.0, market_value=999.0,
            platform_code="ENT_P1",
        )
        resp = client.get(
            URL,
            params=_params(portfolio_code="ENT_NEXT", event_type="cash_dividend",
                           platform_code="ENT_P1"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body == {
            "entitlement_date": ENT.isoformat(),
            "as_of": None,
            "entitlement_shares": None,
            "snapshot_found": False,
            "position_found": False,
            "source": "missing_snapshot",
            "missing_reason": "MISSING_POSITION_SNAPSHOT",
            "position_count": 0,
        }
        # 次日自身查询仍命中次日快照（证明不是整体查不到）
        next_resp = client.get(
            URL,
            params=_params(portfolio_code="ENT_NEXT",
                           entitlement_date=NEXT.isoformat(),
                           event_type="cash_dividend", platform_code="ENT_P1"),
            headers=admin_headers,
        )
        assert next_resp.status_code == 200
        assert next_resp.json()["entitlement_shares"] == 999.0

    def test_platform_level_snapshot_exists_but_no_position_row(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="cash_dividend", platform_code="ENT_P9"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["entitlement_shares"] == 0.0
        assert body["snapshot_found"] is True
        assert body["position_found"] is False
        assert body["source"] == "snapshot"
        assert body["missing_reason"] is None
        assert body["as_of"] == ENT.isoformat()
        assert body["position_count"] == 0

    def test_fund_level_snapshot_exists_but_no_positive_row(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        create_product(test_db, code="ENT999.ZERO.OF", market="CN_OTC",
                       product_type="OEF", asset_class_code="ASSET_STOCK")
        resp = client.get(
            URL,
            params=_params(product_code="ENT999.ZERO.OF", event_type="bonus_share"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["entitlement_shares"] == 0.0
        assert body["snapshot_found"] is True
        assert body["position_found"] is False
        assert body["source"] == "snapshot"
        assert body["missing_reason"] is None
        assert body["position_count"] == 0

    def test_forced_adjustment_no_position_row_is_position_not_found(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="forced_adjustment", platform_code="ENT_P9"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["entitlement_shares"] is None
        assert body["snapshot_found"] is True
        assert body["position_found"] is False
        assert body["source"] == "position_not_found"
        assert body["missing_reason"] == "POSITION_NOT_FOUND"
        assert body["as_of"] == ENT.isoformat()
        assert body["position_count"] == 0

    def test_missing_snapshot_takes_priority_over_forced_position_not_found(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(entitlement_date=FUTURE.isoformat(),
                           event_type="forced_adjustment", platform_code="ENT_P9"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["source"] == "missing_snapshot"
        assert body["missing_reason"] == "MISSING_POSITION_SNAPSHOT"
        assert body["entitlement_shares"] is None

    def test_future_and_non_trading_legal_date_return_missing_snapshot(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        ensure_trading_day(test_db, NON_TRADING, is_open=False)
        for target in (FUTURE, NON_TRADING):
            resp = client.get(
                URL,
                params=_params(entitlement_date=target.isoformat(),
                               event_type="cash_dividend", platform_code="ENT_P1"),
                headers=admin_headers,
            )
            assert resp.status_code == 200, resp.json()
            assert resp.json()["source"] == "missing_snapshot"
            assert resp.json()["entitlement_shares"] is None
            assert resp.json()["as_of"] is None

    def test_lof_dual_market_isolation(self, client, admin_headers, test_db):
        _setup_lof(test_db)
        otc_fund = client.get(
            URL,
            params=_params(portfolio_code="ENT_LOF", product_code=LOF, market="CN_OTC",
                           event_type="share_split"),
            headers=admin_headers,
        )
        assert otc_fund.status_code == 200, otc_fund.json()
        assert otc_fund.json()["entitlement_shares"] == 50.0

        exch_fund = client.get(
            URL,
            params=_params(portfolio_code="ENT_LOF", product_code=LOF, market="CN_EXCHANGE",
                           event_type="share_split"),
            headers=admin_headers,
        )
        assert exch_fund.status_code == 200, exch_fund.json()
        assert exch_fund.json()["entitlement_shares"] == 100.0

        otc_platform = client.get(
            URL,
            params=_params(portfolio_code="ENT_LOF", product_code=LOF, market="CN_OTC",
                           event_type="cash_dividend", platform_code="ENT_P1"),
            headers=admin_headers,
        )
        assert otc_platform.status_code == 200, otc_platform.json()
        assert otc_platform.json()["entitlement_shares"] == 50.0
        assert otc_platform.json()["position_count"] == 1

        # 缺 market 必填参数 → 422，不得任取一行
        resp = client.get(
            URL,
            params={"portfolio_code": "ENT_LOF", "product_code": LOF,
                    "entitlement_date": ENT.isoformat()},
            headers=admin_headers,
        )
        assert resp.status_code == 422

    def test_without_event_type_platform_query_and_no_forced_special_case(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        with_platform = client.get(
            URL, params=_params(platform_code="ENT_P9"), headers=admin_headers
        )
        assert with_platform.status_code == 200, with_platform.json()
        # 未传 event_type：无行按普通平台级返回 0（不触发 forced 特例）
        assert with_platform.json()["entitlement_shares"] == 0.0
        assert with_platform.json()["source"] == "snapshot"

        no_platform = client.get(URL, params=_params(), headers=admin_headers)
        assert no_platform.status_code == 200, no_platform.json()
        assert no_platform.json()["entitlement_shares"] == 150.75

    def test_dividend_pending_recognized_as_platform_level(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="dividend_pending", platform_code="ENT_P1"),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        assert resp.json()["entitlement_shares"] == 100.25

    def test_matches_preview_entitlement_shares(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        event = create_share_change_event(
            test_db, "ENT_PF1", FUND, "CN_OTC",
            event_type="cash_dividend", ex_date=EX, entitlement_date=ENT,
            platform_code="ENT_P1", div_cash=0.5, status="pending",
        )
        entitlement = client.get(
            URL,
            params=_params(event_type="cash_dividend", platform_code="ENT_P1"),
            headers=admin_headers,
        )
        preview = client.get(
            f"/api/share-change-events/{event.id}/preview", headers=admin_headers
        )
        assert entitlement.status_code == 200 and preview.status_code == 200
        assert entitlement.json()["entitlement_shares"] == preview.json()["preview"]["entitlement_shares"]


class TestEntitlementSharesValidation:
    @pytest.mark.parametrize("missing", [
        "portfolio_code", "product_code", "market", "entitlement_date",
    ])
    def test_missing_required_param_returns_422(self, client, admin_headers, test_db, missing):
        _setup_standard(test_db)
        params = _params(event_type="share_split")
        params.pop(missing)
        resp = client.get(URL, params=params, headers=admin_headers)
        assert resp.status_code == 422

    @pytest.mark.parametrize("bad_date", ["2025-02-30", "2025-13-01", "not-a-date"])
    def test_invalid_calendar_date_returns_422(self, client, admin_headers, test_db, bad_date):
        _setup_standard(test_db)
        resp = client.get(
            URL, params=_params(entitlement_date=bad_date, event_type="share_split"),
            headers=admin_headers,
        )
        assert resp.status_code == 422

    def test_unknown_event_type_returns_422(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        resp = client.get(
            URL, params=_params(event_type="not_an_event"), headers=admin_headers
        )
        assert resp.status_code == 422

    def test_platform_level_event_without_platform_returns_platform_required(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        for extra in ({}, {"platform_code": ""}):
            resp = client.get(
                URL, params=_params(event_type="cash_dividend", **extra),
                headers=admin_headers,
            )
            assert resp.status_code == 422, resp.json()
            assert resp.json()["detail"]["error"] == "PLATFORM_REQUIRED"

    def test_fund_level_event_with_platform_returns_platform_not_allowed(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="share_split", platform_code="ENT_P1"),
            headers=admin_headers,
        )
        assert resp.status_code == 422, resp.json()
        assert resp.json()["detail"]["error"] == "PLATFORM_NOT_ALLOWED"

    def test_fund_level_event_with_empty_platform_is_accepted(
        self, client, admin_headers, test_db
    ):
        _setup_standard(test_db)
        resp = client.get(
            URL,
            params=_params(event_type="share_split", platform_code=""),
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        assert resp.json()["entitlement_shares"] == 150.75

    def test_unknown_portfolio_returns_404(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        resp = client.get(
            URL, params=_params(portfolio_code="NO_SUCH_PF", event_type="share_split"),
            headers=admin_headers,
        )
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "NOT_FOUND"

    def test_ledger_portfolio_returns_kind_not_allowed(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="ENT_LEDGER", status="active", kind="ledger")
        create_product(test_db, code=FUND, market="CN_OTC", product_type="OEF",
                       asset_class_code="ASSET_STOCK")
        resp = client.get(
            URL,
            params=_params(portfolio_code="ENT_LEDGER", event_type="share_split"),
            headers=admin_headers,
        )
        assert resp.status_code == 422, resp.json()
        assert resp.json()["detail"]["error"] == "PORTFOLIO_KIND_NOT_ALLOWED"

    def test_unknown_product_market_returns_404(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        unknown_product = client.get(
            URL, params=_params(product_code="NO_SUCH.FUND", event_type="share_split"),
            headers=admin_headers,
        )
        assert unknown_product.status_code == 404
        assert unknown_product.json()["detail"]["error"] == "NOT_FOUND"

        wrong_market = client.get(
            URL, params=_params(market="CN_EXCHANGE", event_type="share_split"),
            headers=admin_headers,
        )
        assert wrong_market.status_code == 404
        assert wrong_market.json()["detail"]["error"] == "NOT_FOUND"
        assert wrong_market.json()["detail"]["details"]["available_markets"] == ["CN_OTC"]


class TestEntitlementSharesAccessAndReadOnly:
    def test_viewer_can_read_and_unauthenticated_is_401(self, client, viewer_headers, test_db):
        _setup_standard(test_db)
        params = _params(event_type="share_split")
        viewer = client.get(URL, params=params, headers=viewer_headers)
        assert viewer.status_code == 200, viewer.json()
        assert viewer.json()["entitlement_shares"] == 150.75

        anonymous = client.get(URL, params=params)
        assert anonymous.status_code == 401

    def test_endpoint_is_read_only(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        def counts():
            return (
                test_db.query(ShareChangeEvent).count(),
                test_db.query(PortfolioPosition).count(),
                test_db.query(PortfolioValueSnapshot).count(),
                test_db.query(AuditLog).count(),
            )

        before = counts()
        for _ in range(2):
            resp = client.get(
                URL,
                params=_params(event_type="cash_dividend", platform_code="ENT_P1"),
                headers=admin_headers,
            )
            assert resp.status_code == 200
        test_db.expire_all()
        assert counts() == before

    def test_static_route_not_swallowed_by_event_id_path(self, client, admin_headers, test_db):
        _setup_standard(test_db)
        ok = client.get(
            URL, params=_params(event_type="share_split"), headers=admin_headers
        )
        assert ok.status_code == 200, ok.json()
        # 动态 /{id} 仍按原语义返回 404
        missing = client.get("/api/share-change-events/999999", headers=admin_headers)
        assert missing.status_code == 404

    def test_openapi_declares_response_schema(self, client):
        spec = client.get("/openapi.json").json()
        op = spec["paths"]["/api/share-change-events/entitlement-shares"]["get"]
        schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/ShareChangeEventEntitlementResponse"}
        props = spec["components"]["schemas"]["ShareChangeEventEntitlementResponse"]["properties"]
        assert set(props.keys()) == {
            "entitlement_date",
            "as_of",
            "entitlement_shares",
            "snapshot_found",
            "position_found",
            "source",
            "missing_reason",
            "position_count",
        }
