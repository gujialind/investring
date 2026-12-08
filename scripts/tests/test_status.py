import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "status.py"
SPEC = importlib.util.spec_from_file_location("status", SCRIPT)
status = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(status)

CHECKS = [
    {"__typename": "CheckRun", "name": "Backend Tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
    {"__typename": "CheckRun", "name": "Frontend E2E", "status": "COMPLETED", "conclusion": "FAILURE"},
    {"__typename": "CheckRun", "name": "Image Smoke", "status": "COMPLETED", "conclusion": "SKIPPED"},
    {"__typename": "CheckRun", "name": "CLI Contract Check", "status": "IN_PROGRESS", "conclusion": ""},
    {"__typename": "StatusContext", "context": "legacy/ci", "state": "SUCCESS"},
]


class FakeGh:
    def __init__(self, issue=None, pulls=None, graphql_nodes=None):
        self.issue = issue
        self.pulls = pulls or {}
        self.graphql_nodes = graphql_nodes or []
        self.calls = []

    def __call__(self, args, repo=None):
        self.calls.append(list(args))
        if args[0] == "repo":
            return {"nameWithOwner": "gujialind/investring"}
        if args[0] == "api":
            return {"data": {"repository": {"issue": {"timelineItems": {"nodes": self.graphql_nodes}}}}}
        if args[0] == "issue":
            if self.issue is None:
                raise status.StatusError("gh issue view failed (exit 1): not found")
            return self.issue
        if args[0] == "pr" and args[1] == "view":
            return self.pulls[int(args[2])]
        if args[0] == "pr" and args[1] == "list":
            return list(self.pulls.values())
        raise AssertionError(f"unexpected gh call: {args}")


def _issue(number=1061, comments=None):
    return {
        "number": number,
        "state": "OPEN",
        "closedAt": None,
        "title": "[chore] 文档治理",
        "labels": [{"name": "documentation"}, {"name": "chore"}],
        "url": f"https://github.com/gujialind/investring/issues/{number}",
        "comments": comments or [],
    }


def _pull(number=1062, state="MERGED", checks=None):
    return {
        "number": number,
        "title": f"chore(scripts): status 查询 (#1061)",
        "state": state,
        "mergedAt": "2026-12-09T00:00:00Z" if state == "MERGED" else None,
        "mergeCommit": {"oid": "a" * 40} if state == "MERGED" else None,
        "headRefName": "chore/1061-phase0",
        "statusCheckRollup": checks if checks is not None else CHECKS,
        "url": f"https://github.com/gujialind/investring/pull/{number}",
        "closingIssuesReferences": [],
        "comments": [],
    }


@pytest.mark.parametrize("raw,expected", [
    ("1061", ("auto", 1061, None)),
    ("#985", ("auto", 985, None)),
    ("issue 1061", ("issue", 1061, None)),
    ("PR 1062", ("pr", 1062, None)),
    ("https://github.com/gujialind/investring/issues/1061", ("issue", 1061, "gujialind/investring")),
    ("https://github.com/gujialind/investring/pull/1062", ("pr", 1062, "gujialind/investring")),
])
def test_parse_target_accepts_supported_forms(raw, expected):
    assert status.parse_target(raw) == expected


def test_parse_target_rejects_garbage():
    with pytest.raises(status.StatusError):
        status.parse_target("not-a-target")


def test_rollup_buckets_and_names_failures():
    summary = status.rollup(CHECKS)
    assert summary["total"] == 5
    assert summary["passed"] == 2
    assert summary["failed"] == 1
    assert summary["skipped"] == 1
    assert summary["pending"] == 1
    assert summary["failedNames"] == ["Frontend E2E"]


def test_rollup_returns_none_without_checks():
    assert status.rollup(None) is None


def test_last_comment_reports_preview_and_length():
    comment = status.last_comment([
        {"author": {"login": "a"}, "createdAt": "t1", "url": "u1", "body": "x" * 500},
        {"author": {"login": "gujialind"}, "createdAt": "t2", "url": "u2", "body": "y" * 500},
    ])
    assert comment["author"] == "gujialind"
    assert comment["bodyLength"] == 500
    assert len(comment["bodyPreview"]) == status.COMMENT_PREVIEW


def test_last_comment_is_none_when_empty():
    assert status.last_comment([]) is None


def test_build_issue_report_merges_timeline_and_title_search(monkeypatch):
    pull = _pull()
    fake = FakeGh(issue=_issue(), pulls={1062: pull}, graphql_nodes=[
        {"__typename": "CrossReferencedEvent", "source": {"number": 1062}},
    ])
    monkeypatch.setattr(status, "load_gh", fake)
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["kind"] == "issue"
    assert [entry["number"] for entry in report["linkedPullRequests"]] == [1062]
    assert report["mergeCommit"] == "a" * 40
    assert report["checks"]["failed"] == 1
    assert report["labels"] == ["documentation", "chore"]


def test_build_report_auto_falls_back_to_pull_request(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=None, pulls={1062: _pull()}))
    report = status.build_report("auto", 1062, "gujialind/investring")
    assert report["kind"] == "pr"
    assert report["mergedAt"] == "2026-12-09T00:00:00Z"
    assert report["mergeCommit"] == "a" * 40


def test_build_issue_report_without_linked_pull_requests(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue()))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["linkedPullRequests"] == []
    assert report["mergeCommit"] is None
    assert report["checks"] is None
    assert report["lastComment"] is None


def test_render_contains_required_fields(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(comments=[
        {"author": {"login": "gujialind"}, "createdAt": "t", "url": "u", "body": "最后一条评论"},
    ]), pulls={1062: _pull()}, graphql_nodes=[
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
    ]))
    text = status.render(status.build_report("issue", 1061, "gujialind/investring"))
    for expected in ("issue #1061", "linked PRs: 1", "mergeCommit: " + "a" * 40,
                     "checks: 2 passed, 1 failed", "last comment:", "最后一条评论"):
        assert expected in text


def test_main_json_output_is_machine_readable(monkeypatch, capsys):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue()))
    assert status.main(["1061", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["number"] == 1061
    assert payload["linkedPullRequests"] == []


def test_main_returns_error_code_when_gh_fails(monkeypatch, capsys):
    def boom(args, repo=None):
        raise status.StatusError("gh CLI not found in PATH")

    monkeypatch.setattr(status, "load_gh", boom)
    assert status.main(["1061"]) == status.EXIT_ERROR
    assert "status query failed" in capsys.readouterr().err


def test_main_rejects_unparsable_target(capsys):
    assert status.main(["nonsense"]) == status.EXIT_ERROR
    assert "cannot parse target" in capsys.readouterr().err
