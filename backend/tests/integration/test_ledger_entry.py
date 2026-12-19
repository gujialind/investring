# ============================================================================
# 集成测试：台账市值台账 CRUD（#905 PR2，验收 5：非交易日/稀疏/改某日不重算/留痕）
# ============================================================================

import pytest

from datetime import date
from decimal import Decimal

from tests.factories import create_portfolio, create_investor
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from app.database import get_db
from app.main import app
from app.models.ledger_entry import LedgerEntry
from app.models.ledger_flow import LedgerFlow
from app.models.audit_log import AuditLog
from app.services import ledger_service
from tests.factories import create_platform


@pytest.fixture
def ledger_port(test_db):
    create_investor(test_db, code="INV_LE")
    return create_portfolio(test_db, code="LE_PORT", kind="ledger",
                            owner_investor_code="INV_LE", status="active")


def _create_entry(client, headers, code="LE_PORT", value_date="2026-01-05", mv="10000.0000"):
    return client.post(
        f"/api/portfolios/{code}/ledger/entries",
        json={"platform_code": "MYCF", "value_date": value_date,
              "market_value": mv, "asset_kind": "non_cash"},
        headers=headers,
    )


class TestLedgerEntryCRUD:
    def test_create_entry(self, client, admin_headers, test_db, ledger_port):
        resp = _create_entry(client, admin_headers)
        assert resp.status_code == 200
        d = resp.json()
        assert d["market_value"] == 10000.0
        assert d["asset_kind"] == "non_cash"
        assert d["platform_code"] == "MYCF"

    def test_non_trading_day_allowed(self, client, admin_headers, test_db, ledger_port):
        # 2026-01-03 是周六（非交易日），台账 D3 允许任意自然日
        resp = _create_entry(client, admin_headers, value_date="2026-01-03")
        assert resp.status_code == 200

    def test_duplicate_entry_rejected(self, client, admin_headers, test_db, ledger_port):
        assert _create_entry(client, admin_headers).status_code == 200
        resp = _create_entry(client, admin_headers)
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "ALREADY_EXISTS"

    def test_sparse_dates_independent(self, client, admin_headers, test_db, ledger_port):
        assert _create_entry(client, admin_headers, value_date="2026-01-05").status_code == 200
        assert _create_entry(client, admin_headers, value_date="2026-02-10").status_code == 200
        entries = test_db.query(LedgerEntry).filter_by(portfolio_code="LE_PORT").all()
        assert len(entries) == 2

    def test_update_entry(self, client, admin_headers, test_db, ledger_port):
        eid = _create_entry(client, admin_headers).json()["id"]
        resp = client.put(f"/api/portfolios/LE_PORT/ledger/entries/{eid}",
                          json={"market_value": "11000.0000"}, headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["market_value"] == 11000.0

    def test_update_no_recalc_other_day(self, client, admin_headers, test_db, ledger_port):
        e1 = _create_entry(client, admin_headers, value_date="2026-01-05", mv="10000").json()["id"]
        _create_entry(client, admin_headers, value_date="2026-01-06", mv="20000")
        client.put(f"/api/portfolios/LE_PORT/ledger/entries/{e1}",
                   json={"market_value": "12345"}, headers=admin_headers)
        # 改 D1 不触发 D2 重算：D2 存储行原值不变
        d2 = test_db.query(LedgerEntry).filter_by(
            portfolio_code="LE_PORT", value_date="2026-01-06").first()
        assert float(d2.market_value) == 20000.0

    def test_delete_entry(self, client, admin_headers, test_db, ledger_port):
        eid = _create_entry(client, admin_headers).json()["id"]
        resp = client.delete(f"/api/portfolios/LE_PORT/ledger/entries/{eid}", headers=admin_headers)
        assert resp.status_code == 200
        assert test_db.query(LedgerEntry).filter_by(id=eid).first() is None

    def test_audit_trail(self, client, admin_headers, test_db, ledger_port):
        eid = _create_entry(client, admin_headers).json()["id"]
        client.put(f"/api/portfolios/LE_PORT/ledger/entries/{eid}",
                   json={"market_value": "9999"}, headers=admin_headers)
        client.delete(f"/api/portfolios/LE_PORT/ledger/entries/{eid}", headers=admin_headers)
        actions = [a.action for a in test_db.query(AuditLog).filter_by(
            resource_type="ledger_entry").all()]
        assert "create" in actions and "update" in actions and "delete" in actions

    def test_draft_rejected(self, client, admin_headers, test_db):
        create_investor(test_db, code="INV_LD")
        create_portfolio(test_db, code="LE_DRAFT", kind="ledger",
                         owner_investor_code="INV_LD", status="draft")
        resp = _create_entry(client, admin_headers, code="LE_DRAFT")
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "PORTFOLIO_NOT_ACTIVE"

    def test_nav_rejected(self, client, admin_headers, test_db):
        create_portfolio(test_db, code="NAV_LE", status="active")
        resp = _create_entry(client, admin_headers, code="NAV_LE")
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "PORTFOLIO_KIND_NOT_ALLOWED"

    def test_negative_market_value_rejected(self, client, admin_headers, test_db, ledger_port):
        resp = _create_entry(client, admin_headers, mv="-1")
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_AMOUNT"


class TestLedgerFlowCRUD:
    @pytest.fixture(autouse=True)
    def valuations(self, test_db, ledger_port):
        for day in (5, 6):
            test_db.add(LedgerEntry(portfolio_code="LE_PORT", platform_code="MYCF",
                                   value_date=date(2026, 1, day), market_value=Decimal("10000"),
                                   asset_kind="non_cash"))
        test_db.flush()

    def test_create_flow_and_list(self, client, admin_headers, test_db, ledger_port):
        resp = client.post("/api/portfolios/LE_PORT/ledger/flows",
                           json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                 "direction": "inflow", "amount": "10000.00"},
                           headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["amount"] == 10000.0
        assert resp.json()["warnings"] == []
        lst = client.get("/api/portfolios/LE_PORT/ledger/flows", headers=admin_headers)
        assert len(lst.json()) == 1

    def test_same_day_multiple_flows(self, client, admin_headers, test_db, ledger_port):
        for _ in range(2):
            resp = client.post("/api/portfolios/LE_PORT/ledger/flows",
                               json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                     "direction": "inflow", "amount": "100"},
                               headers=admin_headers)
            assert resp.status_code == 200

    def test_outflow_negative_net_warns(self, client, admin_headers, test_db, ledger_port):
        client.post("/api/portfolios/LE_PORT/ledger/flows",
                    json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                          "direction": "inflow", "amount": "100"}, headers=admin_headers)
        resp = client.post("/api/portfolios/LE_PORT/ledger/flows",
                           json={"platform_code": "MYCF", "flow_date": "2026-01-06",
                                 "direction": "outflow", "amount": "200"}, headers=admin_headers)
        assert resp.status_code == 200
        assert any("累计撤资已超过累计注资" in w for w in resp.json()["warnings"])

    def test_zero_amount_rejected(self, client, admin_headers, test_db, ledger_port):
        resp = client.post("/api/portfolios/LE_PORT/ledger/flows",
                           json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                 "direction": "inflow", "amount": "0"}, headers=admin_headers)
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "INVALID_AMOUNT"

    @pytest.mark.parametrize("amount", ["1e30", "-1e30"])
    def test_oversized_amount_rejected_without_writes(self, client, admin_headers, test_db, ledger_port, amount):
        response = client.post("/api/portfolios/LE_PORT/ledger/flows", headers=admin_headers,
                               json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                     "direction": "inflow", "amount": amount})
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["error"] == "INVALID_AMOUNT"
        assert test_db.query(LedgerFlow).filter_by(portfolio_code="LE_PORT").count() == 0
        assert test_db.query(AuditLog).filter_by(resource_type="ledger_flow").count() == 0

    def test_invalid_direction_rejected(self, client, admin_headers, test_db, ledger_port):
        resp = client.post("/api/portfolios/LE_PORT/ledger/flows",
                           json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                 "direction": "foo", "amount": "100"}, headers=admin_headers)
        assert resp.status_code == 422

    def test_update_and_delete_flow(self, client, admin_headers, test_db, ledger_port):
        fid = client.post("/api/portfolios/LE_PORT/ledger/flows",
                          json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                "direction": "inflow", "amount": "100"}, headers=admin_headers).json()["id"]
        up = client.put(f"/api/portfolios/LE_PORT/ledger/flows/{fid}",
                        json={"amount": "200"}, headers=admin_headers)
        assert up.status_code == 200 and up.json()["amount"] == 200.0
        de = client.delete(f"/api/portfolios/LE_PORT/ledger/flows/{fid}", headers=admin_headers)
        assert de.status_code == 200


class TestLedgerFlowValuationGuard:
    def test_create_requires_same_portfolio_platform_date(self, client, admin_headers, test_db, ledger_port):
        create_platform(test_db, code="OTHER_PLATFORM")
        _create_entry(client, admin_headers)
        for platform, when in [("OTHER_PLATFORM", "2026-01-05"), ("MYCF", "2026-01-06")]:
            response = client.post("/api/portfolios/LE_PORT/ledger/flows", headers=admin_headers,
                                   json={"platform_code": platform, "flow_date": when,
                                         "direction": "inflow", "amount": "100"})
            assert response.status_code == 422
            assert response.json()["detail"]["error"] == "LEDGER_FLOW_REQUIRES_VALUATION"
            assert "市值" in response.json()["detail"]["message"]
        assert test_db.query(LedgerFlow).filter_by(portfolio_code="LE_PORT").count() == 0

    def test_other_portfolio_valuation_does_not_match(self, client, admin_headers, test_db, ledger_port):
        create_portfolio(test_db, code="OTHER_LEDGER", kind="ledger", status="active",
                         owner_investor_code="INV_LE")
        test_db.add(LedgerEntry(portfolio_code="OTHER_LEDGER", platform_code="MYCF",
                               value_date=date(2026, 1, 5), market_value=Decimal("100"), asset_kind="cash"))
        test_db.flush()
        response = client.post("/api/portfolios/LE_PORT/ledger/flows", headers=admin_headers,
                               json={"platform_code": "MYCF", "flow_date": "2026-01-05",
                                     "direction": "inflow", "amount": "100"})
        assert response.status_code == 422
        assert response.json()["detail"]["error"] == "LEDGER_FLOW_REQUIRES_VALUATION"

    def test_date_change_rejected_but_history_edits_allowed(self, client, admin_headers, test_db, ledger_port):
        # 旧数据可能未配估值：金额/方向/备注以及原样提交日期仍允许纠错。
        flow = LedgerFlow(portfolio_code="LE_PORT", platform_code="MYCF", flow_date=date(2026, 1, 5),
                          direction="inflow", amount=Decimal("100"))
        test_db.add(flow)
        test_db.flush()
        url = f"/api/portfolios/LE_PORT/ledger/flows/{flow.id}"
        response = client.put(url, headers=admin_headers,
                              json={"flow_date": "2026-01-06", "amount": "999"})
        assert response.status_code == 422
        assert response.json()["detail"]["error"] == "LEDGER_FLOW_REQUIRES_VALUATION"
        assert flow.flow_date == date(2026, 1, 5)
        assert flow.amount == Decimal("100")
        response = client.put(url, headers=admin_headers,
                              json={"flow_date": "2026-01-05", "amount": "200",
                                    "direction": "outflow", "note": "历史纠错"})
        assert response.status_code == 200, response.text
        assert response.json()["amount"] == 200.0
        assert response.json()["direction"] == "outflow"
        assert response.json()["note"] == "历史纠错"
        _create_entry(client, admin_headers, value_date="2026-01-06")
        response = client.put(url, headers=admin_headers, json={"flow_date": "2026-01-06"})
        assert response.status_code == 200, response.text
        assert response.json()["flow_date"] == "2026-01-06"
        test_db.refresh(flow)
        assert flow.flow_date == date(2026, 1, 6)


class TestLedgerUpdates:
    def test_entries_then_flows_single_commit_and_enriched_response(
        self, client, admin_headers, test_db, ledger_port, monkeypatch
    ):
        _create_entry(client, admin_headers, value_date="2026-01-01", mv="1000")
        commits = []
        commit = test_db.commit

        def capture():
            commits.append(True)
            commit()

        monkeypatch.setattr(test_db, "commit", capture)
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-11",
                                     "entries": [{"platform_code": "MYCF", "market_value": "1210"}],
                                     "flows": [{"platform_code": "MYCF", "direction": "inflow", "amount": "100"}]})
        assert response.status_code == 200, response.text
        assert commits == [True]
        payload = response.json()
        assert set(payload) == {"value_date", "entries", "flows", "warnings"}
        assert payload["value_date"] == "2026-01-11"
        assert payload["entries"][0]["prev_return"] == 11.0
        assert payload["entries"][0]["prev_value_date"] == "2026-01-01"
        assert payload["entries"][0]["prev_return_reason"] is None
        assert payload["entries"][0]["created_by"] is not None
        assert payload["flows"][0]["flow_date"] == "2026-01-11"
        assert payload["warnings"] == []
        listed = client.get("/api/portfolios/LE_PORT/ledger/entries", headers=admin_headers).json()
        assert listed[-1]["prev_return"] == payload["entries"][0]["prev_return"]
        assert test_db.query(AuditLog).filter(AuditLog.resource_type.in_(["ledger_entry", "ledger_flow"])).count() == 3

    def test_multi_platform_updates_use_own_previous_dates(self, client, admin_headers, test_db, ledger_port):
        create_platform(test_db, code="UPDATE_MULTI")
        _create_entry(client, admin_headers, value_date="2026-01-01", mv="100")
        client.post("/api/portfolios/LE_PORT/ledger/entries", headers=admin_headers,
                    json={"platform_code": "UPDATE_MULTI", "value_date": "2026-01-06", "market_value": "200"})
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-11", "entries": [
                                   {"platform_code": "MYCF", "market_value": "121"},
                                   {"platform_code": "UPDATE_MULTI", "market_value": "241"}], "flows": [
                                   {"platform_code": "MYCF", "direction": "inflow", "amount": "10"},
                                   {"platform_code": "UPDATE_MULTI", "direction": "inflow", "amount": "20"}]})
        assert response.status_code == 200, response.text
        rows = {row["platform_code"]: row for row in response.json()["entries"]}
        assert rows["MYCF"]["prev_return"] == 11.0
        assert rows["MYCF"]["prev_value_date"] == "2026-01-01"
        assert rows["UPDATE_MULTI"]["prev_return"] == 10.5
        assert rows["UPDATE_MULTI"]["prev_value_date"] == "2026-01-06"

    def test_service_owns_no_commit_or_rollback(self, test_db, ledger_port, monkeypatch):
        def fail_boundary():
            raise AssertionError("service 不能提交或回滚调用方事务")

        monkeypatch.setattr(test_db, "commit", fail_boundary)
        monkeypatch.setattr(test_db, "rollback", fail_boundary)
        result = ledger_service.create_update(
            test_db, portfolio_code="LE_PORT", value_date=date(2026, 1, 5),
            entries=[{"platform_code": "MYCF", "market_value": "100"}],
            flows=[{"platform_code": "MYCF", "direction": "inflow", "amount": "100"}],
        )
        assert len(result["entries"]) == len(result["flows"]) == 1
        assert result["entries"][0].prev_return_reason == "first_record"

    def test_flows_only_existing_valuation_and_entries_only(self, client, admin_headers, test_db, ledger_port):
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-03", "entries": [
                                   {"platform_code": "MYCF", "market_value": "100", "asset_kind": "cash", "note": "现金"}]})
        assert response.status_code == 200
        assert response.json()["flows"] == []
        assert response.json()["entries"][0]["prev_return_reason"] == "not_applicable"
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-03", "flows": [
                                   {"platform_code": "MYCF", "direction": "outflow", "amount": "100", "note": "撤资"},
                                   {"platform_code": "MYCF", "direction": "inflow", "amount": "10"}]})
        assert response.status_code == 200
        assert response.json()["entries"] == []
        assert len(response.json()["flows"]) == 2
        assert response.json()["warnings"]

    def test_empty_rejected(self, client, admin_headers, test_db, ledger_port):
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-05", "entries": [], "flows": []})
        assert response.status_code == 422
        assert response.json()["detail"]["error"] == "INVALID_PARAM"

    @pytest.mark.parametrize("failure", ["entry", "flow", "huge_flow", "negative_huge_flow", "unpaired", "duplicate"])
    def test_late_failure_rolls_back_all_rows_and_audit(
        self, client, admin_headers, test_db, ledger_port, failure
    ):
        create_platform(test_db, code="UPDATE_OTHER")
        # 模拟生产依赖的 request-scoped 会话；关闭失败会话自动回滚，service 不自行 rollback。
        test_db.commit()
        factory = sessionmaker(bind=test_db.get_bind(), join_transaction_mode="create_savepoint")
        original = app.dependency_overrides[get_db]

        def request_db():
            db = factory()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = request_db
        entry = {"platform_code": "MYCF", "market_value": "100"}
        flow = {"platform_code": "MYCF", "direction": "inflow", "amount": "100"}
        body = {"value_date": "2026-01-05", "entries": [entry], "flows": [flow]}
        if failure == "entry":
            body["entries"].append({"platform_code": "UPDATE_OTHER", "market_value": "-1"})
        elif failure == "duplicate":
            body["entries"].append(entry.copy())
        elif failure in ("flow", "huge_flow", "negative_huge_flow"):
            amount = {"flow": "0", "huge_flow": "1e30", "negative_huge_flow": "-1e30"}[failure]
            body["flows"].append({**flow, "amount": amount})
        else:
            body["flows"].append({**flow, "platform_code": "UPDATE_OTHER"})
        try:
            response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers, json=body)
        finally:
            app.dependency_overrides[get_db] = original
        assert response.status_code == (400 if failure == "duplicate" else 422), response.text
        test_db.expire_all()
        assert test_db.query(LedgerEntry).filter_by(portfolio_code="LE_PORT").count() == 0
        assert test_db.query(LedgerFlow).filter_by(portfolio_code="LE_PORT").count() == 0
        assert test_db.query(AuditLog).filter(AuditLog.resource_type.in_(["ledger_entry", "ledger_flow"])).count() == 0

    def test_existing_valuation_not_upserted(self, client, admin_headers, test_db, ledger_port):
        _create_entry(client, admin_headers, mv="100")
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-05", "entries": [
                                   {"platform_code": "MYCF", "market_value": "999"}]})
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "ALREADY_EXISTS"
        assert test_db.query(LedgerEntry).filter_by(portfolio_code="LE_PORT").one().market_value == Decimal("100")

    @pytest.mark.parametrize("status,kind,error", [
        ("draft", "ledger", "PORTFOLIO_NOT_ACTIVE"),
        ("closed", "ledger", "PORTFOLIO_NOT_ACTIVE"),
        ("active", "nav", "PORTFOLIO_KIND_NOT_ALLOWED"),
    ])
    def test_update_guards(self, client, admin_headers, test_db, ledger_port, status, kind, error):
        create_portfolio(test_db, code="UPDATE_GUARD", kind=kind, status=status,
                         owner_investor_code="INV_LE" if kind == "ledger" else None)
        response = client.post("/api/portfolios/UPDATE_GUARD/ledger/updates", headers=admin_headers,
                               json={"value_date": "2026-01-05", "entries": [
                                   {"platform_code": "MYCF", "market_value": "100"}]})
        assert response.status_code == 422
        assert response.json()["detail"]["error"] == error

    def test_admin_required(self, client, viewer_headers, test_db, ledger_port):
        response = client.post("/api/portfolios/LE_PORT/ledger/updates", headers=viewer_headers,
                               json={"value_date": "2026-01-05", "entries": [
                                   {"platform_code": "MYCF", "market_value": "100"}]})
        assert response.status_code == 403


class TestLedgerEntryReturns:
    def test_first_cash_valid_and_put_get_same_source(self, client, admin_headers, test_db, ledger_port):
        first = _create_entry(client, admin_headers, value_date="2026-01-01", mv="1000").json()
        assert first["prev_return"] is None
        assert first["prev_value_date"] is None
        assert first["prev_return_reason"] == "first_record"
        second = _create_entry(client, admin_headers, value_date="2026-01-11", mv="1100").json()
        assert second["prev_return"] == 10.0
        assert second["prev_value_date"] == "2026-01-01"
        assert second["prev_return_reason"] is None
        response = client.put(f"/api/portfolios/LE_PORT/ledger/entries/{second['id']}", headers=admin_headers,
                              json={"market_value": "1200"})
        assert response.json()["prev_return"] == 20.0
        response = client.put(f"/api/portfolios/LE_PORT/ledger/entries/{second['id']}", headers=admin_headers,
                              json={"asset_kind": "cash"})
        assert response.json()["prev_return"] is None
        assert response.json()["prev_return_reason"] == "not_applicable"
        assert response.json()["prev_value_date"] == "2026-01-01"
        rows = client.get("/api/portfolios/LE_PORT/ledger/entries?platform_code=MYCF", headers=admin_headers).json()
        assert rows[-1] == response.json()

    def test_same_day_multiple_flows_and_strict_previous(self, client, admin_headers, test_db, ledger_port):
        _create_entry(client, admin_headers, value_date="2026-01-01", mv="1000")
        _create_entry(client, admin_headers, value_date="2026-01-11", mv="1200")
        for direction, amount in [("inflow", "200"), ("outflow", "100")]:
            response = client.post("/api/portfolios/LE_PORT/ledger/flows", headers=admin_headers,
                                   json={"platform_code": "MYCF", "flow_date": "2026-01-11",
                                         "direction": direction, "amount": amount})
            assert response.status_code == 200
        rows = client.get("/api/portfolios/LE_PORT/ledger/entries", headers=admin_headers).json()
        assert rows[-1]["prev_return"] == 10.0
        assert rows[-1]["prev_value_date"] == "2026-01-01"

    def test_invalid_base(self, client, admin_headers, test_db, ledger_port):
        _create_entry(client, admin_headers, value_date="2026-01-01", mv="0")
        response = _create_entry(client, admin_headers, value_date="2026-01-11", mv="100")
        assert response.json()["prev_return"] is None
        assert response.json()["prev_return_reason"] == "invalid_base"

    def test_memory_returns_do_not_query_per_row(self, test_db, ledger_port):
        for day in range(1, 25):
            test_db.add(LedgerEntry(portfolio_code="LE_PORT", platform_code="MYCF",
                                   value_date=date(2026, 1, day), market_value=Decimal("100"), asset_kind="non_cash"))
        test_db.flush()
        statements = []
        engine = test_db.get_bind()

        def capture(_conn, _cursor, statement, *_args):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            rows = ledger_service.list_entries(test_db, "LE_PORT")
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(rows) == 24
        assert rows[-1].prev_return == 0.0
        assert len(statements) == 3


class TestLedgerPortfolioDelete:
    """带台账行的组合删除被拒（台账是账务事实，不随组合壳删除），三态台账行零删除。

    补强 #905 验收断言面，对齐 #820 计数口径（_count_portfolio_dependents 元数据派生
    含 ledger_entry/ledger_flow）。守门名单见 test_portfolio_delete_dependents.py。
    """

    def _add_ledger_row(self, db, code):
        # 直接造行以测删除判据（draft 态写侧闸门要求 active，此处绕过仅测删除语义）
        db.add(LedgerEntry(portfolio_code=code, platform_code="MYCF",
                           value_date=date(2026, 1, 5), market_value=Decimal("100"),
                           asset_kind="non_cash"))
        db.flush()

    def test_active_with_ledger_rejected(self, client, admin_headers, test_db):
        create_investor(test_db, code="INV_DEL_A")
        create_portfolio(test_db, code="DEL_ACT", kind="ledger",
                         owner_investor_code="INV_DEL_A", status="active")
        self._add_ledger_row(test_db, "DEL_ACT")
        resp = client.delete("/api/portfolios/DEL_ACT", headers=admin_headers)
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "PORTFOLIO_NOT_DELETABLE"
        assert test_db.query(LedgerEntry).filter_by(portfolio_code="DEL_ACT").count() == 1

    def test_draft_with_ledger_rejected(self, client, admin_headers, test_db):
        create_investor(test_db, code="INV_DEL_D")
        create_portfolio(test_db, code="DEL_DRA", kind="ledger",
                         owner_investor_code="INV_DEL_D", status="draft")
        self._add_ledger_row(test_db, "DEL_DRA")
        resp = client.delete("/api/portfolios/DEL_DRA", headers=admin_headers)
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "PORTFOLIO_HAS_DEPENDENT_DATA"
        assert "ledger_entry" in resp.json()["detail"]["details"]["dependencies"]
        assert test_db.query(LedgerEntry).filter_by(portfolio_code="DEL_DRA").count() == 1

    def test_closed_with_ledger_rejected(self, client, admin_headers, test_db):
        create_investor(test_db, code="INV_DEL_C")
        create_portfolio(test_db, code="DEL_CLO", kind="ledger",
                         owner_investor_code="INV_DEL_C", status="closed")
        self._add_ledger_row(test_db, "DEL_CLO")
        resp = client.delete("/api/portfolios/DEL_CLO", headers=admin_headers)
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "PORTFOLIO_HAS_DEPENDENT_DATA"
        assert test_db.query(LedgerEntry).filter_by(portfolio_code="DEL_CLO").count() == 1

    def test_empty_ledger_portfolio_deletable(self, client, admin_headers, test_db):
        create_investor(test_db, code="INV_DEL_E")
        create_portfolio(test_db, code="DEL_EMP", kind="ledger",
                         owner_investor_code="INV_DEL_E", status="draft")
        resp = client.delete("/api/portfolios/DEL_EMP", headers=admin_headers)
        assert resp.status_code == 200  # 无台账行的空壳可删