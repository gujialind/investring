# ============================================================================
# 集成测试：产品级非披露日例外与沿用最近已入库净值（#1198）
# ============================================================================
# 覆盖验收断言：
# 1. 登记例外后名义日无净值 → 沿用之前最近已入库净值，实际取价日与沿用标记落库，
#    price_record 不新增名义日行
# 2. 未登记 / 候选未确认 / 精确键不匹配 → 仍严格 MISSING_NAV，无静默回退
# 3. 例外命中但名义日之前无已入库净值 → 仍 MISSING_NAV（不返回空值/0）
# 4. 真实净值优先：名义日有合格净值时取真实值，例外不生效
# 5. 沿用有界：陈旧度 3 个交易日放行、4 个交易日仍 MISSING_NAV 且 details 可区分
# 6. 撤销后重算回到严格取价，且不静默毁掉已生成快照
# 7. 校验路径无副作用（不产出例外行）
# 8. 确认侧维持严格：调仓确认不因快照例外放行
# ============================================================================

from datetime import date
from decimal import Decimal

import pytest

from app.models import (
    NavPriceException, PortfolioPosition, PortfolioValueSnapshot, PriceRecord,
)
from app.services import nav_price_exception_service as exception_service
from app.services.exceptions import BusinessError
from app.services.snapshot_service import (
    generate_daily_snapshots,
    validate_snapshot_dependencies,
)
from tests.factories import (
    create_investor_holding,
    create_platform,
    create_portfolio,
    create_position_snapshot,
    create_price_record,
    create_product,
    create_trade,
    create_value_snapshot,
)

D0 = date(2025, 6, 9)        # 最新快照日（周一）
TARGET = date(2025, 6, 10)   # 生成目标日（周二）；nav_lag_days=1 → 名义取价日 = D0
NOMINAL = D0
PRIOR_2 = date(2025, 6, 5)   # 与名义日隔 2 个交易日（06-06、06-09）
PRIOR_3 = date(2025, 6, 4)   # 隔 3 个交易日（06-05、06-06、06-09）——上限边界
PRIOR_4 = date(2025, 6, 3)   # 隔 4 个交易日（06-04、06-05、06-06、06-09）——超限
CARRIED_PRICE = 1.0630
REAL_PRICE = 1.0700


def _setup_fund_snapshot(db, portfolio_code, product_code, market, snapshot_date,
                         shares=100.0):
    create_position_snapshot(
        db, portfolio_code, product_code, market,
        snapshot_date=snapshot_date, shares=shares, unit_price=1.0,
        cost_price=1.0, market_value=shares, platform_code="MYCF",
    )
    create_value_snapshot(
        db, portfolio_code, snapshot_date,
        total_value=shares, total_shares=shares, unit_price=1.0,
    )
    create_investor_holding(db, portfolio_code, "VIEWER", snapshot_date, shares=shares)


def _make_portfolio(db, code, product_code="NONDISC.OF", nav_lag_days=1):
    port = create_portfolio(db, code=code, status="active")
    product = create_product(
        db, code=product_code, market="CN_OTC", product_type="OEF",
        asset_class_code="ASSET_BOND", nav_lag_days=nav_lag_days,
    )
    _setup_fund_snapshot(db, port.code, product.code, product.market, D0)
    return port, product


def _register(db, product, price_date=NOMINAL, reason="基金合同非披露日（公告 2025-06-02）"):
    return exception_service.create_manual(
        db,
        product_code=product.code,
        market=product.market,
        price_date=price_date,
        reason=reason,
    )


def _price_data_check(db, portfolio_code):
    return next(
        c for c in validate_snapshot_dependencies(db, portfolio_code, TARGET)
        if c["check_type"] == "price_data"
    )


def _target_position(db, portfolio_code, product_code):
    return db.query(PortfolioPosition).filter(
        PortfolioPosition.portfolio_code == portfolio_code,
        PortfolioPosition.product_code == product_code,
        PortfolioPosition.snapshot_date == TARGET,
    ).first()


class TestCarryForwardException:
    def test_registered_exception_carries_forward(self, test_db):
        """登记例外 → price_data 通过、快照生成成功、沿用值与标记落库（验收 1）"""
        port, product = _make_portfolio(test_db, "NDEXC_1")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        _register(test_db, product)

        assert _price_data_check(test_db, port.code)["status"] == "passed"
        generate_daily_snapshots(test_db, port.code, TARGET)

        pos = _target_position(test_db, port.code, product.code)
        assert pos is not None
        assert Decimal(str(pos.unit_price)) == Decimal(str(CARRIED_PRICE))
        assert pos.actual_price_date == PRIOR_2
        assert pos.carried_forward is True

    def test_carried_forward_writes_no_price_record(self, test_db):
        """沿用值不写 price_record：名义日仍无行（#701）"""
        port, product = _make_portfolio(test_db, "NDEXC_2")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        _register(test_db, product)

        generate_daily_snapshots(test_db, port.code, TARGET)

        assert test_db.query(PortfolioPosition).filter_by(
            portfolio_code=port.code, snapshot_date=TARGET,
        ).count() == 1
        assert test_db.query(PriceRecord).filter_by(
            product_code=product.code, market=product.market, price_date=NOMINAL,
        ).count() == 0

    def test_repeated_generation_is_deterministic(self, test_db):
        """重复生成同一日结果一致（重建最新日）"""
        port, product = _make_portfolio(test_db, "NDEXC_3")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        _register(test_db, product)

        generate_daily_snapshots(test_db, port.code, TARGET)
        first = _target_position(test_db, port.code, product.code)
        first_value = (Decimal(str(first.unit_price)), first.actual_price_date,
                       first.carried_forward)

        generate_daily_snapshots(test_db, port.code, TARGET)
        second = _target_position(test_db, port.code, product.code)
        assert (Decimal(str(second.unit_price)), second.actual_price_date,
                second.carried_forward) == first_value

    def test_unregistered_still_strict(self, test_db):
        """未登记例外 → 仍严格 MISSING_NAV，错误明细保留 [T-1=<日期>]，不产生快照"""
        port, product = _make_portfolio(test_db, "NDEXC_4")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)

        assert _price_data_check(test_db, port.code)["status"] == "failed"
        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"
        assert f"{product.code}({product.market})" in exc.value.message
        assert f"[T-1={NOMINAL.isoformat()}]" in exc.value.message
        assert "carry_forward_rejected" not in (exc.value.details or {})
        assert _target_position(test_db, port.code, product.code) is None

    @pytest.mark.parametrize("other_product", [True, False])
    def test_exception_only_matches_exact_key(self, test_db, other_product):
        """例外只对精确的 product_code + market + 名义日生效"""
        port, product = _make_portfolio(test_db, "NDEXC_5")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        if other_product:
            other = create_product(
                test_db, code="OTHER.OF", market="CN_OTC", product_type="OEF",
                asset_class_code="ASSET_BOND", nav_lag_days=1,
            )
            _register(test_db, other)
        else:
            _register(test_db, product, price_date=TARGET)

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"

    def test_exception_without_prior_price_fails(self, test_db):
        """例外命中但名义日之前无任何已入库净值 → 仍 MISSING_NAV，不返回空值/0"""
        port, product = _make_portfolio(test_db, "NDEXC_6")
        _register(test_db, product)

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"
        assert _target_position(test_db, port.code, product.code) is None

    def test_real_price_wins_over_exception(self, test_db):
        """名义日有合格净值时取真实值，例外不生效（真实净值优先）"""
        port, product = _make_portfolio(test_db, "NDEXC_7")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        create_price_record(test_db, product.code, product.market, NOMINAL, REAL_PRICE)
        _register(test_db, product)

        generate_daily_snapshots(test_db, port.code, TARGET)

        pos = _target_position(test_db, port.code, product.code)
        assert Decimal(str(pos.unit_price)) == Decimal(str(REAL_PRICE))
        # 非沿用行留空：`actual_price_date` 只记被沿用日，「非空即沿用」与 carried_forward 同义
        assert pos.actual_price_date is None
        assert pos.carried_forward is False

    def test_non_carried_rows_leave_actual_price_date_empty(self, test_db):
        """口径钉死：未登记例外的正常持仓行两列都留空/为 False，不得写入名义取价日"""
        port, product = _make_portfolio(test_db, "NDEXC_7B")
        create_price_record(test_db, product.code, product.market, NOMINAL, REAL_PRICE)

        generate_daily_snapshots(test_db, port.code, TARGET)

        pos = _target_position(test_db, port.code, product.code)
        assert Decimal(str(pos.unit_price)) == Decimal(str(REAL_PRICE))
        assert pos.actual_price_date is None
        assert pos.carried_forward is False

    def test_candidate_is_not_effective(self, test_db):
        """候选未确认不生效：仍严格 MISSING_NAV"""
        port, product = _make_portfolio(test_db, "NDEXC_8")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        test_db.add(NavPriceException(
            product_code=product.code, market=product.market, price_date=NOMINAL,
            treatment=exception_service.TREATMENT_CARRY_FORWARD,
            status=exception_service.STATUS_CANDIDATE,
            source=exception_service.SOURCE_AUTO,
        ))
        test_db.flush()

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"

    def test_unknown_treatment_is_not_effective(self, test_db):
        """已确认但 treatment 非 carry_forward 不生效：解析层不得静默按沿用放行"""
        port, product = _make_portfolio(test_db, "NDEXC_8B")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        test_db.add(NavPriceException(
            product_code=product.code, market=product.market, price_date=NOMINAL,
            treatment="freeze_valuation",
            status=exception_service.STATUS_CONFIRMED,
            source=exception_service.SOURCE_AUTO,
        ))
        test_db.flush()

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"

    def test_calendar_not_covering_staleness_interval_fails_loud(self, test_db):
        """日历未覆盖 (实际日, 名义日] 时不得信任陈旧度计数：响亮失败而非静默沿用久远净值。

        `nav_lag_days=0` 的名义日不经日历解析（`_snapshot_nav_date_and_rule` 直接返回
        target_date），港互认的陈旧度又按 HKEX 日历计；HKEX 无行时计数得 0，
        「沿用有界」护栏会被绕过——2020 年的净值会被当成 0 个交易日陈旧度放行。
        """
        port = create_portfolio(test_db, code="NDEXC_CAL", status="active")
        product = create_product(
            test_db, code="NONDISC_HK.OF", market="HK_MUTUAL", product_type="OEF",
            asset_class_code="ASSET_BOND", nav_lag_days=0,
        )
        _setup_fund_snapshot(test_db, port.code, product.code, product.market, D0)
        create_price_record(
            test_db, product.code, product.market, date(2020, 1, 2), CARRIED_PRICE
        )
        _register(test_db, product, price_date=TARGET)

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "CALENDAR_NOT_SYNCED"
        assert exc.value.details["exchange"] == "HKEX"
        assert _target_position(test_db, port.code, product.code) is None

    @pytest.mark.parametrize("prior_date, expect_ok", [
        (PRIOR_3, True),   # 3 个交易日：上限边界，放行
        (PRIOR_4, False),  # 4 个交易日：超限，响亮失败
    ])
    def test_staleness_limit(self, test_db, prior_date, expect_ok):
        """沿用有界：3 个交易日放行、4 个交易日仍 MISSING_NAV 且 details 可区分"""
        port, product = _make_portfolio(test_db, f"NDEXC_9_{prior_date.day}")
        create_price_record(test_db, product.code, product.market, prior_date, CARRIED_PRICE)
        registered = _register(test_db, product)

        if expect_ok:
            generate_daily_snapshots(test_db, port.code, TARGET)
            pos = _target_position(test_db, port.code, product.code)
            assert pos.actual_price_date == prior_date
            assert pos.carried_forward is True
            return

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"
        rejected = exc.value.details["carry_forward_rejected"]
        assert len(rejected) == 1
        assert rejected[0] == {
            "nominal_date": NOMINAL.isoformat(),
            "product_code": product.code,
            "market": product.market,
            "reason": "stale",
            "exception_id": registered.id,
            "actual_price_date": prior_date.isoformat(),
            "staleness_trading_days": 4,
            "limit": 3,
            # PR2 起失败明细统一带「最近可用净值日与值」，供待办可见
            "prior_price_date": prior_date.isoformat(),
            "prior_unit_price": CARRIED_PRICE,
        }
        assert _target_position(test_db, port.code, product.code) is None

    def test_revoke_returns_to_strict_without_dropping_snapshot(self, test_db):
        """撤销后重算回到严格取价；预校验先于删除，已生成快照不被静默毁掉"""
        port, product = _make_portfolio(test_db, "NDEXC_10")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        registered = _register(test_db, product)
        generate_daily_snapshots(test_db, port.code, TARGET)
        assert _target_position(test_db, port.code, product.code) is not None

        exception_service.revoke(test_db, registered.id)
        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)
        assert exc.value.code == "MISSING_NAV"
        assert _target_position(test_db, port.code, product.code) is not None
        assert test_db.query(PortfolioValueSnapshot).filter_by(
            portfolio_code=port.code, snapshot_date=TARGET,
        ).count() == 1

    def test_validation_has_no_side_effect(self, test_db):
        """只读校验不产出例外行（候选登记不在校验/生成路径内）"""
        port, product = _make_portfolio(test_db, "NDEXC_11")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)

        assert _price_data_check(test_db, port.code)["status"] == "failed"
        assert test_db.query(NavPriceException).count() == 0

    def test_positions_api_exposes_carry_forward_fields(
        self, client, admin_headers, test_db,
    ):
        """读侧契约：持仓列表暴露实际取价日与沿用标记"""
        port, product = _make_portfolio(test_db, "NDEXC_12")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        _register(test_db, product)
        generate_daily_snapshots(test_db, port.code, TARGET)
        test_db.commit()

        resp = client.get(
            f"/api/positions?portfolio_code={port.code}&snapshot_date={TARGET.isoformat()}",
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.json()
        item = next(
            i for i in resp.json()["items"] if i["product_code"] == product.code
        )
        assert item["carried_forward"] is True
        assert item["actual_price_date"] == PRIOR_2.isoformat()


class TestConfirmSideStaysStrict:
    def test_trade_confirm_on_non_disclosure_day_still_missing_nav(
        self, client, admin_headers, test_db,
    ):
        """确认侧维持严格：登记例外不放行落在该日的调仓确认"""
        create_portfolio(test_db, code="NDEXC_T1", status="active")
        product = create_product(
            test_db, code="NONDISC_T.OF", market="CN_OTC", product_type="OEF",
            asset_class_code="ASSET_BOND", confirm_days=1,
        )
        create_platform(test_db, code="NDEXC_PLAT")
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        # 提供可用现金，避免确认被 INSUFFICIENT_CASH 抢先拦截
        create_trade(
            test_db, "NDEXC_T1", "CASH", "",
            trade_type="buy", amount=50000.0, price=None,
            platform_code="NDEXC_PLAT", trade_date=date(2025, 6, 3),
            confirm_date=date(2025, 6, 3), status="confirmed",
        )
        _register(test_db, product)

        resp = client.post(
            "/api/trades",
            json={
                "portfolio_code": "NDEXC_T1",
                "product_code": product.code,
                "market": product.market,
                "trade_type": "buy",
                "amount": 10000.0,
                "platform_code": "NDEXC_PLAT",
                "trade_date": NOMINAL.isoformat(),
            },
            headers=admin_headers,
        )
        assert resp.status_code in (200, 201), resp.json()
        trade_id = resp.json()["id"]

        confirm = client.post(f"/api/trades/{trade_id}/confirm", headers=admin_headers)
        assert confirm.status_code == 422
        assert confirm.json()["detail"]["error"] == "MISSING_NAV"

    def test_reinvest_event_confirm_on_non_disclosure_day_still_missing_nav(
        self, client, admin_headers, test_db,
    ):
        """确认侧维持严格：登记例外不放行落在该日的再投资分红确认

        与 trade confirm 反例成对——确认侧取价走 `nav_lookup.get_exact_unit_price`
        精确命中，不经快照解析层，日后有人把例外接进确认侧时这条会翻红。
        """
        create_portfolio(test_db, code="NDEXC_E1", status="active")
        product = create_product(
            test_db, code="NONDISC_E.OF", market="CN_OTC", product_type="OEF",
            asset_class_code="ASSET_BOND", confirm_days=1,
        )
        create_price_record(test_db, product.code, product.market, PRIOR_2, CARRIED_PRICE)
        # 权益登记日基数快照：缺它会先报 MISSING_POSITION_SNAPSHOT，到不了取价这一步
        _setup_fund_snapshot(test_db, "NDEXC_E1", product.code, product.market, PRIOR_2)
        _register(test_db, product)

        resp = client.post(
            "/api/share-change-events",
            json={
                "portfolio_code": "NDEXC_E1",
                "product_code": product.code,
                "market": product.market,
                "event_type": "reinvest_dividend",
                "ex_date": NOMINAL.isoformat(),
                "entitlement_date": PRIOR_2.isoformat(),
                "event_source": "manual",
                "div_cash": 0.5,
                "platform_code": "MYCF",
            },
            headers=admin_headers,
        )
        assert resp.status_code in (200, 201), resp.json()
        event_id = resp.json()["id"]

        confirm = client.post(
            f"/api/share-change-events/{event_id}/confirm", headers=admin_headers
        )
        assert confirm.status_code == 422
        assert confirm.json()["detail"]["error"] == "MISSING_NAV"
