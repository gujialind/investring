"""#1166：申赎 / 份额事件更新端点的 MySQL 1213 有界重试接线。

test_db_retry.py 钉死 helper 本身，test_snapshots_deadlock_retry.py 钉住 generate
端点，test_dedupe_key_lifecycle.py 钉住 #997 三个 create 端点的重放。本文件钉
#1166 新接的两个 PUT 端点（`PUT /api/subscriptions/{id}`、
`PUT /api/share-change-events/{id}`），两种资源共用一组对称断言：

  1. flush 阶段被 1305 掩蔽的 1213 → 重放后 200，请求终值落库
  2. commit 阶段才抛 1213 → 同样被吸收（commit 必须在重试范围内）
  3. 取锁读与 commit 都在重试工作单元内：每轮重读行（不拿旧 ORM），
     首轮内存脏改不进入落库终值；每次尝试拿到新重建的 updates（service 会就地改它）
  4. 预算耗尽 → main 兜底 500（与接线前同一契约），尝试次数有界，
     耗尽后原样冒泡注入的原始异常（接线语义，不证明会话复位）
  5. 1205 与非 dedupe 的 IntegrityError 不重试、不转换、不吞
  6. 404 与成功路径零额外开销

SQLite 造不出 1213，这里用真实 errno 形状的异常驱动端点；被测对象是重试接线，
与方言无关（同 test_snapshots_deadlock_retry.py）。异常均在 service 调用边界注入
（进入真实现之前抛出），不覆盖失败 savepoint 后的会话复位；该证据归 #1166
断言 1/3 的隔离 MySQL 演练。
"""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pymysql.err
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import ShareChangeEvent, Subscription
from app.request_context import REQUEST_ID_HEADER
from app.routers import share_change_events as events_router
from app.routers import subscriptions as subscriptions_router
from app.utils.db_retry import DEFAULT_MAX_ATTEMPTS
from tests.conftest import log_lines
from tests.factories import (
    create_investor,
    create_platform,
    create_portfolio,
    create_product,
    ensure_trading_day,
)

DEADLOCK_MSG = "Deadlock found when trying to get lock; try restarting transaction"
LOCK_TIMEOUT_MSG = "Lock wait timeout exceeded; try restarting transaction"
SAVEPOINT_MISSING_MSG = "SAVEPOINT sa_savepoint_1 does not exist"
DEADLOCK_STMT = "UPDATE subscription SET amount = %s WHERE id = %s"
SUB_URL = "/api/subscriptions"
EVENT_URL = "/api/share-change-events"
LOGGER_NAME = "app.utils.db_retry"


def _db_error(errno: int, message: str) -> OperationalError:
    """SQLAlchemy 的现场包装形状：OperationalError.orig -> pymysql.err.OperationalError"""
    return OperationalError(
        DEADLOCK_STMT, {}, pymysql.err.OperationalError(errno, message)
    )


def _masked_deadlock() -> OperationalError:
    """复刻 #1166 现场异常链：最外层只露 1305，1213 挂在 __context__ 链上。

    真实形态：dedupe_write_scope 的 savepoint 回滚时 InnoDB 已把整个事务回滚并报
    1213，随后对已消失的 savepoint 再发 ROLLBACK 撞 1305，SQLAlchemy 再把 1305
    包成 OperationalError。只看最外层 errno 会漏判，is_retryable_deadlock 必须沿
    链找到 1213。
    """
    try:
        try:
            raise _db_error(1213, DEADLOCK_MSG)
        except OperationalError:
            raise pymysql.err.OperationalError(1305, SAVEPOINT_MISSING_MSG)
    except pymysql.err.OperationalError as masked:
        return OperationalError("ROLLBACK TO SAVEPOINT sa_savepoint_1", {}, masked)


def _warning_lines(json_log_capture) -> list[dict]:
    return [
        line for line in log_lines(json_log_capture)
        if line.get("logger") == LOGGER_NAME and line.get("level") == "WARNING"
    ]


def _setup_subscription_case(client, admin_headers, test_db) -> dict:
    code = "UR1166_SUB"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="MYCF")
    create_investor(test_db, code="UR1166_INV", name="update retry test")
    ensure_trading_day(test_db, date(2025, 6, 9), is_open=True)
    created = client.post(
        SUB_URL,
        json={
            "portfolio_code": code,
            "investor_code": "UR1166_INV",
            "platform_code": "MYCF",
            "sub_type": "subscribe",
            "apply_date": "2025-06-09",
            "amount": 1000,
        },
        headers=admin_headers,
    )
    assert created.status_code == 200, created.text
    entity_id = created.json()["id"]
    return {
        "base_url": SUB_URL,
        "url": f"{SUB_URL}/{entity_id}",
        "entity_id": entity_id,
        "body": {"amount": 2000},
        "model": Subscription,
        "field": "amount",
        "initial": Decimal("1000"),
        "expected": Decimal("2000"),
        "dirty": Decimal("9999"),
        "router": subscriptions_router,
        "service_attr": "update_subscription_service",
        "operation": "update_subscription",
    }


def _setup_share_event_case(client, admin_headers, test_db) -> dict:
    code = "UR1166_EVT"
    create_portfolio(test_db, code=code, status="active")
    create_platform(test_db, code="UR1166_PLAT")
    create_product(
        test_db, code="UR1166_FUND", market="CN_OTC",
        product_type="OEF", asset_class_code="ASSET_STOCK",
    )
    ensure_trading_day(test_db, date(2025, 11, 12), is_open=True)
    created = client.post(
        EVENT_URL,
        json={
            "portfolio_code": code,
            "product_code": "UR1166_FUND",
            "market": "CN_OTC",
            "event_type": "cash_dividend",
            "ex_date": "2025-11-12",
            "entitlement_date": "2025-11-10",
            "platform_code": "UR1166_PLAT",
            "div_cash": 0.1,
        },
        headers=admin_headers,
    )
    assert created.status_code == 200, created.text
    entity_id = created.json()["id"]
    return {
        "base_url": EVENT_URL,
        "url": f"{EVENT_URL}/{entity_id}",
        "entity_id": entity_id,
        "body": {"div_cash": 0.2},
        "model": ShareChangeEvent,
        "field": "div_cash",
        "initial": Decimal("0.1"),
        "expected": Decimal("0.2"),
        "dirty": Decimal("9999"),
        "router": events_router,
        "service_attr": "update_event_service",
        "operation": "update_share_change_event",
    }


def _setup_case(kind: str, client, admin_headers, test_db) -> dict:
    if kind == "subscription":
        return _setup_subscription_case(client, admin_headers, test_db)
    return _setup_share_event_case(client, admin_headers, test_db)


def _patch_update_service(monkeypatch, case: dict, behavior):
    """把 router 引用的 update service 换成按 behavior(n, obj) 抛错/放行的桩。

    behavior 返回 None → 走真实现；返回异常 → raise 它。桩签名与 service 一致，
    记录每次尝试收到的 obj 与 updates 引用，便于断言「每轮重读 + 重建 updates」。
    """
    real = getattr(case["router"], case["service_attr"])
    calls: list[dict] = []

    def flaky(db, obj, updates):
        calls.append({"obj": obj, "updates": updates})
        exc = behavior(len(calls), obj)
        if exc is not None:
            raise exc
        return real(db, obj, updates)

    monkeypatch.setattr(case["router"], case["service_attr"], flaky)
    return calls


def _deadlock_behavior(fail_times: int):
    def behavior(n, _obj):
        if n <= fail_times:
            return _masked_deadlock()
        return None

    return behavior


def _stored_field(test_db, case: dict):
    test_db.expire_all()
    return getattr(test_db.get(case["model"], case["entity_id"]), case["field"])


class TestUpdateEndpointsAbsorbDeadlock:
    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_masked_flush_deadlock_is_absorbed(
        self, kind, client, admin_headers, test_db, monkeypatch, json_log_capture
    ):
        """接线级：在 service 边界注入 1305 掩蔽的 1213（未进入真实现 flush）。

        验证重放后 200 且终值落库，不证明失败 savepoint 后的会话复位。
        """
        case = _setup_case(kind, client, admin_headers, test_db)
        calls = _patch_update_service(monkeypatch, case, _deadlock_behavior(1))

        resp = client.put(case["url"], json=case["body"], headers=admin_headers)

        assert resp.status_code == 200, resp.text
        assert Decimal(str(resp.json()[case["field"]])) == case["expected"]
        assert len(calls) == 2, "首次被掩蔽的 1213 后应重放一次"
        assert calls[0]["updates"] is not calls[1]["updates"], (
            "updates 必须每轮从请求体重建：service 会就地量化金额/份额并补 confirm_date"
        )
        assert _stored_field(test_db, case) == case["expected"]

        warnings = _warning_lines(json_log_capture)
        assert len(warnings) == 1
        assert warnings[0]["operation"] == case["operation"]
        assert warnings[0]["attempt"] == 1
        assert warnings[0]["max_attempts"] == DEFAULT_MAX_ATTEMPTS
        assert warnings[0]["request_id"] == resp.headers[REQUEST_ID_HEADER]

    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_commit_stage_deadlock_is_also_absorbed(
        self, kind, client, admin_headers, test_db, monkeypatch, json_log_capture
    ):
        """死锁也可能在 commit 处才暴露，故 commit 必须落在重试范围内"""
        case = _setup_case(kind, client, admin_headers, test_db)
        real_commit = test_db.commit
        commits = {"n": 0}

        def flaky_commit():
            commits["n"] += 1
            if commits["n"] == 1:
                raise _db_error(1213, DEADLOCK_MSG)
            return real_commit()

        monkeypatch.setattr(test_db, "commit", flaky_commit)

        resp = client.put(case["url"], json=case["body"], headers=admin_headers)

        assert resp.status_code == 200, resp.text
        assert commits["n"] == 2
        assert _stored_field(test_db, case) == case["expected"]
        warnings = _warning_lines(json_log_capture)
        assert len(warnings) == 1
        assert warnings[0]["operation"] == case["operation"]

    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_lock_read_is_inside_retry_and_stale_dirty_state_is_discarded(
        self, kind, client, admin_headers, test_db, monkeypatch
    ):
        """取锁读在重试工作单元内且每轮重读：首轮内存脏改不进落库终值"""
        case = _setup_case(kind, client, admin_headers, test_db)
        statements = []

        def record(state):
            if not state.is_select:
                return
            if any(
                desc.get("entity") is case["model"]
                for desc in state.statement.column_descriptions
            ):
                statements.append(state.statement)

        seen: list[tuple[int, Decimal]] = []

        def behavior(n, obj):
            seen.append((len(statements), Decimal(str(getattr(obj, case["field"])))))
            if n == 1:
                # 模拟首轮在内存里已改过对象后撞死锁：回滚后这份脏状态不能被复用
                setattr(obj, case["field"], case["dirty"])
                return _masked_deadlock()
            return None

        event.listen(test_db, "do_orm_execute", record)
        try:
            _patch_update_service(monkeypatch, case, behavior)
            resp = client.put(case["url"], json=case["body"], headers=admin_headers)
        finally:
            event.remove(test_db, "do_orm_execute", record)

        assert resp.status_code == 200, resp.text
        assert [count for count, _ in seen] == [1, 2], (
            "每次尝试各做一次锁读，且第二次读发生在重放里"
        )
        assert [value for _, value in seen] == [case["initial"], case["initial"]], (
            "重放读到的必须是库内原值，而不是首轮的内存脏改"
        )
        assert _stored_field(test_db, case) == case["expected"]


class TestUpdateEndpointsFailureContract:
    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_budget_exhausted_returns_500_with_original_cause(
        self, kind, client, admin_headers, test_db, monkeypatch, json_log_capture
    ):
        """接线级：异常在 service 边界注入（未进入真实现）。

        验证预算耗尽后原样冒泡注入异常并走 main 兜底 500，不证明会话复位。
        """
        case = _setup_case(kind, client, admin_headers, test_db)
        calls = _patch_update_service(monkeypatch, case, _deadlock_behavior(99))
        spy = MagicMock()
        monkeypatch.setattr("app.main.record_system_error", spy)

        with TestClient(client.app, raise_server_exceptions=False) as raw_client:
            resp = raw_client.put(
                case["url"], json=case["body"], headers=admin_headers
            )

        assert resp.status_code == 500, resp.text
        assert resp.json() == {"detail": "服务器内部错误，请稍后重试"}
        assert len(calls) == DEFAULT_MAX_ATTEMPTS, "尝试次数必须有界"

        spy.assert_called_once()
        kwargs = spy.call_args.kwargs
        assert kwargs["error_type"] == "OperationalError"
        assert SAVEPOINT_MISSING_MSG in kwargs["error_message"]
        # 接线语义：耗尽后原样冒泡注入异常；不证明失败 savepoint 后的会话复位
        assert "PendingRollbackError" not in kwargs["error_type"]
        assert kwargs["request_path"] == case["url"]
        assert kwargs["request_method"] == "PUT"

        warnings = _warning_lines(json_log_capture)
        assert [w["attempt"] for w in warnings] == [1, 2]
        assert _stored_field(test_db, case) == case["initial"], "耗尽后不得留下写坏的数据"

    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_lock_wait_timeout_is_not_retried(
        self, kind, client, admin_headers, test_db, monkeypatch, json_log_capture
    ):
        """1205 的消息同样写着 try restarting transaction，但只认 errno 1213"""
        case = _setup_case(kind, client, admin_headers, test_db)
        calls = _patch_update_service(
            monkeypatch, case,
            lambda n, obj: _db_error(1205, LOCK_TIMEOUT_MSG),
        )
        spy = MagicMock()
        monkeypatch.setattr("app.main.record_system_error", spy)

        with TestClient(client.app, raise_server_exceptions=False) as raw_client:
            resp = raw_client.put(
                case["url"], json=case["body"], headers=admin_headers
            )

        assert resp.status_code == 500, resp.text
        assert len(calls) == 1, "1205 不该重试"
        assert _warning_lines(json_log_capture) == []
        assert spy.call_args.kwargs["error_type"] == "OperationalError"
        assert LOCK_TIMEOUT_MSG in spy.call_args.kwargs["error_message"]

    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_non_dedupe_integrity_error_is_not_converted_or_swallowed(
        self, kind, client, admin_headers, test_db, monkeypatch, json_log_capture
    ):
        """非 dedupe 的 IntegrityError 原样冒到 main 兜底 500，不重试不转换"""
        case = _setup_case(kind, client, admin_headers, test_db)
        calls = _patch_update_service(
            monkeypatch, case,
            lambda n, obj: IntegrityError(
                "UPDATE stock_record SET x = %s",
                {},
                pymysql.err.IntegrityError(
                    1452,
                    "Cannot add or update a child row: a foreign key constraint fails",
                ),
            ),
        )
        spy = MagicMock()
        monkeypatch.setattr("app.main.record_system_error", spy)

        with TestClient(client.app, raise_server_exceptions=False) as raw_client:
            resp = raw_client.put(
                case["url"], json=case["body"], headers=admin_headers
            )

        assert resp.status_code == 500, resp.text
        assert resp.json() == {"detail": "服务器内部错误，请稍后重试"}
        assert len(calls) == 1
        assert _warning_lines(json_log_capture) == []
        assert spy.call_args.kwargs["error_type"] == "IntegrityError"

    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_missing_row_is_404_and_not_retried(
        self, kind, client, admin_headers, test_db, json_log_capture
    ):
        case = _setup_case(kind, client, admin_headers, test_db)

        resp = client.put(
            f"{case['base_url']}/999999", json=case["body"], headers=admin_headers
        )

        assert resp.status_code == 404, resp.text
        assert resp.json()["detail"] == (
            "申赎记录不存在" if kind == "subscription" else "份额变动事件不存在"
        )
        assert _warning_lines(json_log_capture) == []

    @pytest.mark.parametrize("kind", ["subscription", "share_event"])
    def test_happy_path_has_no_retry_overhead(
        self, kind, client, admin_headers, test_db, monkeypatch, json_log_capture
    ):
        case = _setup_case(kind, client, admin_headers, test_db)
        calls = _patch_update_service(monkeypatch, case, _deadlock_behavior(0))

        resp = client.put(case["url"], json=case["body"], headers=admin_headers)

        assert resp.status_code == 200, resp.text
        assert len(calls) == 1, "成功路径不得重放"
        assert _warning_lines(json_log_capture) == []
        assert _stored_field(test_db, case) == case["expected"]
