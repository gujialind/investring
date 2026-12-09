import importlib.util
import json
import subprocess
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
    def __init__(self, issue=None, pulls=None, graphql_nodes=None, graphql_error=None, closing_nodes=None,
                 closing_error=None, probe_payload=None):
        self.issue = issue
        self.pulls = pulls or {}
        self.graphql_nodes = graphql_nodes or []
        self.graphql_error = graphql_error
        self.closing_error = closing_error
        self.closing_nodes = closing_nodes if closing_nodes is not None else [
            {"number": 1061, "repository": {"nameWithOwner": "gujialind/investring"}},
        ]
        # REST 探针（区分 issue / PR）默认与 issue view 的结果一致：issue 不存在即视为 PR。
        self.probe_payload = probe_payload if probe_payload is not None else (
            {"number": 1, "pull_request": {}} if issue is None else {"number": 1})
        self.calls = []
        self.repos = []

    def __call__(self, args, repo=None):
        self.calls.append(list(args))
        self.repos.append(repo)
        if args[0] == "repo":
            return {"nameWithOwner": "gujialind/investring"}
        if args[0] == "api" and args[1].startswith("repos/"):
            return self.probe_payload
        if args[0] == "api":
            query = next((arg for arg in args if arg.startswith("query=")), "")
            if "closingIssuesReferences" in query:
                if self.closing_error:
                    raise self.closing_error
                return {"data": {"repository": {"pullRequest": {
                    "closingIssuesReferences": {"nodes": self.closing_nodes}}}}}
            if self.graphql_error:
                raise self.graphql_error
            return {"data": {"repository": {"issue": {"timelineItems": {"nodes": self.graphql_nodes}}}}}
        if args[0] == "issue":
            if self.issue is None:
                raise status.StatusError("gh issue view failed (exit 1): Could not resolve to an Issue")
            return self.issue
        if args[0] == "pr" and args[1] == "view":
            number = int(args[2])
            return self.pulls.get(number) or _pull(number=number, state="OPEN")
        if args[0] == "pr" and args[1] == "list":
            # `gh pr list` 的行不含 statusCheckRollup / closingIssuesReferences / comments。
            fields = ("number", "title", "state", "mergedAt", "mergeCommit", "headRefName", "url")
            return [{field: pull.get(field) for field in fields} for pull in self.pulls.values()]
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


def _pull(number=1062, state="MERGED", checks=None, merged_at="2026-12-09T00:00:00Z", closes=(1061,)):
    return {
        "number": number,
        "title": "chore(scripts): status 查询 (#1061)",
        "state": state,
        "mergedAt": merged_at if state == "MERGED" else None,
        "mergeCommit": {"oid": "a" * 40} if state == "MERGED" else None,
        "headRefName": "chore/1061-phase0",
        "statusCheckRollup": checks if checks is not None else CHECKS,
        "url": f"https://github.com/gujialind/investring/pull/{number}",
        "closingIssuesReferences": [{"number": issue} for issue in closes],
        "comments": [],
    }


@pytest.mark.parametrize("raw,expected", [
    ("1061", ("auto", 1061, None)),
    ("#985", ("auto", 985, None)),
    ("issue 1061", ("issue", 1061, None)),
    ("PR 1062", ("pr", 1062, None)),
    ("https://github.com/gujialind/investring/issues/1061", ("issue", 1061, "gujialind/investring")),
    ("https://github.com/gujialind/investring/pull/1062", ("pr", 1062, "gujialind/investring")),
    ("https://github.com/pull/investring/issues/5", ("issue", 5, "pull/investring")),
])
def test_parse_target_accepts_supported_forms(raw, expected):
    assert status.parse_target(raw) == expected


def test_parse_target_rejects_garbage():
    with pytest.raises(status.StatusError):
        status.parse_target("not-a-target")


def test_parse_target_rejects_non_github_host():
    with pytest.raises(status.StatusError) as excinfo:
        status.parse_target("https://ghe.example.com/o/r/issues/5")
    assert "unsupported host" in str(excinfo.value)


def test_parse_target_rejects_trailing_garbage_after_number():
    with pytest.raises(status.StatusError):
        status.parse_target("https://github.com/gujialind/investring/issues/12abc")


def test_parse_target_accepts_legitimate_url_suffixes():
    assert status.parse_target("https://github.com/gujialind/investring/pull/1062/files") == (
        "pr", 1062, "gujialind/investring")
    assert status.parse_target("https://github.com/gujialind/investring/issues/1061#issuecomment-1") == (
        "issue", 1061, "gujialind/investring")


def test_rollup_buckets_and_names_failures():
    summary = status.rollup(CHECKS)
    assert summary["total"] == 5
    assert summary["passed"] == 2
    assert summary["failed"] == 1
    assert summary["skipped"] == 1
    assert summary["pending"] == 1
    assert summary["failedNames"] == ["Frontend E2E"]


def test_rollup_counts_completed_check_without_conclusion_as_pending():
    checks = [{"__typename": "CheckRun", "name": "Mystery", "status": "COMPLETED", "conclusion": None}]
    summary = status.rollup(checks)
    assert summary["pending"] == 1
    assert summary["passed"] == 0


def test_rollup_counts_unknown_conclusion_as_failed_and_names_it():
    checks = [{"__typename": "CheckRun", "name": "Weird", "status": "COMPLETED", "conclusion": "NEW_STATE"}]
    summary = status.rollup(checks)
    assert summary["failed"] == 1
    assert summary["failedNames"] == ["Weird"]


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


def test_last_comment_strips_control_characters_and_newlines():
    comment = status.last_comment([
        {"author": {"login": "a"}, "createdAt": "t", "url": "u",
         "body": "line1\nline2\x1b[31mred\x00"},
    ])
    assert "\n" not in comment["bodyPreview"]
    assert "\x1b" not in comment["bodyPreview"]
    assert "\x00" not in comment["bodyPreview"]
    assert comment["bodyLength"] == len("line1\nline2\x1b[31mred\x00")


def test_last_comment_is_none_when_empty():
    assert status.last_comment([]) is None


def test_build_issue_report_merges_timeline_and_title_search(monkeypatch):
    fake = FakeGh(issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
        {"__typename": "CrossReferencedEvent", "source": {"number": 1062}},
    ])
    monkeypatch.setattr(status, "load_gh", fake)
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["kind"] == "issue"
    assert [entry["number"] for entry in report["linkedPullRequests"]] == [1062]
    assert report["mergeCommit"] == "a" * 40
    assert report["checks"]["failed"] == 1
    assert report["labels"] == ["documentation", "chore"]
    assert report["timelineQueryFailed"] is False
    assert report["truncated"] is False


def test_build_issue_report_picks_latest_merged_by_time(monkeypatch):
    pulls = {
        1070: _pull(number=1070, merged_at="2026-12-01T00:00:00Z"),
        1062: _pull(number=1062, merged_at="2026-12-09T00:00:00Z"),
    }
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls=pulls, graphql_nodes=[
        {"__typename": "CrossReferencedEvent", "source": {"number": 1070}},
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
    ]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert [entry["number"] for entry in report["linkedPullRequests"]] == [1062, 1070]
    assert report["mergeCommit"] == "a" * 40


def test_build_issue_report_marks_timeline_failure(monkeypatch, capsys):
    fake = FakeGh(issue=_issue(), pulls={1062: _pull()},
                  graphql_error=status.StatusError("gh api failed (exit 1): bad credentials"))
    monkeypatch.setattr(status, "load_gh", fake)
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["timelineQueryFailed"] is True
    assert report["titleSearchOnly"] is True
    # 权威性取决于 GraphQL 核实而非发现来源：降级下经核实的标题命中仍是权威答案。
    assert report["mergeCommit"] == "a" * 40
    assert "timeline query failed" in capsys.readouterr().err


def test_title_search_hit_without_closing_reference_is_not_authoritative(monkeypatch):
    pulls = {1062: _pull(number=1062, merged_at="2026-12-09T00:00:00Z", closes=())}
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls=pulls, graphql_nodes=[],
                                                 closing_nodes=[]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert [entry["source"] for entry in report["linkedPullRequests"]] == ["titleSearch"]
    assert report["mergeCommit"] is None
    assert report["checksUnknown"] is True


def test_closing_reference_url_from_other_repo_is_not_a_match():
    repo = "gujialind/investring"
    assert status._closing_reference_matches(
        {"number": 1061, "url": "https://github.com/other/repo/issues/1061"}, repo, 1061) is False
    assert status._closing_reference_matches(
        {"number": 1061, "url": "https://github.com/gujialind/investring/issues/1061"}, repo, 1061) is True


def test_explicit_issue_target_on_pull_request_is_rejected(monkeypatch):
    payload = _issue(number=1062)
    payload["url"] = "https://github.com/gujialind/investring/pull/1062"
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=payload, pulls={1062: _pull(number=1062)}))
    with pytest.raises(status.StatusError) as excinfo:
        status.build_report("issue", 1062, "gujialind/investring")
    assert "is a pull request" in str(excinfo.value)


def test_top_level_checks_are_marked_unknown_without_verified_closing_pr(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue()))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["checksUnknown"] is True
    assert "checks: unknown" in status.render(report)


def test_closing_reference_from_other_repo_is_not_authoritative(monkeypatch):
    """gh 的 closingIssuesReferences 不含仓库，跨仓判定必须走 GraphQL；此处模拟他仓同号 issue。"""
    monkeypatch.setattr(status, "load_gh", FakeGh(
        issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
            {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
        ],
        closing_nodes=[{"number": 1061, "repository": {"nameWithOwner": "someone-else/investring"}}]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["linkedPullRequests"][0]["closesIssue"] is True  # PR 声明关闭同号 issue
    assert report["mergeCommit"] is None  # 但 GraphQL 核实不是本仓，不作为权威结论
    assert report["closingReferenceUnverified"] is False


def test_cross_repo_pull_request_is_never_marked_as_closing_this_issue(monkeypatch):
    """他仓 PR 即使声明关闭同号 issue，也不得在条目上打 closes-this-issue。"""
    monkeypatch.setattr(status, "load_gh", FakeGh(
        issue=_issue(), pulls={}, graphql_nodes=[
            {"__typename": "CrossReferencedEvent",
             "source": {"number": 1062, "repository": {"nameWithOwner": "other/repo"}}},
        ]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    entry = report["linkedPullRequests"][0]
    assert entry["repository"] == "other/repo"
    assert entry["closesIssue"] is False
    assert "closes-this-issue" not in status.render(report)


def test_entries_without_detail_query_are_marked_not_queried(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={
        1062: _pull(number=1062, state="OPEN", merged_at=None, closes=()),
    }, graphql_nodes=[]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    entry = report["linkedPullRequests"][0]
    assert entry["source"] == "titleSearch"
    assert entry["checksNotQueried"] is True
    assert entry["checks"] is None
    assert "checks: not queried" in status.render(report)


def test_unverifiable_closing_reference_is_flagged(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(
        issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
            {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
        ], closing_error=status.StatusError("gh api failed (exit 1): rate limited")))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["mergeCommit"] is None
    assert report["closingReferenceUnverified"] is True


def test_unverifiable_closing_reference_is_rendered_and_warned(monkeypatch, capsys):
    monkeypatch.setattr(status, "load_gh", FakeGh(
        issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
            {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
        ], closing_error=status.StatusError("gh api failed (exit 1): rate limited")))
    text = status.render(status.build_report("issue", 1061, "gujialind/investring"))
    assert "closing-reference verification failed" in text
    assert "closing-reference verification failed" in capsys.readouterr().err


def test_closing_reference_match_reads_name_with_owner_case_insensitively():
    repo = "gujialind/investring"
    assert status._closing_reference_matches(
        {"number": 1061, "repository": {"nameWithOwner": "Gujialind/InvestRing"}}, repo, 1061) is True
    assert status._closing_reference_matches(
        {"number": 1061, "repository": {"nameWithOwner": "other/investring"}}, repo, 1061) is False
    assert status._closing_reference_matches({"number": 1061}, repo, 1061) is True  # 无仓库信息时无法判定
    assert status._closing_reference_matches(
        {"number": 1062, "repository": {"nameWithOwner": repo}}, repo, 1061) is False


def test_verify_closing_reference_returns_none_when_references_are_truncated(monkeypatch):
    monkeypatch.setattr(status, "load_gh", lambda args, repo=None: {
        "data": {"repository": {"pullRequest": {"closingIssuesReferences": {
            "nodes": [{"number": 1, "repository": {"nameWithOwner": "gujialind/investring"}}],
            "pageInfo": {"hasNextPage": True}}}}}})
    # 目标 issue 不在首页且已分页截断：不能断言"未关闭"，只能报无法判定。
    assert status.verify_closing_reference("gujialind/investring", 1062, 1061) is None


def test_verify_closing_reference_returns_none_when_repository_is_unknown(monkeypatch):
    monkeypatch.setattr(status, "load_gh", lambda args, repo=None: {
        "data": {"repository": {"pullRequest": {"closingIssuesReferences": {
            "nodes": [{"number": 1061, "repository": {}}],
            "pageInfo": {"hasNextPage": False}}}}}})
    assert status.verify_closing_reference("gujialind/investring", 1062, 1061) is None


def test_verify_closing_reference_returns_none_for_null_nodes(monkeypatch):
    monkeypatch.setattr(status, "load_gh", lambda args, repo=None: {
        "data": {"repository": {"pullRequest": {"closingIssuesReferences": {
            "nodes": [None, {"number": 1, "repository": {"nameWithOwner": "gujialind/investring"}}],
            "pageInfo": {"hasNextPage": False}}}}}})
    assert status.verify_closing_reference("gujialind/investring", 1062, 1061) is None


def test_top_level_checks_are_unknown_when_closing_pr_detail_failed(monkeypatch):
    def fake(args, repo=None):
        if args[:2] == ["pr", "view"]:
            raise status.StatusError("gh pr view failed (exit 1): rate limited")
        return FakeGh(issue=_issue(), pulls={}, graphql_nodes=[
            {"__typename": "ConnectedEvent", "subject": {
                "number": 1062, "state": "MERGED", "mergedAt": "2026-12-09T00:00:00Z",
                "mergeCommit": {"oid": "c" * 40},
                "repository": {"nameWithOwner": "gujialind/investring"}}},
        ])(args, repo)

    monkeypatch.setattr(status, "load_gh", fake)
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["mergeCommit"] == "c" * 40
    assert report["checks"] is None
    assert report["checksUnknown"] is True
    assert "checks: unknown" in status.render(report)


def test_verification_budget_is_capped_and_flagged(monkeypatch):
    pulls = {n: _pull(number=n, merged_at=f"2026-12-09T00:00:{n:02d}Z", closes=())
             for n in range(1, status.VERIFY_LIMIT + 3)}
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls=pulls, graphql_nodes=[],
                                                 closing_nodes=[]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["verificationTruncated"] is True
    assert report["mergeCommit"] is None
    assert report["closingReferenceUnverified"] is True
    assert "verification capped" in status.render(report)


def test_degraded_discovery_without_candidates_is_not_reported_as_absent(monkeypatch):
    """时间线查询失败且标题检索无命中时，不得断言"没有关闭 PR"。"""
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={},
                                                 graphql_error=status.StatusError("boom")))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["linkedPullRequests"] == []
    assert report["mergeCommit"] is None
    assert report["closingReferenceUnverified"] is True


def test_last_comment_prefers_newest_created_at():
    comment = status.last_comment([
        {"author": {"login": "old"}, "createdAt": "2026-12-01T00:00:00Z", "url": "u1", "body": "旧"},
        {"author": {"login": "new"}, "createdAt": "2026-12-09T00:00:00Z", "url": "u2", "body": "新"},
        {"author": {"login": "mid"}, "createdAt": "2026-12-05T00:00:00Z", "url": "u3", "body": "中"},
    ])
    assert comment["author"] == "new"


def test_render_scrubs_remote_controlled_strings(monkeypatch):
    pull = _pull(number=1062)
    pull["title"] = "evil\x1b[31m\nfake: 0 failed"
    pull["headRefName"] = "branch\x1b[0m\nfake"
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={1062: pull}, graphql_nodes=[
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
    ]))
    text = status.render(status.build_report("issue", 1061, "gujialind/investring"))
    assert "\x1b" not in text
    assert "evil" in text and "fake: 0 failed" in text
    assert all("fake" not in line or line.startswith(("  #", "    repo=", "title:")) for line in text.splitlines())


def test_verify_closing_reference_confirms_hit_even_when_truncated(monkeypatch):
    monkeypatch.setattr(status, "load_gh", lambda args, repo=None: {
        "data": {"repository": {"pullRequest": {"closingIssuesReferences": {
            "nodes": [{"number": 1061, "repository": {"nameWithOwner": "gujialind/investring"}}],
            "pageInfo": {"hasNextPage": True}}}}}})
    assert status.verify_closing_reference("gujialind/investring", 1062, 1061) is True


def test_older_verified_candidate_is_reported_as_possibly_stale(monkeypatch):
    """更新的候选无法核实时不得声称顶层字段"未知"，而应标记可能过期。"""
    pulls = {
        1062: _pull(number=1062, merged_at="2026-12-09T00:00:00Z"),
        1070: _pull(number=1070, merged_at="2026-12-01T00:00:00Z"),
    }
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls=pulls, graphql_nodes=[
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
        {"__typename": "ConnectedEvent", "subject": {"number": 1070}},
    ]))
    monkeypatch.setattr(status, "verify_closing_reference",
                        lambda repo, pr_number, issue_number: None if pr_number == 1062 else True)
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["mergeCommit"] == "a" * 40
    assert report["closingReferenceUnverified"] is False
    assert report["newerCandidateUnverified"] is True
    assert "may be stale" in status.render(report)


def test_detail_query_does_not_download_comments(monkeypatch):
    fake = FakeGh(issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
    ])
    monkeypatch.setattr(status, "load_gh", fake)
    status.build_report("issue", 1061, "gujialind/investring")
    detail_fields = next(call[call.index("--json") + 1] for call in fake.calls
                         if call[:2] == ["pr", "view"])
    assert "comments" not in detail_fields
    assert "statusCheckRollup" in detail_fields


def test_timeline_null_nodes_are_skipped(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
        None,
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
    ]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert [entry["number"] for entry in report["linkedPullRequests"]] == [1062]


def test_detail_cap_marks_entries_as_skipped(monkeypatch):
    nodes = [{"__typename": "ConnectedEvent", "subject": {"number": n}} for n in range(1, status.DETAIL_LIMIT + 3)]
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={}, graphql_nodes=nodes))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["detailTruncated"] is True
    assert any(entry["detailSkipped"] for entry in report["linkedPullRequests"])


def test_skipped_detail_entries_report_checks_as_not_queried(monkeypatch):
    nodes = [{"__typename": "ConnectedEvent", "subject": {"number": n}} for n in range(1, status.DETAIL_LIMIT + 3)]
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={}, graphql_nodes=nodes))
    report = status.build_report("issue", 1061, "gujialind/investring")
    skipped = [entry for entry in report["linkedPullRequests"] if entry["detailSkipped"]]
    assert skipped
    assert all(entry["checksNotQueried"] is True for entry in skipped)
    assert "checks: not queried" in status.render(report)


def test_detail_budget_prioritizes_newest_merged_pull_request(monkeypatch):
    """时间线按最旧在前返回；预算耗尽时必须先给已合并且最新的那条。"""
    nodes = []
    for index in range(1, status.DETAIL_LIMIT + 2):
        nodes.append({"__typename": "ConnectedEvent", "subject": {
            "number": index, "state": "OPEN", "mergedAt": None,
            "repository": {"nameWithOwner": "gujialind/investring"}}})
    nodes.append({"__typename": "ConnectedEvent", "subject": {
        "number": 2000, "state": "MERGED", "mergedAt": "2026-12-09T00:00:00Z",
        "mergeCommit": {"oid": "b" * 40}, "repository": {"nameWithOwner": "gujialind/investring"}}})
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={
        2000: _pull(number=2000, merged_at="2026-12-09T00:00:00Z"),
    }, graphql_nodes=nodes))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["mergeCommit"] == "a" * 40
    assert report["closingReferenceUnverified"] is False


def test_failed_detail_query_reports_checks_as_not_queried(monkeypatch):
    def fake(args, repo=None):
        if args[:2] == ["pr", "view"]:
            raise status.StatusError("gh pr view failed (exit 1): rate limited")
        return FakeGh(issue=_issue(), pulls={}, graphql_nodes=[
            {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
        ])(args, repo)

    monkeypatch.setattr(status, "load_gh", fake)
    report = status.build_report("issue", 1061, "gujialind/investring")
    entry = report["linkedPullRequests"][0]
    assert entry["detailQueryFailed"] is True
    assert entry["checksNotQueried"] is True
    assert "checks: not queried" in status.render(report)


def test_build_issue_report_uses_timeline_repository_for_detail_fetch(monkeypatch):
    fake = FakeGh(issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
        {"__typename": "CrossReferencedEvent",
         "source": {"number": 1062, "repository": {"nameWithOwner": "other/repo"}}},
    ])
    monkeypatch.setattr(status, "load_gh", fake)
    status.build_report("issue", 1061, "gujialind/investring")
    detail_calls = [call for call in fake.calls if call[:2] == ["pr", "view"]]
    assert detail_calls
    assert "other/repo" in fake.repos


def test_build_issue_report_flags_truncated_comments(monkeypatch):
    comments = [{"author": {"login": "a"}, "createdAt": "t", "url": "u", "body": "x"}] * status.COMMENTS_LIMIT
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(comments=comments)))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["commentsTruncated"] is True


def test_build_issue_report_marks_truncation(monkeypatch):
    nodes = [{"__typename": "ConnectedEvent", "subject": {"number": 1}}] * status.TIMELINE_LIMIT
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={}, graphql_nodes=nodes))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["truncated"] is True


def test_build_report_auto_falls_back_to_pull_request(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=None, pulls={1062: _pull()}))
    report = status.build_report("auto", 1062, "gujialind/investring")
    assert report["kind"] == "pr"
    assert report["mergedAt"] == "2026-12-09T00:00:00Z"
    assert report["mergeCommit"] == "a" * 40


def test_auto_detects_pull_request_returned_by_issue_view(monkeypatch):
    """gh 的 issue view 对 PR 也会成功返回；必须按 url 路径段改走 PR 分支。"""
    payload = _issue(number=1062)
    payload["url"] = "https://github.com/gujialind/investring/pull/1062"
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=payload, pulls={1062: _pull(number=1062, closes=())}))
    report = status.build_report("auto", 1062, "gujialind/investring")
    assert report["kind"] == "pr"
    assert report["number"] == 1062


def test_auto_keeps_issue_when_url_points_at_issues(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue()))
    assert status.build_report("auto", 1061, "gujialind/investring")["kind"] == "issue"


def test_auto_does_not_treat_transport_failure_as_pull_request(monkeypatch):
    def boom(args, repo=None):
        raise status.StatusError("gh issue view failed (exit 1): bad credentials")

    monkeypatch.setattr(status, "load_gh", boom)
    with pytest.raises(status.StatusError) as excinfo:
        status.build_report("auto", 1062, "gujialind/investring")
    assert "bad credentials" in str(excinfo.value)


def test_auto_keeps_original_error_when_probe_says_issue(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=None, probe_payload={"number": 1062}))
    with pytest.raises(status.StatusError) as excinfo:
        status.build_report("auto", 1062, "gujialind/investring")
    assert "Could not resolve to an Issue" in str(excinfo.value)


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


def test_render_surfaces_degraded_and_truncated_warnings(monkeypatch):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={},
                                                 graphql_error=status.StatusError("boom")))
    text = status.render(status.build_report("issue", 1061, "gujialind/investring"))
    assert "timeline query failed" in text


def test_render_warns_when_details_were_skipped(monkeypatch):
    nodes = [{"__typename": "ConnectedEvent", "subject": {"number": n}} for n in range(1, status.DETAIL_LIMIT + 3)]
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={}, graphql_nodes=nodes))
    text = status.render(status.build_report("issue", 1061, "gujialind/investring"))
    assert "some PR details were skipped or failed" in text


def test_pull_report_reports_closing_reference_repository(monkeypatch):
    pull = _pull(number=1062, closes=())
    pull["closingIssuesReferences"] = [
        {"number": 1061, "url": "https://github.com/gujialind/investring/issues/1061"},
        {"number": 5, "url": "https://github.com/other/repo/issues/5"},
    ]
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=None, pulls={1062: pull}))
    report = status.build_report("pr", 1062, "gujialind/investring")
    assert report["closingIssues"] == [
        {"number": 1061, "url": "https://github.com/gujialind/investring/issues/1061",
         "repository": "gujialind/investring"},
        {"number": 5, "url": "https://github.com/other/repo/issues/5", "repository": "other/repo"},
    ]
    assert "#5 (other/repo)" in status.render(report)


def test_timeline_parse_failure_does_not_leave_partial_entries(monkeypatch, capsys):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={1062: _pull()}, graphql_nodes=[
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
        {"__typename": "CrossReferencedEvent", "source": {"number": 1063, "repository": "not-a-dict"}},
    ]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["timelineQueryFailed"] is True
    assert all(entry["source"] == "titleSearch" for entry in report["linkedPullRequests"])
    assert "timeline query failed" in capsys.readouterr().err


def test_main_json_output_is_machine_readable(monkeypatch, capsys):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue()))
    assert status.main(["1061", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["number"] == 1061
    assert payload["linkedPullRequests"] == []
    assert payload["timelineQueryFailed"] is False


def test_rollup_skips_null_check_nodes():
    checks = [None, "not-a-dict", {"__typename": "CheckRun", "name": "ok", "status": "COMPLETED",
                                   "conclusion": "SUCCESS"}]
    summary = status.rollup(checks)
    assert summary["total"] == 1  # total 只统计真正处理过的检查，和各桶之和一致
    assert summary["passed"] == 1
    assert summary["unknown"] == 2  # 读不到的节点记为未知，不得静默丢弃成假绿
    assert "unknown (unreadable check nodes): 2" in status.format_checks(summary)


def test_rollup_counts_cancelled_and_stale_as_failed():
    checks = [
        {"__typename": "CheckRun", "name": "Cancelled", "status": "COMPLETED", "conclusion": "CANCELLED"},
        {"__typename": "CheckRun", "name": "Stale", "status": "COMPLETED", "conclusion": "STALE"},
        {"__typename": "CheckRun", "name": "Neutral", "status": "COMPLETED", "conclusion": "NEUTRAL"},
    ]
    summary = status.rollup(checks)
    assert summary["failed"] == 2
    assert summary["skipped"] == 1
    assert sorted(summary["failedNames"]) == ["Cancelled", "Stale"]


def test_main_rejects_malformed_repo(capsys):
    assert status.main(["1061", "--repo", "owner"]) == status.EXIT_ERROR
    assert "expected owner/name" in capsys.readouterr().err


def test_null_closing_reference_nodes_do_not_abort_report(monkeypatch):
    pull = _pull(number=1062)
    pull["closingIssuesReferences"] = [None, "not-a-dict", {"number": 1061}]
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(), pulls={1062: pull}, graphql_nodes=[
        {"__typename": "ConnectedEvent", "subject": {"number": 1062}},
    ]))
    report = status.build_report("issue", 1061, "gujialind/investring")
    assert report["linkedPullRequests"][0]["closesIssue"] is True
    assert report["mergeCommit"] == "a" * 40


def test_main_json_output_scrubs_control_characters(monkeypatch, capsys):
    issue = _issue()
    issue["title"] = "标题\x9b31m伪造"
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=issue))
    assert status.main(["1061", "--json"]) == 0
    out = capsys.readouterr().out
    assert "\x9b" not in out
    assert json.loads(out)["title"] == "标题31m伪造"


def test_parse_target_rejects_absurdly_long_number():
    with pytest.raises(status.StatusError):
        status.parse_target("9" * 5000)


def test_main_returns_error_code_when_gh_fails(monkeypatch, capsys):
    def boom(args, repo=None):
        raise status.StatusError("gh CLI not found in PATH")

    monkeypatch.setattr(status, "load_gh", boom)
    assert status.main(["1061"]) == status.EXIT_ERROR
    assert "status query failed" in capsys.readouterr().err


def test_main_rejects_unparsable_target(capsys):
    assert status.main(["nonsense"]) == status.EXIT_ERROR
    assert "cannot parse target" in capsys.readouterr().err


def test_main_rejects_repo_conflicting_with_url(capsys):
    assert status.main(["https://github.com/other/repo/issues/5", "--repo", "me/mine"]) == status.EXIT_ERROR
    assert "conflicts with URL repository" in capsys.readouterr().err


def test_main_accepts_repo_matching_url_case_insensitively(monkeypatch, capsys):
    monkeypatch.setattr(status, "load_gh", FakeGh(issue=_issue(number=5)))
    assert status.main(["https://github.com/Gujialind/Investring/issues/5",
                        "--repo", "gujialind/investring", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["number"] == 5


def test_main_returns_error_code_on_unexpected_payload_shape(monkeypatch, capsys):
    def boom(kind, number, repo):
        raise KeyError("number")

    monkeypatch.setattr(status, "build_report", boom)
    assert status.main(["1061", "--repo", "gujialind/investring"]) == status.EXIT_ERROR
    assert "unexpected gh payload shape" in capsys.readouterr().err


def test_load_gh_converts_non_json_output_into_status_error(monkeypatch):
    monkeypatch.setattr(status, "run_gh", lambda args, repo=None: "<html>rate limited</html>")
    with pytest.raises(status.StatusError):
        status.load_gh(["issue", "view", "1"])


def test_run_gh_aborts_after_global_budget(monkeypatch):
    monkeypatch.setattr(status.shutil, "which", lambda name: "/usr/bin/gh")
    status.start_budget(-1)
    try:
        with pytest.raises(status.StatusError) as excinfo:
            status.run_gh(["issue", "view", "1"])
    finally:
        status._deadline = None
    assert "global time budget" in str(excinfo.value)


def test_run_gh_converts_timeout_into_status_error(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=status.GH_TIMEOUT)

    monkeypatch.setattr(status.shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(status.subprocess, "run", timeout)
    with pytest.raises(status.StatusError):
        status.run_gh(["issue", "view", "1"])
