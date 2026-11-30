# ============================================================================
# 集成测试：issue #976 更新可用现金（参照值 / 快照闸门 / computed_value 退役）
# ============================================================================
# 覆盖：
# 1. GET cash-position/reference 字段与语义（严格早于 D 的基线、blocked_reason 优先级）
# 2. scalar 与 batch 的 exclude_override_on 口径一致
# 3. 审计 new_value.reference_cash；POST/list 载荷不再出现 computed_value
# 4. 审计日志按 resource_type/resource_id 过滤（详情弹窗取数口径）
# ============================================================================

import json
from datetime import date
from decimal import Decimal

import pytest

from app.services.position_service import (
    calculate_available_cash,
    calculate_available_cash_batch,
)
from tests.factories import (
    create_portfolio,
    create_platform,
    create_position_snapshot,
    create_value_snapshot,
    ensure_trading_day,
)

D0 = date(2025, 6, 6)    # 周五：基线快照日
D1 = date(2025, 6, 9)    # 周一：更新日（烘焙进 D1 快照）
D2 = date(2025, 6, 10)   # 周二：无快照
PL = "MYCF"
REF_REF = "/api/positions/portfolio"


def _seed(db, code, cash=5000):
    create_portfolio(db, code=code, status="active")
    create_platform(db, code=PL)
    for d in (D0, D1):
        ensure_trading_day(db, d, is_open=True)
    ensure_trading_day(db, D2, is_open=True)
    create_position_snapshot(
        db, code, "CASH", "", D0, cash_amount=cash, unit_price=None,
        cost_price=None, market_value=cash, platform_code=PL,
    )
    create_value_snapshot(db, code, D0, total_value=cash, total_shares=cash,
                          unit_price=1.0)


def _bake(db, code, day, cash):
    """把当日更新的效果直接落成快照（模拟「生成快照后」的 baked 形态）。"""
    create_position_snapshot(
        db, code, "CASH", "", day, cash_amount=cash, unit_price=None,
        cost_price=None, market_value=cash, platform_code=PL,
    )
    create_value_snapshot(db, code, day, total_value=cash, total_shares=cash,
                          unit_price=1.0)


def _post(client, headers, code, amount, update_date):
    return client.post(
        f"{REF_REF}/{code}/cash-position",
        json={
            "platform_code": PL,
            "cash_amount": amount,
            "update_date": update_date.isoformat(),
        },
        headers=headers,
    )


def _reference(client, headers, code, value_date, platform=PL):
    return client.get(
        f"{REF_REF}/{code}/cash-position/reference",
        params={"platform_code": platform, "value_date": value_date.isoformat()},
        headers=headers,
    )


class TestReferenceEndpoint:

    def test_unbaked_update_reference_is_pre_update_available(
        self, client, admin_headers, test_db
    ):
        code = "REF_P1"
        _seed(test_db, code)
        assert _post(client, admin_headers, code, 6000, D1).status_code == 200

        body = _reference(client, admin_headers, code, D1).json()
        assert body["platform_code"] == PL
        assert body["value_date"] == D1.isoformat()
        assert set(body) == {
            "platform_code", "value_date", "available", "is_trading_day",
            "baseline_snapshot_date", "latest_snapshot_date", "snapshot_covered",
            "has_override", "override_value", "blocked_reason",
        }
        assert Decimal(body["available"]) == Decimal("5000")   # 更新前可用现金
        assert body["baseline_snapshot_date"] == D0.isoformat()
        assert body["latest_snapshot_date"] == D0.isoformat()
        assert body["snapshot_covered"] is False
        assert body["has_override"] is True
        assert Decimal(body["override_value"]) == Decimal("6000")
        assert body["is_trading_day"] is True
        assert body["blocked_reason"] is None

    def test_baked_update_reference_uses_strictly_earlier_baseline(
        self, client, admin_headers, test_db
    ):
        """D 的更新已烘焙进 D 快照：参照值仍取 D0 基线，而非 D 快照里被覆盖的值。"""
        code = "REF_P2"
        _seed(test_db, code)
        assert _post(client, admin_headers, code, 6000, D1).status_code == 200
        _bake(test_db, code, D1, 6000)

        body = _reference(client, admin_headers, code, D1).json()
        assert Decimal(body["available"]) == Decimal("5000")
        assert body["baseline_snapshot_date"] == D0.isoformat()
        assert body["latest_snapshot_date"] == D1.isoformat()
        assert body["snapshot_covered"] is True
        assert body["blocked_reason"] == "snapshot_covered"
        # 正常口径（含 D 快照）确实是 6000——两条口径的差异才说明参照值排除了 D 的更新
        assert calculate_available_cash(
            test_db, code, platform_code=PL, as_of_date=D1
        ) == Decimal("6000")

        later = _reference(client, admin_headers, code, D2).json()
        assert Decimal(later["available"]) == Decimal("6000")  # D2 基线 = D1 快照
        assert later["has_override"] is False
        assert later["override_value"] is None
        assert later["blocked_reason"] is None

    def test_non_trading_day_takes_priority_over_snapshot_covered(
        self, client, admin_headers, test_db
    ):
        code = "REF_P3"
        _seed(test_db, code)
        _bake(test_db, code, D1, 6000)
        ensure_trading_day(test_db, D1, is_open=True).is_open = False
        test_db.commit()

        body = _reference(client, admin_headers, code, D1).json()
        assert body["is_trading_day"] is False
        assert body["snapshot_covered"] is True
        assert body["blocked_reason"] == "non_trading_day"

    def test_reference_without_snapshot_or_override(self, client, admin_headers, test_db):
        code = "REF_P4"
        _seed(test_db, code)
        body = _reference(client, admin_headers, code, D2).json()
        assert Decimal(body["available"]) == Decimal("5000")
        assert body["has_override"] is False
        assert body["baseline_snapshot_date"] == D0.isoformat()
        assert body["latest_snapshot_date"] == D0.isoformat()

    def test_unknown_portfolio_404(self, client, admin_headers):
        resp = _reference(client, admin_headers, "REF_NOPE", D1)
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "PORTFOLIO_NOT_FOUND"

    def test_reference_is_admin_only(self, client, viewer_headers, test_db):
        code = "REF_P5"
        _seed(test_db, code)
        assert _reference(client, viewer_headers, code, D1).status_code == 403

    def test_scalar_and_batch_exclusion_agree(self, test_db):
        code = "REF_P6"
        _seed(test_db, code)
        _bake(test_db, code, D1, 6000)
        keys = {(PL, D0), (PL, D1), (PL, D2), (None, D1), ("", D2)}
        batch = calculate_available_cash_batch(
            test_db, code, keys, exclude_override_on_key_date=True
        )
        for key in keys:
            assert batch[key] == calculate_available_cash(
                test_db, code, platform_code=key[0], as_of_date=key[1],
                exclude_override_on=key[1],
            ), key


class TestRetiredComputedValue:

    def test_update_payload_and_audit_carry_reference_cash_not_computed(
        self, client, admin_headers, test_db
    ):
        code = "REF_A1"
        _seed(test_db, code)
        resp = _post(client, admin_headers, code, 6000, D1)
        assert resp.status_code == 200
        data = resp.json()
        assert "computed_value" not in data
        assert data["requires_snapshot_regen"] is False

        item = client.get(
            f"{REF_REF}/{code}/cash-position", headers=admin_headers
        ).json()["items"][0]
        assert "computed_value" not in item
        assert item["updated_at"]
        override_id = item["id"]

        logs = client.get(
            "/api/system/logs/audit",
            params={"resource_type": "manual_market_value",
                    "resource_id": override_id},
            headers=admin_headers,
        ).json()
        assert logs["total"] == 1
        new = json.loads(logs["items"][0]["new_value"])
        assert Decimal(str(new["reference_cash"])) == Decimal("5000")
        assert "computed_value" not in new
        assert new["market_value"] == "6000.00"

    def test_audit_filters_by_resource(self, client, admin_headers, test_db):
        code = "REF_A2"
        _seed(test_db, code)
        assert _post(client, admin_headers, code, 6100, D1).status_code == 200
        assert _post(client, admin_headers, code, 6200, D2).status_code == 200
        items = client.get(
            f"{REF_REF}/{code}/cash-position", headers=admin_headers
        ).json()["items"]
        by_date = {row["value_date"]: row["id"] for row in items}
        # 第二条是同键 upsert？不——D1/D2 是两条独立记录（平台+日期唯一键）
        assert len(by_date) == 2

        def fetch(**params):
            return client.get(
                "/api/system/logs/audit", params=params, headers=admin_headers
            ).json()

        only_d1 = fetch(resource_type="manual_market_value",
                        resource_id=by_date[D1.isoformat()])
        assert only_d1["total"] == 1
        assert only_d1["items"][0]["resource_id"] == str(by_date[D1.isoformat()])

        mine = fetch(resource_type="manual_market_value")
        assert mine["total"] == 2
        assert {row["resource_id"] for row in mine["items"]} == {
            str(v) for v in by_date.values()
        }
        # 单独 resource_id 也生效；不存在的 id → 0 条
        assert fetch(resource_id=by_date[D2.isoformat()])["total"] == 1
        assert fetch(resource_type="manual_market_value", resource_id="999999")[
            "total"
        ] == 0