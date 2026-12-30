"""#1198：取价例外 REST 端点（权限、契约与显式 null 收口）。"""

from datetime import date

import pytest

from app.models import NavPriceException
from app.services import nav_price_exception_service as svc
from tests.factories import create_product

PRICE_DATE = date(2025, 6, 9)
BASE = "/api/nav-exceptions"


@pytest.fixture
def product(test_db):
    return create_product(
        test_db, code="APIEXC.OF", market="CN_OTC", product_type="OEF",
        asset_class_code="ASSET_BOND", nav_lag_days=1,
    )


def _payload(product, **overrides):
    body = {
        "product_code": product.code,
        "market": product.market,
        "price_date": PRICE_DATE.isoformat(),
        "reason": "基金合同非披露日（公告 2025-06-02）",
    }
    body.update(overrides)
    return body


def _add_candidate(test_db, product, price_date=PRICE_DATE):
    row = NavPriceException(
        product_code=product.code, market=product.market, price_date=price_date,
        treatment=svc.TREATMENT_CARRY_FORWARD, status=svc.STATUS_CANDIDATE,
        source=svc.SOURCE_AUTO,
    )
    test_db.add(row)
    test_db.commit()
    test_db.refresh(row)
    return row


class TestCreate:
    def test_admin_creates_confirmed_exception(self, client, admin_headers, product):
        resp = client.post(BASE, json=_payload(product), headers=admin_headers)

        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["status"] == "confirmed"
        assert body["source"] == "manual"
        assert body["treatment"] == "carry_forward"
        assert body["price_date"] == PRICE_DATE.isoformat()
        assert body["reason"] == "基金合同非披露日（公告 2025-06-02）"

    def test_viewer_cannot_create(self, client, viewer_headers, product):
        resp = client.post(BASE, json=_payload(product), headers=viewer_headers)

        assert resp.status_code == 403
        assert resp.json()["detail"] == {"error": "FORBIDDEN", "message": "需要管理员权限"}

    def test_blank_reason_rejected_without_row(self, client, admin_headers, test_db, product):
        resp = client.post(BASE, json=_payload(product, reason="  "), headers=admin_headers)

        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_PARAM"
        assert test_db.query(NavPriceException).count() == 0

    def test_duplicate_key_returns_400(self, client, admin_headers, product):
        first = client.post(BASE, json=_payload(product), headers=admin_headers)
        assert first.status_code == 200

        resp = client.post(BASE, json=_payload(product), headers=admin_headers)
        assert resp.status_code == 400
        detail = resp.json()["detail"]
        assert detail["error"] == "ALREADY_EXISTS"
        assert detail["details"]["existing_id"] == first.json()["id"]

    def test_unknown_product_returns_404(self, client, admin_headers, product):
        resp = client.post(
            BASE, json=_payload(product, product_code="NOPE.OF"), headers=admin_headers,
        )

        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "NOT_FOUND"


class TestTransitions:
    def test_confirm_candidate(self, client, admin_headers, test_db, product):
        row = _add_candidate(test_db, product)

        resp = client.post(
            f"{BASE}/{row.id}/confirm",
            json={"reason": "管理人公告暂停申赎"},
            headers=admin_headers,
        )

        assert resp.status_code == 200, resp.json()
        assert resp.json()["status"] == "confirmed"
        assert resp.json()["reason"] == "管理人公告暂停申赎"

    def test_confirm_explicit_null_source_ref_rejected(
        self, client, admin_headers, test_db, product,
    ):
        row = _add_candidate(test_db, product)

        resp = client.post(
            f"{BASE}/{row.id}/confirm",
            json={"reason": "依据", "source_ref": None},
            headers=admin_headers,
        )

        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_PARAM"
        test_db.refresh(row)
        assert row.status == svc.STATUS_CANDIDATE

    def test_confirm_missing_reason_rejected(self, client, admin_headers, test_db, product):
        row = _add_candidate(test_db, product)

        resp = client.post(f"{BASE}/{row.id}/confirm", json={}, headers=admin_headers)

        assert resp.status_code == 422

    def test_reject_then_confirm_again(self, client, admin_headers, test_db, product):
        row = _add_candidate(test_db, product)

        rejected = client.post(f"{BASE}/{row.id}/reject", headers=admin_headers)
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"

        confirmed = client.post(
            f"{BASE}/{row.id}/confirm", json={"reason": "复核后确认"}, headers=admin_headers,
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["status"] == "confirmed"

    def test_revoke_confirmed(self, client, admin_headers, test_db, product):
        created = client.post(BASE, json=_payload(product), headers=admin_headers)
        exception_id = created.json()["id"]

        resp = client.post(f"{BASE}/{exception_id}/revoke", headers=admin_headers)

        assert resp.status_code == 200
        assert resp.json()["status"] == "revoked"

    def test_viewer_cannot_transition(self, client, viewer_headers, test_db, product):
        row = _add_candidate(test_db, product)

        for action in ("confirm", "reject", "revoke"):
            body = {"reason": "依据"} if action == "confirm" else None
            resp = client.post(f"{BASE}/{row.id}/{action}", json=body, headers=viewer_headers)
            assert resp.status_code == 403, action

    def test_unknown_id_returns_404(self, client, admin_headers, product):
        resp = client.post(f"{BASE}/999999/revoke", headers=admin_headers)

        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "NOT_FOUND"


class TestList:
    def test_viewer_can_list_and_filter(self, client, admin_headers, viewer_headers,
                                        test_db, product):
        client.post(BASE, json=_payload(product), headers=admin_headers)
        _add_candidate(test_db, product, price_date=date(2025, 6, 10))

        resp = client.get(BASE, headers=viewer_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 2
        assert len(body["items"]) == 2

        filtered = client.get(f"{BASE}?status=confirmed", headers=viewer_headers)
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["status"] == "confirmed"

        by_product = client.get(
            f"{BASE}?product_code={product.code}&market={product.market}",
            headers=viewer_headers,
        )
        assert by_product.json()["total"] == 2

    def test_unknown_status_rejected(self, client, viewer_headers, product):
        resp = client.get(f"{BASE}?status=unknown", headers=viewer_headers)

        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_PARAM"

    @pytest.mark.parametrize("query", ["page=0", "page=-1", "page_size=0", "page_size=101"])
    def test_pagination_out_of_range_rejected(self, client, viewer_headers, query):
        """分页边界由 FastAPI 收口成 422，不得让负 offset 落成数据库 500"""
        resp = client.get(f"{BASE}?{query}", headers=viewer_headers)

        assert resp.status_code == 422
