# ============================================================================
# 集成测试：取价例外候选自动发现与结构化待办（#1198 PR2 / F）
# ============================================================================
# 覆盖验收断言：
# 1. F·待办可见：MISSING_NAV 产出结构化明细（组合/产品/市场/名义取价日/最近可用净值
#    日与值/证据），且保留原 `missing` 字符串列表
# 2. 校验路径（validate_snapshot_dependencies 与 /api/snapshots/validation）同样带明细
# 3. 校验路径无副作用：只读校验不产生任何 nav_price_exception 行
# 4. 编排层登记候选：run_snapshot_generate 捕获 MISSING_NAV 后幂等写 candidate
# 5. 候选不生效：登记后取价仍严格失败；人工确认后同一路径才走沿用
# 6. discover 接口：权限、幂等、组合不存在 404、缺省不发上游复查
# ============================================================================

from datetime import date

import pytest

from app.models import NavPriceException, PortfolioPosition, PriceRecord
from app.services import nav_price_exception_service as exception_service
from app.services.exceptions import BusinessError
from app.services.snapshot_service import (
    generate_daily_snapshots,
    validate_snapshot_dependencies,
)
from app.services.task_runner import _generate_snapshots_for_date
from tests.factories import (
    create_investor_holding,
    create_portfolio,
    create_position_snapshot,
    create_price_record,
    create_product,
    create_value_snapshot,
)

D0 = date(2025, 6, 9)        # 最新快照日（周一）；nav_lag_days=1 → 名义取价日 = D0
TARGET = date(2025, 6, 10)   # 生成目标日（周二）
NOMINAL = D0
PRIOR = date(2025, 6, 5)     # 名义日之前最近可用净值（隔 2 个交易日，在沿用上限内）
LATER = date(2025, 6, 10)    # 名义日之后已有净值（排除清盘 / 停更）
PRIOR_PRICE = 1.0630
LATER_PRICE = 1.0632

BASE = "/api/nav-exceptions"


def _make_blocked_portfolio(db, code, *, auto_snapshot=False, product_code="DISC.OF"):
    """建一个「最新快照在 D0、目标日 TARGET 缺名义日净值」的组合。"""
    port = create_portfolio(
        db, code=code, status="active", auto_snapshot_enabled=auto_snapshot
    )
    product = create_product(
        db, code=product_code, market="CN_OTC", product_type="OEF",
        asset_class_code="ASSET_BOND", nav_lag_days=1,
    )
    create_position_snapshot(
        db, port.code, product.code, product.market,
        snapshot_date=D0, shares=100.0, unit_price=1.0, cost_price=1.0,
        market_value=100.0, platform_code="MYCF",
    )
    create_value_snapshot(
        db, port.code, D0, total_value=100.0, total_shares=100.0, unit_price=1.0,
    )
    create_investor_holding(db, port.code, "VIEWER", D0, shares=100.0)
    create_price_record(db, product.code, product.market, PRIOR, PRIOR_PRICE)
    create_price_record(db, product.code, product.market, LATER, LATER_PRICE)
    return port, product


def _price_data_check(db, portfolio_code):
    return next(
        c for c in validate_snapshot_dependencies(db, portfolio_code, TARGET)
        if c["check_type"] == "price_data"
    )


class TestStructuredMissingDetail:
    def test_generate_path_carries_detail_and_keeps_missing_list(self, test_db):
        """生成路径 MISSING_NAV：新增结构化明细，且原 missing 字符串列表逐字保留。"""
        port, product = _make_blocked_portfolio(test_db, "DISC_1")

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)

        assert exc.value.code == "MISSING_NAV"
        details = exc.value.details
        assert details["missing"] == [
            f"{product.code}({product.market}) [T-1={NOMINAL.isoformat()}]"
        ]
        assert len(details["missing_detail"]) == 1
        detail = details["missing_detail"][0]
        assert detail["portfolio_code"] == port.code
        assert detail["target_date"] == TARGET.isoformat()
        assert detail["product_code"] == product.code
        assert detail["market"] == product.market
        assert detail["nominal_date"] == NOMINAL.isoformat()
        assert detail["nav_rule"] == "T-1"
        assert detail["reason"] == "no_exception"
        assert detail["prior_price_date"] == PRIOR.isoformat()
        assert detail["prior_unit_price"] == PRIOR_PRICE
        assert detail["exception_id"] is None

    def test_detail_carries_local_evidence(self, test_db):
        """证据：其后日期已有净值（排除清盘/停更）+ 同步回看窗已覆盖该日。"""
        port, _ = _make_blocked_portfolio(test_db, "DISC_2")

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)

        evidence = exc.value.details["missing_detail"][0]["evidence"]
        assert evidence["has_later_nav"] is True
        assert evidence["next_price_date"] == LATER.isoformat()
        assert evidence["next_unit_price"] == LATER_PRICE
        assert evidence["sync_lookback_covered"] is True
        # 自动路径不发上游请求
        assert evidence["upstream_recheck"] is None

    def test_validation_path_carries_detail(self, test_db):
        """校验路径同样带结构化明细（PR1 暂缓的 S1 落地）。"""
        port, product = _make_blocked_portfolio(test_db, "DISC_3")

        check = _price_data_check(test_db, port.code)

        assert check["status"] == "failed"
        detail = check["details"]["missing_detail"][0]
        assert detail["product_code"] == product.code
        assert detail["nominal_date"] == NOMINAL.isoformat()
        assert detail["prior_price_date"] == PRIOR.isoformat()

    def test_validation_endpoint_exposes_detail(self, client, admin_headers, test_db):
        port, product = _make_blocked_portfolio(test_db, "DISC_4")

        resp = client.get(
            "/api/snapshots/validation",
            params={"portfolio_code": port.code, "target_date": TARGET.isoformat()},
            headers=admin_headers,
        )

        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["is_valid"] is False
        price_data = next(c for c in body["checks"] if c["check_type"] == "price_data")
        assert price_data["details"]["missing_detail"][0]["product_code"] == product.code

    def test_validation_has_no_side_effect(self, test_db):
        """只读校验不产生任何候选行（候选登记只在编排层与显式 discover）。"""
        port, _ = _make_blocked_portfolio(test_db, "DISC_5")

        _price_data_check(test_db, port.code)

        assert test_db.query(NavPriceException).count() == 0


class TestOrchestrationRegistersCandidates:
    def test_snapshot_task_registers_candidate(self, test_db):
        port, product = _make_blocked_portfolio(
            test_db, "DISC_6", auto_snapshot=True
        )

        outcome = _generate_snapshots_for_date(test_db, TARGET)

        assert [f["portfolio_code"] for f in outcome["failed_portfolios"]] == [port.code]
        rows = test_db.query(NavPriceException).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.status == exception_service.STATUS_CANDIDATE
        assert row.source == exception_service.SOURCE_AUTO
        assert row.product_code == product.code
        assert row.price_date == NOMINAL
        assert row.evidence["portfolio_code"] == port.code
        assert row.evidence["prior_price_date"] == PRIOR.isoformat()

    def test_repeat_run_is_idempotent(self, test_db):
        _make_blocked_portfolio(test_db, "DISC_7", auto_snapshot=True)

        _generate_snapshots_for_date(test_db, TARGET)
        _generate_snapshots_for_date(test_db, TARGET)

        assert test_db.query(NavPriceException).count() == 1

    def test_candidate_does_not_unblock_snapshot(self, test_db):
        """候选未确认 → 取价仍按名义日严格命中并报 MISSING_NAV。"""
        port, _ = _make_blocked_portfolio(test_db, "DISC_8", auto_snapshot=True)
        _generate_snapshots_for_date(test_db, TARGET)

        with pytest.raises(BusinessError) as exc:
            generate_daily_snapshots(test_db, port.code, TARGET)

        assert exc.value.code == "MISSING_NAV"

    def test_confirmed_candidate_unblocks_snapshot(self, test_db):
        """人工确认后同一请求路径才走沿用；price_record 不新增名义日行。"""
        port, product = _make_blocked_portfolio(test_db, "DISC_9", auto_snapshot=True)
        _generate_snapshots_for_date(test_db, TARGET)
        row = test_db.query(NavPriceException).one()
        exception_service.confirm(test_db, row.id, reason="基金合同非披露日（公告）")

        generate_daily_snapshots(test_db, port.code, TARGET)

        position = test_db.query(PortfolioPosition).filter(
            PortfolioPosition.portfolio_code == port.code,
            PortfolioPosition.product_code == product.code,
            PortfolioPosition.snapshot_date == TARGET,
        ).one()
        assert float(position.unit_price) == PRIOR_PRICE
        assert position.carried_forward is True
        assert position.actual_price_date == PRIOR
        assert test_db.query(PriceRecord).filter(
            PriceRecord.product_code == product.code,
            PriceRecord.price_date == NOMINAL,
        ).count() == 0


class TestDiscoverEndpoint:
    def test_admin_discovers_candidate(self, client, admin_headers, test_db):
        port, product = _make_blocked_portfolio(test_db, "DISC_10")

        resp = client.post(
            f"{BASE}/discover",
            json={"portfolio_code": port.code, "target_date": TARGET.isoformat()},
            headers=admin_headers,
        )

        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["scanned"] == 1
        assert body["skipped"] == []
        assert len(body["created"]) == 1
        row = body["created"][0]
        assert row["status"] == "candidate"
        assert row["source"] == "auto"
        assert row["price_date"] == NOMINAL.isoformat()
        assert row["evidence"]["has_later_nav"] is True
        assert row["evidence"]["upstream_recheck"] is None

    def test_viewer_cannot_discover(self, client, viewer_headers, test_db):
        port, _ = _make_blocked_portfolio(test_db, "DISC_11")

        resp = client.post(
            f"{BASE}/discover",
            json={"portfolio_code": port.code, "target_date": TARGET.isoformat()},
            headers=viewer_headers,
        )

        assert resp.status_code == 403
        assert resp.json()["detail"] == {"error": "FORBIDDEN", "message": "需要管理员权限"}
        assert test_db.query(NavPriceException).count() == 0

    def test_unknown_portfolio_returns_404(self, client, admin_headers):
        resp = client.post(
            f"{BASE}/discover",
            json={"portfolio_code": "NOPE", "target_date": TARGET.isoformat()},
            headers=admin_headers,
        )

        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "NOT_FOUND"

    def test_repeat_discover_is_idempotent(self, client, admin_headers, test_db):
        port, _ = _make_blocked_portfolio(test_db, "DISC_12")
        payload = {"portfolio_code": port.code, "target_date": TARGET.isoformat()}

        first = client.post(f"{BASE}/discover", json=payload, headers=admin_headers)
        second = client.post(f"{BASE}/discover", json=payload, headers=admin_headers)

        assert len(first.json()["created"]) == 1
        assert second.json()["created"] == []
        assert len(second.json()["skipped"]) == 1
        assert second.json()["skipped"][0]["status"] == "candidate"
        assert test_db.query(NavPriceException).count() == 1

    def test_rejected_key_is_not_reproduced(self, client, admin_headers, test_db):
        """驳回后同一 (产品, 市场, 名义取价日) 不再重复产出候选。"""
        port, _ = _make_blocked_portfolio(test_db, "DISC_13")
        payload = {"portfolio_code": port.code, "target_date": TARGET.isoformat()}
        created = client.post(
            f"{BASE}/discover", json=payload, headers=admin_headers
        ).json()["created"][0]
        client.post(f"{BASE}/{created['id']}/reject", headers=admin_headers)

        again = client.post(f"{BASE}/discover", json=payload, headers=admin_headers)

        assert again.json()["created"] == []
        assert again.json()["skipped"][0]["status"] == "rejected"
        assert test_db.query(NavPriceException).count() == 1


class TestRaisePathDetailsShape:
    """L2 S1：两条 MISSING_NAV 抛出路径的 details 键集合必须相同。

    预校验（`generate_daily_snapshots` 的 `all(check_type == "price_data")` 分支）与生成
    （`_generate_portfolio_position`）都抛 `MISSING_NAV`，消费方不得按路径分支才能读到
    `portfolio_code` / `target_date`；路径本身由 `message` 区分。
    """

    def test_both_paths_share_details_keys(self, test_db, monkeypatch):
        port, product = _make_blocked_portfolio(test_db, "DISC_KEYS")

        with pytest.raises(BusinessError) as precheck_exc:
            generate_daily_snapshots(test_db, port.code, TARGET)

        # 预校验放行，走到 `_generate_portfolio_position` 的抛出路径（该函数自建持仓，
        # 与校验侧产品集合口径不同源，故此处不靠造口径差异，直接隔离被测分支）
        monkeypatch.setattr(
            "app.services.snapshot_service.validate_snapshot_dependencies",
            lambda *args, **kwargs: [
                {"check_type": "price_data", "status": "passed", "message": "净值数据完整"}
            ],
        )
        with pytest.raises(BusinessError) as generate_exc:
            generate_daily_snapshots(test_db, port.code, TARGET)

        assert precheck_exc.value.code == "MISSING_NAV"
        assert generate_exc.value.code == "MISSING_NAV"
        assert set(precheck_exc.value.details) == set(generate_exc.value.details)
        assert set(precheck_exc.value.details) == {
            "portfolio_code", "target_date", "missing", "missing_detail",
        }
        for details in (precheck_exc.value.details, generate_exc.value.details):
            assert details["portfolio_code"] == port.code
            assert details["target_date"] == TARGET.isoformat()
            assert details["missing"] == [
                f"{product.code}({product.market}) [T-1={NOMINAL.isoformat()}]"
            ]
            assert details["missing_detail"][0]["nominal_date"] == NOMINAL.isoformat()


class TestDiscoverUpstreamRecheck:
    """L2 S2：`recheck_upstream=true` 的端到端 wiring——请求 → 逐条复查 → 展平进 evidence。

    单测只覆盖 `recheck_nav_on_date` 函数本身；本组钉住「显式复查真的落到候选证据上」，
    避免 wiring 断裂时静默退化成「上游复查：未执行」而 admin 以为已复查过。
    """

    def test_recheck_upstream_lands_in_evidence(
        self, client, admin_headers, test_db, monkeypatch
    ):
        port, product = _make_blocked_portfolio(test_db, "DISC_RECHECK")
        sentinel = {
            "checked": True, "has_nav": False, "data_source": "tushare", "error": None,
        }
        calls = []

        def _fake_recheck(code, market, data_source, target_date):
            calls.append((code, market, data_source, target_date))
            return sentinel

        monkeypatch.setattr(
            "app.services.data_source_probe.recheck_nav_on_date", _fake_recheck
        )

        resp = client.post(
            f"{BASE}/discover",
            json={
                "portfolio_code": port.code,
                "target_date": TARGET.isoformat(),
                "recheck_upstream": True,
            },
            headers=admin_headers,
        )

        assert resp.status_code == 200, resp.json()
        assert calls == [
            (product.code, product.market, product.data_source, NOMINAL)
        ]
        assert resp.json()["created"][0]["evidence"]["upstream_recheck"] == sentinel

    def test_default_does_not_touch_upstream(
        self, client, admin_headers, test_db, monkeypatch
    ):
        """缺省（不复查）不得发起上游请求——外部依赖不进自动与缺省路径。"""
        port, _ = _make_blocked_portfolio(test_db, "DISC_NOCHECK")
        calls = []
        monkeypatch.setattr(
            "app.services.data_source_probe.recheck_nav_on_date",
            lambda *args, **kwargs: calls.append(args) or {},
        )

        resp = client.post(
            f"{BASE}/discover",
            json={"portfolio_code": port.code, "target_date": TARGET.isoformat()},
            headers=admin_headers,
        )

        assert resp.status_code == 200, resp.json()
        assert calls == []
        assert resp.json()["created"][0]["evidence"]["upstream_recheck"] is None
