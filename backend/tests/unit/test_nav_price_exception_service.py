"""#1198：产品级非披露日取价例外的登记、状态流转与读侧（service 层）。"""

import json
from datetime import date

import pytest

from app.constants.audit_actions import (
    ACTION_CONFIRM, ACTION_CREATE, ACTION_REJECT, ACTION_REVOKE,
    RESOURCE_NAV_PRICE_EXCEPTION,
)
from app.models import AuditLog, NavPriceException
from app.services import nav_price_exception_service as svc
from app.services.exceptions import BusinessError, NotFoundError
from tests.factories import create_product

PRICE_DATE = date(2025, 6, 9)


@pytest.fixture
def product(test_db):
    return create_product(
        test_db, code="EXC.OF", market="CN_OTC", product_type="OEF",
        asset_class_code="ASSET_BOND", nav_lag_days=1,
    )


def _create(db, product, **overrides):
    payload = {
        "product_code": product.code,
        "market": product.market,
        "price_date": PRICE_DATE,
        "reason": "基金合同非披露日（公告 2025-06-02）",
    }
    payload.update(overrides)
    return svc.create_manual(db, **payload)


def _add_candidate(db, product, status=svc.STATUS_CANDIDATE, price_date=PRICE_DATE):
    row = NavPriceException(
        product_code=product.code, market=product.market, price_date=price_date,
        treatment=svc.TREATMENT_CARRY_FORWARD, status=status,
        source=svc.SOURCE_AUTO,
    )
    db.add(row)
    db.flush()
    return row


def _audits(db):
    return db.query(AuditLog).filter(
        AuditLog.resource_type == RESOURCE_NAV_PRICE_EXCEPTION
    ).order_by(AuditLog.id).all()


class TestCreateManual:
    def test_creates_confirmed_manual_row(self, test_db, product):
        row = _create(test_db, product, source_ref="https://example.com/notice")

        assert row.id is not None
        assert row.status == svc.STATUS_CONFIRMED
        assert row.source == svc.SOURCE_MANUAL
        assert row.treatment == svc.TREATMENT_CARRY_FORWARD
        assert row.source_ref == "https://example.com/notice"
        assert row.confirmed_at is not None

    def test_writes_create_audit(self, test_db, product):
        row = _create(test_db, product)

        audits = _audits(test_db)
        assert [a.action for a in audits] == [ACTION_CREATE]
        assert audits[0].resource_id == str(row.id)
        assert json.loads(audits[0].new_value)["status"] == svc.STATUS_CONFIRMED

    def test_reason_is_required(self, test_db, product):
        with pytest.raises(BusinessError) as exc:
            _create(test_db, product, reason="   ")
        assert exc.value.code == "INVALID_PARAM"
        assert test_db.query(NavPriceException).count() == 0

    def test_source_ref_length_capped(self, test_db, product):
        with pytest.raises(BusinessError) as exc:
            _create(test_db, product, source_ref="x" * (svc.SOURCE_REF_MAX + 1))
        assert exc.value.code == "INVALID_PARAM"

    def test_unknown_product_rejected(self, test_db, product):
        with pytest.raises(NotFoundError) as exc:
            _create(test_db, product, product_code="NOPE.OF")
        assert exc.value.code == "NOT_FOUND"
        assert exc.value.http_status == 404

    def test_duplicate_key_rejected(self, test_db, product):
        first = _create(test_db, product)

        with pytest.raises(BusinessError) as exc:
            _create(test_db, product)
        assert exc.value.code == "ALREADY_EXISTS"
        assert exc.value.http_status == 400
        assert exc.value.details == {
            "existing_id": first.id,
            "existing_status": svc.STATUS_CONFIRMED,
        }
        assert test_db.query(NavPriceException).count() == 1


class TestStateTransitions:
    def test_confirm_candidate(self, test_db, product):
        row = _add_candidate(test_db, product)

        confirmed = svc.confirm(test_db, row.id, reason="管理人公告暂停申赎")

        assert confirmed.status == svc.STATUS_CONFIRMED
        assert confirmed.reason == "管理人公告暂停申赎"
        assert confirmed.source == svc.SOURCE_AUTO
        audit = _audits(test_db)[-1]
        assert audit.action == ACTION_CONFIRM
        assert json.loads(audit.old_value)["status"] == svc.STATUS_CANDIDATE
        assert json.loads(audit.new_value)["status"] == svc.STATUS_CONFIRMED

    @pytest.mark.parametrize("from_status", [svc.STATUS_REJECTED, svc.STATUS_REVOKED])
    def test_confirm_reactivates_rejected_and_revoked(self, test_db, product, from_status):
        row = _add_candidate(test_db, product, status=from_status)

        assert svc.confirm(test_db, row.id, reason="重新登记").status == svc.STATUS_CONFIRMED

    def test_confirm_already_confirmed_rejected(self, test_db, product):
        row = _create(test_db, product)

        with pytest.raises(BusinessError) as exc:
            svc.confirm(test_db, row.id, reason="重复确认")
        assert exc.value.code == "INVALID_STATUS"

    def test_confirm_requires_reason(self, test_db, product):
        row = _add_candidate(test_db, product)

        with pytest.raises(BusinessError) as exc:
            svc.confirm(test_db, row.id, reason="")
        assert exc.value.code == "INVALID_PARAM"
        assert row.status == svc.STATUS_CANDIDATE

    def test_confirm_keeps_source_ref_when_omitted(self, test_db, product):
        row = _add_candidate(test_db, product)
        row.source_ref = "https://example.com/keep"
        test_db.flush()

        confirmed = svc.confirm(test_db, row.id, reason="依据")
        assert confirmed.source_ref == "https://example.com/keep"

        svc.revoke(test_db, row.id)
        again = svc.confirm(test_db, row.id, reason="新依据", source_ref="https://example.com/new")
        assert again.source_ref == "https://example.com/new"

    def test_confirm_empty_source_ref_clears(self, test_db, product):
        """三态口径钉死：省略保留原值、显式空串清空（显式 null 由 router 拒 422）"""
        row = _add_candidate(test_db, product)
        row.source_ref = "https://example.com/old"
        test_db.flush()

        confirmed = svc.confirm(test_db, row.id, reason="依据", source_ref="")
        assert confirmed.source_ref is None

    def test_reject_only_from_candidate(self, test_db, product):
        row = _create(test_db, product)

        with pytest.raises(BusinessError) as exc:
            svc.reject(test_db, row.id)
        assert exc.value.code == "INVALID_STATUS"

        candidate = _add_candidate(test_db, product, price_date=date(2025, 6, 10))
        assert svc.reject(test_db, candidate.id).status == svc.STATUS_REJECTED
        assert _audits(test_db)[-1].action == ACTION_REJECT

    def test_revoke_only_from_confirmed(self, test_db, product):
        row = _add_candidate(test_db, product)

        with pytest.raises(BusinessError) as exc:
            svc.revoke(test_db, row.id)
        assert exc.value.code == "INVALID_STATUS"

        confirmed = svc.confirm(test_db, row.id, reason="依据")
        revoked = svc.revoke(test_db, confirmed.id)
        assert revoked.status == svc.STATUS_REVOKED
        assert _audits(test_db)[-1].action == ACTION_REVOKE

    def test_unknown_id_not_found(self, test_db, product):
        with pytest.raises(NotFoundError) as exc:
            svc.revoke(test_db, 999999)
        assert exc.value.code == "NOT_FOUND"


class TestReads:
    def test_get_confirmed_only_returns_confirmed(self, test_db, product):
        assert svc.get_confirmed(test_db, product.code, product.market, PRICE_DATE) is None

        candidate = _add_candidate(test_db, product)
        assert svc.get_confirmed(test_db, product.code, product.market, PRICE_DATE) is None

        svc.confirm(test_db, candidate.id, reason="依据")
        assert svc.get_confirmed(
            test_db, product.code, product.market, PRICE_DATE
        ).id == candidate.id

    def test_get_confirmed_is_exact_key(self, test_db, product):
        _create(test_db, product)

        assert svc.get_confirmed(
            test_db, product.code, product.market, date(2025, 6, 10)
        ) is None
        assert svc.get_confirmed(test_db, "OTHER.OF", product.market, PRICE_DATE) is None

    def test_get_confirmed_ignores_unknown_treatment(self, test_db, product):
        """已确认但 treatment 不可生效的行不得放行沿用（PR2 写入未知 treatment 的防线）"""
        row = _add_candidate(test_db, product)
        svc.confirm(test_db, row.id, reason="依据")
        row.treatment = "freeze_valuation"
        test_db.flush()

        assert svc.get_confirmed(test_db, product.code, product.market, PRICE_DATE) is None

    def test_list_filters_and_pagination(self, test_db, product):
        first = _create(test_db, product)
        second = _add_candidate(test_db, product, price_date=date(2025, 6, 10))

        items, total = svc.list_exceptions(test_db)
        assert total == 2
        assert [i.id for i in items] == [second.id, first.id]  # price_date 倒序

        items, total = svc.list_exceptions(test_db, status=svc.STATUS_CONFIRMED)
        assert total == 1 and items[0].id == first.id

        items, total = svc.list_exceptions(test_db, product_code="NOPE.OF")
        assert total == 0 and items == []

        items, total = svc.list_exceptions(test_db, page=2, page_size=1)
        assert total == 2 and [i.id for i in items] == [first.id]

    def test_list_rejects_unknown_status(self, test_db, product):
        with pytest.raises(BusinessError) as exc:
            svc.list_exceptions(test_db, status="unknown")
        assert exc.value.code == "INVALID_PARAM"
