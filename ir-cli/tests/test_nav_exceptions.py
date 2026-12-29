"""#1198 CLI nav-exception 命令组：list 过滤与摘要投影、create/confirm 请求体、reject/revoke 路径。"""
import json

import httpx
import pytest
import typer

from ir_cli.client import APIClient
from ir_cli.main import app


@pytest.fixture()
def cli():
    return typer.main.get_command(app)


def _patch(monkeypatch, handler):
    client = APIClient("http://test")
    client._client = httpx.Client(
        base_url="http://test", transport=httpx.MockTransport(handler), trust_env=False,
    )
    monkeypatch.setattr(
        APIClient, "from_config", classmethod(lambda cls, require_auth=True: client)
    )


def _invoke(cli, args):
    with pytest.raises(SystemExit) as ei:
        cli.main(args, standalone_mode=False)
    return ei.value.code


ROW = {
    "id": 7, "product_code": "007204.OF", "market": "CN_OTC",
    "price_date": "2026-12-25", "treatment": "carry_forward", "status": "confirmed",
    "source": "manual", "reason": "基金合同非披露日", "source_ref": None,
    "evidence": None, "created_by": "ADMIN", "confirmed_by": "ADMIN",
    "confirmed_at": "2026-12-30T00:00:00", "created_at": "2026-12-30T00:00:00",
    "updated_at": "2026-12-30T00:00:00",
}


class TestList:
    def test_filters_and_summary_projection(self, monkeypatch, cli, capsys):
        seen = {}

        def handler(request):
            seen["params"] = dict(request.url.params)
            return httpx.Response(
                200, json={"items": [ROW], "total": 1, "page": 1, "page_size": 20},
            )

        _patch(monkeypatch, handler)
        code = _invoke(cli, [
            "nav-exception", "list", "--status", "confirmed",
            "--product-code", "007204.OF", "--market", "CN_OTC",
        ])

        assert code == 0
        assert seen["params"]["status"] == "confirmed"
        assert seen["params"]["product_code"] == "007204.OF"
        assert seen["params"]["market"] == "CN_OTC"
        out = json.loads(capsys.readouterr().out)
        item = out["data"][0]
        assert set(item) == {
            "id", "product_code", "market", "price_date", "treatment", "status",
            "source", "reason",
        }


class TestCreate:
    def test_posts_body(self, monkeypatch, cli, capsys):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"data": ROW})

        _patch(monkeypatch, handler)
        code = _invoke(cli, [
            "nav-exception", "create",
            "--product-code", "007204.OF", "--market", "CN_OTC",
            "--price-date", "2026-12-25", "--reason", "基金合同非披露日",
            "--source-ref", "https://example.com/notice",
        ])

        assert code == 0
        assert seen["path"] == "/api/nav-exceptions"
        assert seen["body"] == {
            "product_code": "007204.OF",
            "market": "CN_OTC",
            "price_date": "2026-12-25",
            "reason": "基金合同非披露日",
            "source_ref": "https://example.com/notice",
        }

    def test_missing_required_rejected_locally(self, monkeypatch, cli, capsys):
        called = []

        def handler(request):
            called.append(request.url.path)
            return httpx.Response(200, json={"data": ROW})

        _patch(monkeypatch, handler)
        code = _invoke(cli, [
            "nav-exception", "create", "--product-code", "007204.OF",
        ])

        assert code == 1
        assert called == []
        out = json.loads(capsys.readouterr().out)
        assert out["error"]["code"] == "VALIDATION_ERROR"

    def test_bad_date_rejected_locally(self, monkeypatch, cli, capsys):
        _patch(monkeypatch, lambda request: httpx.Response(200, json={"data": ROW}))
        code = _invoke(cli, [
            "nav-exception", "create", "--product-code", "007204.OF",
            "--market", "CN_OTC", "--price-date", "20261225", "--reason", "依据",
        ])

        assert code == 1
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "VALIDATION_ERROR"


class TestTransitions:
    def test_confirm_omits_absent_source_ref(self, monkeypatch, cli, capsys):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"data": ROW})

        _patch(monkeypatch, handler)
        code = _invoke(cli, ["nav-exception", "confirm", "7", "--reason", "依据"])

        assert code == 0
        assert seen["path"] == "/api/nav-exceptions/7/confirm"
        assert seen["body"] == {"reason": "依据"}

    @pytest.mark.parametrize("action", ["reject", "revoke"])
    def test_action_paths(self, monkeypatch, cli, capsys, action):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["body"] = request.content
            return httpx.Response(200, json={"data": ROW})

        _patch(monkeypatch, handler)
        code = _invoke(cli, ["nav-exception", action, "7"])

        assert code == 0
        assert seen["path"] == f"/api/nav-exceptions/7/{action}"
        assert seen["body"] in (b"", b"null")
