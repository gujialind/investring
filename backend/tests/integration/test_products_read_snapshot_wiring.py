from contextlib import asynccontextmanager, contextmanager
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.main import app
from app.models import Investor, PriceRecord, Product
from app.models.base import Base
from app.services.auth_service import create_session
from tests.seed_base import seed_base_data


def _request(method="GET", path="/api/products", sort="return_desc", route_path=None):
    route = SimpleNamespace(path=route_path if route_path is not None else path)
    return SimpleNamespace(
        method=method,
        scope={"route": route},
        url=SimpleNamespace(path=path),
        query_params={"sort": sort} if sort is not None else {},
    )


def test_is_income_sorted_products_request_matrix():
    assert database._is_income_sorted_products_request(_request()) is True
    assert database._is_income_sorted_products_request(_request(sort="return_asc")) is True
    assert database._is_income_sorted_products_request(_request(sort="created")) is False
    assert database._is_income_sorted_products_request(_request(sort=None)) is False
    assert database._is_income_sorted_products_request(_request(method="POST")) is False
    assert database._is_income_sorted_products_request(_request(path="/api/other")) is False
    assert database._is_income_sorted_products_request(
        _request(route_path="/api/products/")
    ) is True
    assert database._is_income_sorted_products_request(
        SimpleNamespace(
            method="GET",
            scope={},
            url=SimpleNamespace(path="/api/products"),
            query_params={"sort": "return_desc"},
        )
    ) is True
    assert database._is_income_sorted_products_request(
        _request(route_path="", path="/api/products")
    ) is True


def test_is_holdings_by_product_request_matrix():
    template = "/api/positions/portfolio/{portfolio_code}/holdings/by-product"
    real = "/api/positions/portfolio/PORT005/holdings/by-product"
    assert database._is_holdings_by_product_request(_request(path=template)) is True
    assert database._is_holdings_by_product_request(
        _request(path=template, route_path=template + "/")
    ) is True
    assert database._is_holdings_by_product_request(
        _request(method="POST", path=template)
    ) is False
    assert database._is_holdings_by_product_request(
        _request(path="/api/positions/portfolio/{portfolio_code}/holdings/by-platform")
    ) is False
    assert database._is_holdings_by_product_request(_request(path="/api/products")) is False
    # 无 route 时按实际 URL 形态兜底；多段路径/其他端点不得误命中
    assert database._is_holdings_by_product_request(
        SimpleNamespace(method="GET", scope={}, url=SimpleNamespace(path=real), query_params={})
    ) is True
    assert database._is_holdings_by_product_request(
        SimpleNamespace(method="GET", scope={}, url=SimpleNamespace(path=real + "/"), query_params={})
    ) is True
    assert database._is_holdings_by_product_request(
        SimpleNamespace(method="GET", scope={}, url=SimpleNamespace(path=real + "/extra"), query_params={})
    ) is False
    assert database._is_holdings_by_product_request(
        _request(route_path="", path=real)
    ) is True


def test_get_db_holdings_branch_uses_consistent_read_session(monkeypatch):
    events = []
    fake_session = SimpleNamespace(close=lambda: events.append("close"), info={})

    @contextmanager
    def fake_consistent(bind_engine=None):
        events.append("consistent")
        try:
            yield fake_session
        finally:
            fake_session.close()

    def fake_plain():
        events.append("plain")
        return fake_session

    monkeypatch.setattr(database, "_consistent_read_session", fake_consistent)
    monkeypatch.setattr(database, "SessionLocal", fake_plain)

    template = "/api/positions/portfolio/{portfolio_code}/holdings/by-product"
    generator = database.get_db(_request(path=template))
    assert next(generator) is fake_session
    generator.close()
    assert events == ["consistent", "close"]

    events.clear()
    generator = database.get_db(
        _request(path="/api/positions/portfolio/{portfolio_code}/holdings/by-platform")
    )
    assert next(generator) is fake_session
    generator.close()
    assert events == ["plain", "close"]


def test_consistent_read_session_sqlite_uses_session_factory_and_closes(monkeypatch):
    events = []
    sessions = []
    fake_engine = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    fake_session = SimpleNamespace(close=lambda: events.append("session_close"))

    def session_factory(*args, **kwargs):
        events.append(("session_factory", kwargs.get("bind")))
        sessions.append(fake_session)
        return fake_session

    monkeypatch.setattr(database, "SessionLocal", session_factory)
    monkeypatch.setattr(database, "engine", fake_engine)
    with database._consistent_read_session(fake_engine) as session:
        assert session is fake_session
        assert events[-1] == ("session_factory", fake_engine)
    assert events[-1] == "session_close"

    events.clear()
    with database._consistent_read_session() as session:
        assert session is fake_session
        assert events[-1] == ("session_factory", None)
    assert events[-1] == "session_close"

    events.clear()
    with pytest.raises(RuntimeError, match="body failed"):
        with database._consistent_read_session(fake_engine):
            raise RuntimeError("body failed")
    assert events[-1] == "session_close"


@pytest.mark.parametrize("raise_in_body", [False, True])
def test_consistent_read_session_mysql_sets_isolation_and_closes(
    monkeypatch, raise_in_body
):
    events = []
    connection = Mock()
    connection.execution_options.side_effect = (
        lambda **kwargs: events.append(("execution_options", kwargs))
    )
    connection.close.side_effect = lambda: events.append("connection_close")
    fake_engine = SimpleNamespace(
        dialect=SimpleNamespace(name="mysql"),
        connect=lambda: (events.append("connect"), connection)[1],
    )
    fake_session = SimpleNamespace(info={}, close=lambda: events.append("session_close"))

    def session_factory(*args, **kwargs):
        events.append(("session_factory", kwargs.get("bind")))
        return fake_session

    monkeypatch.setattr(database, "SessionLocal", session_factory)
    if raise_in_body:
        with pytest.raises(RuntimeError, match="body failed"):
            with database._consistent_read_session(fake_engine) as session:
                assert session is fake_session
                assert session.info[database._CONSISTENT_READ_FLAG] is True
                raise RuntimeError("body failed")
        assert events.index("session_close") < events.index("connection_close")
    else:
        with database._consistent_read_session(fake_engine) as session:
            assert session is fake_session
            assert session.info[database._CONSISTENT_READ_FLAG] is True
    assert events[0] == "connect"
    assert events[1] == (
        "execution_options", {"isolation_level": "REPEATABLE READ"}
    )
    assert ("session_factory", connection) in events
    assert events[-1] == "connection_close"
    connection.execution_options.assert_called_once_with(
        isolation_level="REPEATABLE READ"
    )
    connection.close.assert_called_once_with()
    assert "session_close" in events


def test_begin_consistent_read_snapshot_behavior_and_failures():
    sql_calls = []

    class FakeConnection:
        def exec_driver_sql(self, statement):
            sql_calls.append(statement)

    class FakeSession:
        def __init__(self, flagged):
            self.info = {database._CONSISTENT_READ_FLAG: True} if flagged else {}
            self.calls = []
            self.connection_obj = FakeConnection()

        def commit(self):
            self.calls.append("commit")

        def connection(self):
            self.calls.append("connection")
            return self.connection_obj

    no_flag = FakeSession(False)
    database.begin_consistent_read_snapshot(no_flag)
    assert no_flag.calls == []
    assert sql_calls == []

    flagged = FakeSession(True)
    database.begin_consistent_read_snapshot(flagged)
    assert flagged.calls == ["commit", "connection"]
    assert sql_calls == ["SET TRANSACTION READ ONLY"]

    sql_calls.clear()
    failing_commit = FakeSession(True)
    failing_commit.commit = Mock(side_effect=RuntimeError("commit failed"))
    with pytest.raises(RuntimeError, match="commit failed"):
        database.begin_consistent_read_snapshot(failing_commit)
    assert sql_calls == []

    failing_exec = FakeSession(True)
    failing_exec.connection_obj = Mock()
    failing_exec.connection_obj.exec_driver_sql.side_effect = RuntimeError(
        "set read only failed"
    )
    with pytest.raises(RuntimeError, match="set read only failed"):
        database.begin_consistent_read_snapshot(failing_exec)


def test_get_db_default_branch_yields_and_closes(monkeypatch):
    events = []
    fake_session = SimpleNamespace(
        close=lambda: events.append("close"),
        info={},
    )
    monkeypatch.setattr(database, "SessionLocal", lambda: fake_session)

    generator = database.get_db(_request(sort="created"))
    assert next(generator) is fake_session
    generator.close()
    assert events == ["close"]

    events.clear()
    generator = database.get_db(_request(sort=None))
    assert next(generator) is fake_session
    with pytest.raises(RuntimeError, match="dependency failed"):
        generator.throw(RuntimeError("dependency failed"))
    assert events == ["close"]


@pytest.fixture
def wired_app(tmp_path, monkeypatch):
    db_path = tmp_path / "wiring.sqlite"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    seed_db = SessionFactory()
    try:
        seed_base_data(seed_db)
        seed_db.commit()
        token = create_session(seed_db, seed_db.get(Investor, "ADMIN"))["token"]
        seed_db.add(Product(
            code="WIRE1077",
            market="CN_OTC",
            name="Wire 1077",
            product_type="OEF",
            confirm_days=1,
            nav_lag_days=0,
            is_qdii=False,
            is_active=True,
        ))
        seed_db.flush()
        for day, unit, acc in [
            (date(2020, 1, 1), "1", "2"),
            (date(2024, 12, 1), "2", "4"),
            (date(2025, 9, 2), "3", "6"),
            (date(2025, 12, 1), "4", "8"),
        ]:
            seed_db.add(PriceRecord(
                product_code="WIRE1077",
                market="CN_OTC",
                price_date=day,
                unit_price=Decimal(unit),
                accumulated_nav=Decimal(acc),
                source="test",
            ))
        seed_db.commit()
    finally:
        seed_db.close()
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", SessionFactory)
    try:
        yield SessionFactory, {"Authorization": f"Bearer {token}"}
    finally:
        engine.dispose()


@contextmanager
def _wired_client():
    original_lifespan = app.router.lifespan_context
    saved_overrides = dict(app.dependency_overrides)

    @asynccontextmanager
    async def _noop_lifespan(app_instance):
        yield

    app.router.lifespan_context = _noop_lifespan
    app.dependency_overrides.clear()
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client
    finally:
        app.router.lifespan_context = original_lifespan
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved_overrides)


def test_real_get_db_wiring_income_sort_snapshot_and_default_path(
    wired_app, monkeypatch
):
    _, headers = wired_app
    calls = []
    original = database._consistent_read_session

    @contextmanager
    def spy(bind_engine=None):
        calls.append("enter")
        with original(bind_engine) as session:
            yield session
        calls.append("exit")

    monkeypatch.setattr(database, "_consistent_read_session", spy)
    with _wired_client() as client:
        response = client.get(
            "/api/products",
            headers=headers,
            params={
                "sort": "return_desc",
                "return_period": "y1",
                "include_metrics": "true",
                "keyword": "WIRE1077",
            },
        )
        assert response.status_code == 200, response.text
        assert calls == ["enter", "exit"]
        items = response.json()["items"]
        assert len(items) == 1
        assert items[0]["market_summary"]["return_basis"] == "accumulated"

        calls.clear()
        response = client.get(
            "/api/products",
            headers=headers,
            params={"keyword": "WIRE1077"},
        )
        assert response.status_code == 200, response.text
        assert calls == []


def test_real_get_db_wiring_snapshot_failure_surfaces_500(
    wired_app, monkeypatch
):
    _, headers = wired_app

    @contextmanager
    def failing(bind_engine=None):
        raise RuntimeError("snapshot failed")
        yield

    monkeypatch.setattr(database, "_consistent_read_session", failing)
    with patch("app.main.record_system_error"):
        with _wired_client() as client:
            response = client.get(
                "/api/products",
                headers=headers,
                params={"sort": "return_desc", "keyword": "WIRE1077"},
            )
            assert response.status_code == 500
            assert response.json() == {"detail": "服务器内部错误，请稍后重试"}

            response = client.get(
                "/api/products",
                headers=headers,
                params={"keyword": "WIRE1077"},
            )
            assert response.status_code == 200, response.text
