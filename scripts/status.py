"""Query live issue/PR state so bodies stop copying it (#1061 Phase 0).

只读查询：linked PR、merge commit、check rollup、最后评论。正文与评论不再抄写这些实时字段，
需要时运行本脚本或 `gh`。不写远端、不改 issue 状态；查询失败退出码为 2，不作门禁判红。
"""

import argparse
import json
import re
import shutil
import subprocess
import sys

EXIT_ERROR = 2
COMMENT_PREVIEW = 200
GH_TIMEOUT = 60
TIMELINE_LIMIT = 100
SEARCH_LIMIT = 50
TARGET = re.compile(r"^(?:(?P<kind>issue|pr)\s*)?#?(?P<number>\d+)$", re.IGNORECASE)
URL_TARGET = re.compile(
    r"^https?://[^/]+/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?P<kind>issues|pull)/(?P<number>\d+)")
ISSUE_FIELDS = "number,state,closedAt,title,labels,url,comments"
PR_FIELDS = "number,state,mergedAt,mergeCommit,headRefName,statusCheckRollup,url,title,closingIssuesReferences,comments"
LINKED_PR_QUERY = """
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){
    issue(number:$number){
      timelineItems(first:%d, itemTypes:[CROSS_REFERENCED_EVENT,CONNECTED_EVENT]){
        nodes{
          __typename
          ... on CrossReferencedEvent{source{... on PullRequest{number title state mergedAt url headRefName mergeCommit{oid}}}}
          ... on ConnectedEvent{subject{... on PullRequest{number title state mergedAt url headRefName mergeCommit{oid}}}}
        }
      }
    }
  }
}
""" % TIMELINE_LIMIT
PASSED = {"SUCCESS"}
FAILED = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
SKIPPED = {"SKIPPED", "CANCELLED", "STALE", "NEUTRAL"}
PENDING = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}


class StatusError(RuntimeError):
    """gh 不可用、参数非法或 API 失败。"""


def run_gh(args: list[str], repo: str | None = None) -> str:
    if shutil.which("gh") is None:
        raise StatusError("gh CLI not found in PATH")
    command = ["gh", *args]
    if repo:
        command += ["--repo", repo]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=GH_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise StatusError(f"gh {args[0]} timed out after {GH_TIMEOUT}s") from exc
    if proc.returncode:
        detail = proc.stderr.strip()[:200]
        raise StatusError(f"gh {args[0]} failed (exit {proc.returncode}): {detail}")
    return proc.stdout


def load_gh(args: list[str], repo: str | None = None):
    try:
        return json.loads(run_gh(args, repo))
    except json.JSONDecodeError as exc:
        raise StatusError(f"gh {args[0]} returned non-JSON output: {exc}") from exc


def detect_repo() -> str:
    name = load_gh(["repo", "view", "--json", "nameWithOwner"]).get("nameWithOwner")
    if not name:
        raise StatusError("cannot detect repository; pass --repo owner/name")
    return name


def parse_target(raw: str) -> tuple[str, int, str | None]:
    """返回 (kind, number, repo)；kind 为 issue / pr / auto，repo 仅在给出 URL 时非空。"""
    text = raw.strip()
    url = URL_TARGET.match(text)
    if url:
        return ("pr" if url["kind"] == "pull" else "issue"), int(url["number"]), f"{url['owner']}/{url['repo']}"
    hit = TARGET.match(text)
    if not hit:
        raise StatusError(f"cannot parse target: {raw!r} (use 1061, issue 1061, pr 1062 or a URL)")
    return (hit["kind"] or "auto").lower(), int(hit["number"]), None


def rollup(checks: list[dict] | None) -> dict | None:
    """把 statusCheckRollup 归并成 passed / failed / pending / skipped 计数，并点名失败项。

    无结论（conclusion 为空）一律归 pending；未识别的结论字符串归 failed 并点名——
    报绿比报未知更危险。
    """
    if checks is None:
        return None
    summary = {"total": len(checks), "passed": 0, "failed": 0, "pending": 0, "skipped": 0, "failedNames": []}
    for check in checks:
        if check.get("__typename") == "StatusContext":
            verdict, done = check.get("state", ""), True
        else:
            verdict, done = check.get("conclusion") or "", check.get("status") == "COMPLETED"
        name = check.get("name") or check.get("context") or "?"
        if not done or not verdict or verdict in PENDING:
            summary["pending"] += 1
        elif verdict in FAILED:
            summary["failed"] += 1
            summary["failedNames"].append(name)
        elif verdict in SKIPPED:
            summary["skipped"] += 1
        elif verdict in PASSED:
            summary["passed"] += 1
        else:  # 未识别的结论字符串：按失败处理并点名，不静默报绿
            summary["failed"] += 1
            summary["failedNames"].append(name)
    return summary


def last_comment(comments: list[dict] | None) -> dict | None:
    if not comments:
        return None
    comment = comments[-1]
    body = comment.get("body") or ""
    return {
        "author": (comment.get("author") or {}).get("login"),
        "createdAt": comment.get("createdAt"),
        "url": comment.get("url"),
        "bodyLength": len(body),
        "bodyPreview": body[:COMMENT_PREVIEW],
    }


def pull_request_entry(raw: dict, repo: str | None = None) -> dict:
    number = raw["number"]
    detail = load_gh(["pr", "view", str(number), "--json", PR_FIELDS], repo) if "statusCheckRollup" not in raw else raw
    return {
        "number": number,
        "title": detail.get("title"),
        "state": detail.get("state"),
        "mergedAt": detail.get("mergedAt"),
        "mergeCommit": (detail.get("mergeCommit") or {}).get("oid"),
        "headRefName": detail.get("headRefName"),
        "url": detail.get("url"),
        "checks": rollup(detail.get("statusCheckRollup")),
    }


def linked_pull_requests(repo: str, number: int) -> tuple[list[dict], dict]:
    """双路检索：issue 时间线（cross-referenced / connected）+ PR 标题含编号。

    返回 (entries, flags)；flags 记录降级与截断，机器消费者据此判断结果是否完整。
    """
    owner, _, name = repo.partition("/")
    flags = {"timelineQueryFailed": False, "truncated": False}
    found: dict[int, dict] = {}
    try:
        data = load_gh([
            "api", "graphql", "-f", f"query={LINKED_PR_QUERY}",
            "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}",
        ])
        nodes = data["data"]["repository"]["issue"]["timelineItems"]["nodes"]
        flags["truncated"] = len(nodes) >= TIMELINE_LIMIT
        for node in nodes:
            subject = node.get("source") or node.get("subject") or {}
            if subject.get("number"):
                found[subject["number"]] = subject
    except (StatusError, KeyError, TypeError) as exc:
        flags["timelineQueryFailed"] = True
        print(f"warning: timeline query failed ({exc}); falling back to title search only", file=sys.stderr)
    rows = load_gh([
        "pr", "list", "--state", "all", "--limit", str(SEARCH_LIMIT),
        "--search", f"{number} in:title",
        "--json", "number,title,state,mergedAt,mergeCommit,headRefName,url",
    ], repo)
    if len(rows) >= SEARCH_LIMIT:
        flags["truncated"] = True
    for raw in rows:
        found.setdefault(raw["number"], raw)
    entries = [pull_request_entry(raw, repo) for raw in found.values()]
    return sorted(entries, key=lambda entry: entry["number"]), flags


def build_report(kind: str, number: int, repo: str) -> dict:
    if kind == "auto":
        try:
            load_gh(["issue", "view", str(number), "--json", "number"], repo)
            kind = "issue"
        except StatusError:
            kind = "pr"
    if kind == "issue":
        issue = load_gh(["issue", "view", str(number), "--json", ISSUE_FIELDS], repo)
        pulls, flags = linked_pull_requests(repo, number)
        merged = [entry for entry in pulls if entry["state"] == "MERGED" and entry["mergeCommit"]]
        latest = max(merged, key=lambda entry: entry["mergedAt"] or "", default=None)
        return {
            "kind": "issue",
            "repo": repo,
            "number": issue["number"],
            "title": issue.get("title"),
            "state": issue.get("state"),
            "closedAt": issue.get("closedAt"),
            "labels": [label["name"] for label in issue.get("labels") or []],
            "url": issue.get("url"),
            "linkedPullRequests": pulls,
            "mergeCommit": latest["mergeCommit"] if latest else None,
            "checks": latest["checks"] if latest else None,
            "lastComment": last_comment(issue.get("comments")),
            **flags,
        }
    pull = load_gh(["pr", "view", str(number), "--json", PR_FIELDS], repo)
    entry = pull_request_entry(pull, repo)
    return {
        "kind": "pr",
        "repo": repo,
        "number": entry["number"],
        "title": entry["title"],
        "state": entry["state"],
        "closedAt": None,
        "mergedAt": entry["mergedAt"],
        "labels": [],
        "url": entry["url"],
        "linkedPullRequests": [],
        "closingIssues": [ref["number"] for ref in pull.get("closingIssuesReferences") or []],
        "mergeCommit": entry["mergeCommit"],
        "checks": entry["checks"],
        "lastComment": last_comment(pull.get("comments")),
        "timelineQueryFailed": False,
        "truncated": False,
    }


def format_checks(checks: dict | None) -> str:
    if not checks:
        return "checks: none"
    line = (f"checks: {checks['passed']} passed, {checks['failed']} failed, "
            f"{checks['skipped']} skipped, {checks['pending']} pending (total {checks['total']})")
    if checks["failedNames"]:
        line += f"\n    failed: {', '.join(checks['failedNames'])}"
    return line


def render(report: dict) -> str:
    lines = [f"{report['kind']} #{report['number']} [{report['state']}] {report['repo']}",
             f"title: {report['title']}",
             f"url: {report['url']}"]
    if report["kind"] == "issue":
        lines.append(f"closedAt: {report['closedAt'] or '-'}")
        lines.append(f"labels: {', '.join(report['labels']) or '-'}")
    else:
        lines.append(f"mergedAt: {report['mergedAt'] or '-'}")
        lines.append(f"closingIssues: {', '.join(f'#{n}' for n in report.get('closingIssues') or []) or '-'}")
    lines.append(f"mergeCommit: {report['mergeCommit'] or '-'}")
    lines.append(format_checks(report["checks"]))
    pulls = report["linkedPullRequests"]
    if report["kind"] == "issue":
        lines.append(f"linked PRs: {len(pulls)}")
        for entry in pulls:
            lines.append(f"  #{entry['number']} [{entry['state']}] {entry['title']}")
            lines.append(f"    branch={entry['headRefName']} mergedAt={entry['mergedAt'] or '-'} "
                         f"mergeCommit={entry['mergeCommit'] or '-'}")
            lines.append(f"    {format_checks(entry['checks'])}")
    if report.get("timelineQueryFailed"):
        lines.append("warning: timeline query failed; linked PRs come from title search only")
    if report.get("truncated"):
        lines.append("warning: result truncated at the retrieval limit; treat linked PR set as incomplete")
    comment = report["lastComment"]
    if comment:
        lines.append(f"last comment: {comment['createdAt']} by {comment['author']} ({comment['bodyLength']} chars)")
        lines.append(f"  {comment['url']}")
        lines.append(f"  {comment['bodyPreview']}")
    else:
        lines.append("last comment: none")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Query live issue/PR state (linked PR, merge commit, checks, last comment).")
    parser.add_argument("target", nargs="+",
                        help="1061 | issue 1061 | pr 1062 | https://github.com/owner/repo/issues/1061")
    parser.add_argument("--repo", help="owner/name；默认取当前目录的 gh 仓库")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)
    try:
        kind, number, url_repo = parse_target(" ".join(args.target))
        repo = args.repo or url_repo or detect_repo()
        report = build_report(kind, number, repo)
    except StatusError as exc:
        print(f"status query failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
