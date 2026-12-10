import json
from unittest.mock import patch

import pytest

from app.models.asset_classification import AssetClassification
from app.models.audit_log import AuditLog
from app.models.product import Product
from app.services.exceptions import BusinessError
from app.services.product_service import batch_update_product_tags
from tests.factories import create_product


URL = "/api/products/batch-tags"


def entry(code, market="CN_OTC"):
    return {"code": code, "market": market}


def post(client, headers, products, tags):
    return client.post(URL, headers=headers, json={"products": products, "tags": tags})


def audits(db):
    return db.query(AuditLog).filter(AuditLog.resource_id.like("BT942%"))


def test_update_preserves_unspecified_and_audits_diff(client, admin_headers, test_db):
    product = create_product(test_db, code="BT942A")
    response = post(client, admin_headers, [entry(product.code)], {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 200
    assert response.json() == {
        "updated_count": 1, "unchanged_count": 0,
        "message": "已修改 1 只产品分类，0 只未变化",
    }
    test_db.refresh(product)
    assert product.style_code == "STYLE_GROWTH"
    assert product.region_code == "REGION_CN"
    assert product.data_source_status == "pending"
    audit = audits(test_db).one()
    assert audit.investor_code != "SYSTEM"
    assert audit.action == "update" and audit.resource_type == "product"
    assert json.loads(audit.old_value) == {"style_code": "STYLE_BALANCED"}
    assert json.loads(audit.new_value) == {"style_code": "STYLE_GROWTH"}


def test_noop_and_changed_counts(client, admin_headers, test_db):
    create_product(test_db, code="BT942A", style_code="STYLE_GROWTH")
    create_product(test_db, code="BT942B")
    response = post(client, admin_headers, [entry("BT942A"), entry("BT942B")],
                    {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 200
    assert response.json()["updated_count"] == 1
    assert response.json()["unchanged_count"] == 1
    assert audits(test_db).count() == 1
    again = post(client, admin_headers, [entry("BT942A"), entry("BT942B")],
                 {"style_code": "STYLE_GROWTH"})
    assert again.json()["updated_count"] == 0
    assert again.json()["unchanged_count"] == 2
    assert audits(test_db).count() == 1


def test_explicit_clear_optional_dimension(client, admin_headers, test_db):
    product = create_product(test_db, code="BT942A")
    response = post(client, admin_headers, [entry(product.code)], {"segment_code": None})
    assert response.status_code == 200
    test_db.refresh(product)
    assert product.segment_code is None
    assert product.asset_class_code == "ASSET_STOCK"


def test_asset_change_requires_explicit_dependent_clears(client, admin_headers, test_db):
    product = create_product(test_db, code="BT942A")
    response = post(client, admin_headers, [entry(product.code)], {"asset_class_code": "ASSET_CASH"})
    assert response.status_code == 422
    test_db.refresh(product)
    assert product.asset_class_code == "ASSET_STOCK"
    assert product.region_code == "REGION_CN"
    response = post(client, admin_headers, [entry(product.code)], {
        "asset_class_code": "ASSET_CASH", "region_code": None,
        "style_code": None, "size_code": None, "segment_code": None,
    })
    assert response.status_code == 200
    test_db.refresh(product)
    assert product.asset_class_code == "ASSET_CASH"
    assert product.region_code is None


def test_last_product_invalid_leaves_entire_batch_unmodified(client, admin_headers, test_db):
    first = create_product(test_db, code="BT942A")
    second = create_product(test_db, code="BT942B", asset_class_code="ASSET_CASH",
                            region_code=None, style_code=None, size_code=None, segment_code=None)
    response = post(client, admin_headers, [entry(first.code), entry(second.code)],
                    {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 422
    assert "BT942B(CN_OTC)" in response.json()["detail"]["message"]
    test_db.refresh(first)
    test_db.refresh(second)
    assert first.style_code == "STYLE_BALANCED"
    assert second.style_code is None
    assert audits(test_db).count() == 0


def test_service_prevalidates_before_any_write(test_db):
    first = create_product(test_db, code="BT942A")
    with pytest.raises(BusinessError):
        batch_update_product_tags(test_db, products=[("BT942A", "CN_OTC"), ("ABSENT", "CN_OTC")],
                                  tags={"style_code": "STYLE_GROWTH"})
    test_db.commit()
    test_db.refresh(first)
    assert first.style_code == "STYLE_BALANCED"
    assert audits(test_db).count() == 0


def test_service_respects_callers_transaction(test_db):
    product = create_product(test_db, code="BT942A")
    with patch.object(test_db, "commit", side_effect=AssertionError("service committed")):
        batch_update_product_tags(test_db, products=[("BT942A", "CN_OTC")],
                                  tags={"style_code": "STYLE_GROWTH"})
    test_db.rollback()
    test_db.refresh(product)
    assert product.style_code == "STYLE_BALANCED"
    assert audits(test_db).count() == 0


def test_unchanged_inactive_value_does_not_block_other_field(client, admin_headers, test_db):
    product = create_product(test_db, code="BT942A")
    test_db.query(AssetClassification).filter_by(code="STYLE_BALANCED").one().is_active = False
    test_db.commit()
    response = post(client, admin_headers, [entry(product.code)],
                    {"style_code": "STYLE_BALANCED", "segment_code": None})
    assert response.status_code == 200
    test_db.refresh(product)
    assert product.style_code == "STYLE_BALANCED"
    assert product.segment_code is None


def test_new_inactive_value_is_rejected(client, admin_headers, test_db):
    product = create_product(test_db, code="BT942A")
    test_db.query(AssetClassification).filter_by(code="STYLE_GROWTH").one().is_active = False
    test_db.commit()
    response = post(client, admin_headers, [entry(product.code)], {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 422
    test_db.refresh(product)
    assert product.style_code == "STYLE_BALANCED"
    assert audits(test_db).count() == 0


@pytest.mark.parametrize("tags", [
    {}, None, {"name": "wrong"}, {"data_source": "akshare"}, {"region_code": None},
    {"style_code": "ABSENT"}, {"style_code": "REGION_CN"}, {"style_code": ""},
])
def test_invalid_patch_zero_write(client, admin_headers, test_db, tags):
    product = create_product(test_db, code="BT942A")
    response = post(client, admin_headers, [entry(product.code)], tags)
    assert response.status_code == 422
    test_db.refresh(product)
    assert product.style_code == "STYLE_BALANCED"
    assert product.region_code == "REGION_CN"
    assert audits(test_db).count() == 0


@pytest.mark.parametrize("products", [
    [], None, [entry("BT942A"), entry("BT942A")], [entry("BT942A"), entry("ABSENT")],
    [entry(" ")], [entry(None)], [entry("BT942A", None)], [entry("BT942A", "")],
    [entry(f"OVER{i}") for i in range(51)],
    [{"code": "BT942A", "market": "CN_OTC", "force": True}],
])
def test_invalid_product_list_zero_write(client, admin_headers, test_db, products):
    product = create_product(test_db, code="BT942A")
    response = post(client, admin_headers, products, {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 422
    test_db.refresh(product)
    assert product.style_code == "STYLE_BALANCED"
    assert audits(test_db).count() == 0


@pytest.mark.parametrize("kind", ["CASH", "IN_TRANSIT"])
def test_virtual_rejected_even_with_nonempty_market(client, admin_headers, test_db, kind):
    create_product(test_db, code="BT942V", product_type=kind)
    response = post(client, admin_headers, [entry("BT942V")], {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 422
    assert "系统虚拟产品" in response.json()["detail"]["message"]


def test_same_code_different_markets_are_independent(client, admin_headers, test_db):
    create_product(test_db, code="BT942D", market="CN_EXCHANGE")
    create_product(test_db, code="BT942D", market="CN_OTC")
    response = post(client, admin_headers, [entry("BT942D", "CN_EXCHANGE")],
                    {"style_code": "STYLE_GROWTH"})
    assert response.status_code == 200
    rows = {p.market: p for p in test_db.query(Product).filter_by(code="BT942D")}
    assert rows["CN_EXCHANGE"].style_code == "STYLE_GROWTH"
    assert rows["CN_OTC"].style_code == "STYLE_BALANCED"


def test_admin_required(client, viewer_headers, test_db):
    create_product(test_db, code="BT942A")
    assert post(client, viewer_headers, [entry("BT942A")], {"segment_code": None}).status_code == 403
    assert post(client, {}, [entry("BT942A")], {"segment_code": None}).status_code == 401


def test_unknown_top_level_field_rejected(client, admin_headers, test_db):
    create_product(test_db, code="BT942A")
    response = client.post(URL, headers=admin_headers, json={
        "products": [entry("BT942A")], "tags": {"segment_code": None}, "force": True,
    })
    assert response.status_code == 422
