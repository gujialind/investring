"""Query live issue/PR state so bodies stop copying it (#1061 Phase 0).

只读查询：linked PR、merge commit、check rollup、最后评论。正文与评论不再抄写这些实时字段，
需要时运行本脚本或 `gh`。不写远端、不改 issue 状态；查询失败退出码为 2，不作门禁判红。

权威性口径：顶层 `mergeCommit` / `checks` 只取**确实关闭该 issue 且同仓**的 PR（`closingIssuesReferences`
命中）；仅在正文/标题里提到该 issue 的 PR 只列在 `linkedPullRequests`，不作为权威结论。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

EXIT_ERROR = 2
COMMENT_PREVIEW = 200
GH_TIMEOUT = 60
GLOBAL_BUDGET = 300  # 单次查询的总墙钟预算（秒）：避免逐次 60s 超时叠加成几十分钟挂死
TIMELINE_LIMIT = 100
SEARCH_LIMIT = 50
COMMENTS_LIMIT = 100  # 仅用于"可能截断"的保守提示；实际页大小由 gh 内部决定，脚本不显式传 limit
DETAIL_LIMIT = 20
VERIFY_LIMIT = 20
TARGET = re.compile(r"^(?:(?P<kind>issue|pr)\s*)?#?(?P<number>\d+)$", re.IGNORECASE)
CONTROL = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
URL_TARGET = re.compile(
    r"^https?://(?P<host>[^/]+)/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?P<kind>issues|pull)/(?P<number>\d+)(?:$|[/?#])")
ISSUE_FIELDS = "number,state,closedAt,title,labels,url,comments"
PR_FIELDS = "number,state,closedAt,labels,mergedAt,mergeCommit,headRefName,statusCheckRollup,url,title,closingIssuesReferences,comments"
# 关联 PR 的明细查询不需要 comments（只有顶层 pr view 的 last_comment 用），避免每次白拉 100 条正文。
PR_DETAIL_FIELDS = "number,state,mergedAt,mergeCommit,headRefName,statusCheckRollup,url,title,closingIssuesReferences"
LINKED_PR_QUERY = """
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){
    issue(number:$number){
      timelineItems(first:%d, itemTypes:[CROSS_REFERENCED_EVENT,CONNECTED_EVENT]){
        nodes{
          __typename
          ... on CrossReferencedEvent{source{... on PullRequest{number title state mergedAt url headRefName mergeCommit{oid} repository{nameWithOwner}}}}
          ... on ConnectedEvent{subject{... on PullRequest{number title state mergedAt url headRefName mergeCommit{oid} repository{nameWithOwner}}}}
        }
      }
    }
  }
}
""" % TIMELINE_LIMIT
CLOSING_QUERY = """
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){
    pullRequest(number:$number){
      closingIssuesReferences(first:20){nodes{number repository{nameWithOwner}} pageInfo{hasNextPage}}
    }
  }
}
"""
PASSED = {"SUCCESS"}
# CANCELLED / STALE 是终态非绿结论（gh pr checks 也按失败计），不能塞进 skipped 造成假绿。
FAILED = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR", "CANCELLED", "STALE"}
SKIPPED = {"SKIPPED", "NEUTRAL"}
PENDING = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}


class StatusError(RuntimeError):
    """gh 不可用、参数非法或 API 失败。"""


_deadline: float | None = None
_budget_seconds: float = GLOBAL_BUDGET


def start_budget(seconds: float = GLOBAL_BUDGET) -> None:
    """给整次查询设总墙钟预算；超时后剩余的 gh 调用直接放弃（按降级或 exit 2 处理）。"""
    global _deadline, _budget_seconds
    _budget_seconds = seconds
    _deadline = time.monotonic() + seconds


def budget_exceeded() -> bool:
    return _deadline is not None and time.monotonic() > _deadline


def run_gh(args: list[str], repo: str | None = None) -> str:
    if shutil.which("gh") is None:
        raise StatusError("gh CLI not found in PATH")
    if budget_exceeded():
        raise StatusError(f"global time budget ({_budget_seconds:g}s) exceeded before gh {args[0]}")
    command = ["gh", *args]
    if repo:
        command += ["--repo", repo]
    try:
        timeout = GH_TIMEOUT
        if _deadline is not None:  # 单次超时不超过剩余总预算
            timeout = max(1.0, min(GH_TIMEOUT, _deadline - time.monotonic()))
        proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise StatusError(f"gh {args[0]} timed out after {timeout:g}s") from exc
    except OSError as exc:
        raise StatusError(f"gh {args[0]} could not be executed: {exc}") from exc
    if proc.returncode:
        raise StatusError(f"gh {args[0]} failed (exit {proc.returncode}): {proc.stderr.strip()}")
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


def _to_number(digits: str) -> int:
    try:
        return int(digits)
    except ValueError as exc:  # 超长数字串会让 int() 抛错，必须落在 exit 2 的契约里
        raise StatusError(f"target number is too large: {digits[:20]}…") from exc


def parse_target(raw: str) -> tuple[str, int, str | None]:
    """返回 (kind, number, repo)；kind 为 issue / pr / auto，repo 仅在给出 URL 时非空。"""
    text = raw.strip()
    url = URL_TARGET.match(text)
    if url:
        if url["host"].lower() != "github.com":
            raise StatusError(f"unsupported host {url['host']!r}; pass --repo owner/name instead")
        return ("pr" if url["kind"] == "pull" else "issue"), _to_number(url["number"]), f"{url['owner']}/{url['repo']}"
    hit = TARGET.match(text)
    if not hit:
        raise StatusError(f"cannot parse target: {raw!r} (use 1061, issue 1061, pr 1062 or a URL)")
    return (hit["kind"] or "auto").lower(), _to_number(hit["number"]), None


def rollup(checks: list[dict] | None) -> dict | None:
    """把 statusCheckRollup 归并成 passed / failed / pending / skipped 计数，并点名失败项。

    无结论（conclusion 为空）一律归 pending；未识别的结论字符串归 failed 并点名——
    报绿比报未知更危险。
    """
    if checks is None:
        return None
    summary = {"total": 0, "passed": 0, "failed": 0, "pending": 0, "skipped": 0, "unknown": 0,
               "failedNames": []}
    for check in checks:
        if not isinstance(check, dict):
            summary["unknown"] += 1  # null/畸形节点是读不到的检查：记为未知，不得静默丢弃造成假绿
            continue
        summary["total"] += 1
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
    usable = [item for item in comments if isinstance(item, dict)]
    if not usable:
        return None
    # 不依赖 gh 的返回顺序：按 createdAt 取最新，避免分页/排序变化把旧评论当成最新。
    comment = max(usable, key=lambda item: item.get("createdAt") or "")
    body = comment.get("body") or ""
    # 评论正文来自远端任意用户：清掉控制字符与换行，避免终端转义注入与按行渲染被打乱。
    preview = CONTROL.sub("", body).replace("\n", " ")[:COMMENT_PREVIEW]
    return {
        "author": (comment.get("author") or {}).get("login"),
        "createdAt": comment.get("createdAt"),
        "url": comment.get("url"),
        "bodyLength": len(body),
        "bodyPreview": preview,
    }


def _closing_reference_matches(ref: dict, repo: str | None, issue_number: int | None) -> bool:
    """关闭引用必须同时命中 issue 编号与仓库，避免他仓同号 issue 被当成本仓的关闭依据。

    `gh pr view --json closingIssuesReferences` 不导出仓库（只有 id/number/url），此时无法判定，
    一律按"命中"处理；权威的顶层 mergeCommit/checks 由 `verify_closing_reference` 走 GraphQL 复核。
    """
    if ref.get("number") != issue_number:
        return False
    reference_repo = ref.get("repository")
    if not isinstance(reference_repo, dict) and isinstance(ref.get("url"), str):
        # gh 只导出 id/number/url：仓库从 url 推导，避免他仓同号 issue 被当成本仓关闭依据。
        match = URL_TARGET.match(ref["url"])
        if match:
            reference_repo = {"nameWithOwner": f"{match['owner']}/{match['repo']}"}
    if not isinstance(reference_repo, dict) or repo is None:
        return True
    name_with_owner = reference_repo.get("nameWithOwner")
    if not isinstance(name_with_owner, str) or not name_with_owner:
        return True
    return name_with_owner.lower() == repo.lower()


def pull_request_entry(raw: dict, repo: str | None, source: str, issue_number: int | None = None,
                       allow_detail: bool = True) -> dict:
    number = raw["number"]
    detail_repo = (raw.get("repository") or {}).get("nameWithOwner") or repo
    entry = {
        "number": number,
        "title": raw.get("title"),
        "state": raw.get("state"),
        "mergedAt": raw.get("mergedAt"),
        "mergeCommit": (raw.get("mergeCommit") or {}).get("oid") if isinstance(raw.get("mergeCommit"), dict)
        else raw.get("mergeCommit"),
        "headRefName": raw.get("headRefName"),
        "url": raw.get("url"),
        "repository": detail_repo,
        "checks": None,
        "closesIssue": False,
        "detailQueryFailed": False,
        "detailSkipped": False,
        "checksNotQueried": False,
        "detailQueried": False,
        "source": source,
    }
    needs_detail = "statusCheckRollup" in raw or raw.get("state") == "MERGED" or source == "timeline"
    if not needs_detail or not allow_detail:
        entry["detailSkipped"] = needs_detail and not allow_detail
        entry["checksNotQueried"] = True  # 两条早退路径都没有 checks：未知 ≠ 没有
        return entry
    entry["checksNotQueried"] = False
    detail = raw if "statusCheckRollup" in raw else None
    if detail is None:
        if budget_exceeded():
            # 总预算已耗尽：这是"跳过"而非"API 失败"，也不能算作发起过查询。
            entry["detailSkipped"] = True
            entry["checksNotQueried"] = True
            return entry
        try:
            entry["detailQueried"] = True  # 预算只统计真正发起过的查询
            detail = load_gh(["pr", "view", str(number), "--json", PR_DETAIL_FIELDS], detail_repo)
        except StatusError as exc:
            print(f"warning: detail query failed for {detail_repo}#{number}: {scrub(str(exc))}",
                  file=sys.stderr)
            entry["detailQueryFailed"] = True
            entry["checksNotQueried"] = True
            return entry
    entry["checks"] = rollup(detail.get("statusCheckRollup"))
    for field in ("title", "state", "mergedAt", "headRefName", "url"):
        if detail.get(field) is not None:
            entry[field] = detail[field]
    if isinstance(detail.get("mergeCommit"), dict):
        entry["mergeCommit"] = detail["mergeCommit"].get("oid")
    elif detail.get("mergeCommit"):
        entry["mergeCommit"] = detail["mergeCommit"]
    same_repo = bool(repo) and bool(detail_repo) and detail_repo.lower() == repo.lower()
    entry["closesIssue"] = same_repo and any(
        _closing_reference_matches(ref, repo, issue_number)
        for ref in detail.get("closingIssuesReferences") or [] if isinstance(ref, dict))
    return entry


def _detail_attempted(entry: dict) -> bool:
    """明细查询是否真的发起过；预算按实际发起的查询计数（内嵌明细的条目不占预算）。"""
    return bool(entry.get("detailQueried"))


def linked_pull_requests(repo: str, number: int) -> tuple[list[dict], dict]:
    """双路检索：issue 时间线（cross-referenced / connected）+ PR 标题含编号。

    返回 (entries, flags)；flags 记录降级与截断，机器消费者据此判断结果是否完整。
    """
    owner, _, name = repo.partition("/")
    flags = {"timelineQueryFailed": False, "timelineTruncated": False, "truncated": False,
             "titleSearchOnly": False, "detailTruncated": False}
    timeline: dict[tuple[str, int], dict] = {}
    try:
        data = load_gh([
            "api", "graphql", "-f", f"query={LINKED_PR_QUERY}",
            "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}",
        ])
        nodes = data["data"]["repository"]["issue"]["timelineItems"]["nodes"]
        flags["truncated"] = len(nodes) >= TIMELINE_LIMIT
        flags["timelineTruncated"] = len(nodes) >= TIMELINE_LIMIT
        for node in nodes:
            if not isinstance(node, dict):
                continue
            subject = node.get("source") or node.get("subject") or {}
            if isinstance(subject, dict) and subject.get("number"):
                key = ((subject.get("repository") or {}).get("nameWithOwner") or repo, subject["number"])
                timeline[key] = subject
    except (StatusError, KeyError, TypeError, AttributeError) as exc:
        timeline.clear()  # 半成品不得冒充时间线结果，否则降级标记与数据自相矛盾
        flags["truncated"] = False  # 时间线数据已丢弃，截断标记不再成立（pr list 仍可再次置真）
        flags["timelineTruncated"] = False
        flags["timelineQueryFailed"] = True
        print(f"warning: timeline query failed ({scrub(str(exc))}); falling back to title search only",
              file=sys.stderr)
    rows = load_gh([
        "pr", "list", "--state", "all", "--limit", str(SEARCH_LIMIT),
        "--search", f"{number} in:title",
        "--json", "number,title,state,mergedAt,mergeCommit,headRefName,url",
    ], repo)
    if len(rows) >= SEARCH_LIMIT:
        flags["truncated"] = True
    entries = []
    # 明细预算优先给已合并且最新的 PR：时间线按最旧在前返回，预算耗尽时不能把权威结论所在的那条跳过。
    prioritized = sorted(timeline.values(),
                         key=lambda raw: (raw.get("state") == "MERGED", raw.get("mergedAt") or ""),
                         reverse=True)
    detail_queries = 0
    for raw in prioritized:
        entries.append(pull_request_entry(raw, repo, "timeline", number,
                                          allow_detail=detail_queries < DETAIL_LIMIT))
        detail_queries += 1 if _detail_attempted(entries[-1]) else 0
    seen = {(key[0].lower(), key[1]) for key in timeline}
    for raw in rows:
        if (repo.lower(), raw["number"]) not in seen:
            entries.append(pull_request_entry(raw, repo, "titleSearch", number,
                                               allow_detail=detail_queries < DETAIL_LIMIT))
            detail_queries += 1 if _detail_attempted(entries[-1]) else 0
    flags["detailTruncated"] = any(entry["detailSkipped"] or entry["detailQueryFailed"] for entry in entries)
    flags["titleSearchOnly"] = bool(entries) and not any(entry["source"] == "timeline" for entry in entries)
    return sorted(entries, key=lambda entry: (entry["repository"] or "", entry["number"])), flags


def verify_closing_reference(repo: str, pr_number: int, issue_number: int) -> bool | None:
    """用 GraphQL 核实该 PR 的关闭引用确实指向本仓的该 issue。

    `gh pr view --json closingIssuesReferences` 只导出 id/number/url，不含仓库，
    因此跨仓同号 issue 必须走 GraphQL 判定；查询失败或引用被分页截断时返回 None（无法判定）。
    """
    owner, _, name = repo.partition("/")
    try:
        data = load_gh([
            "api", "graphql", "-f", f"query={CLOSING_QUERY}",
            "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={pr_number}",
        ])
        references = data["data"]["repository"]["pullRequest"]["closingIssuesReferences"]
        nodes = references["nodes"]
        truncated = (references.get("pageInfo") or {}).get("hasNextPage") is True
    except (StatusError, KeyError, TypeError, AttributeError) as exc:
        print(f"warning: closing-reference verification failed for {repo}#{pr_number}: {scrub(str(exc))}",
              file=sys.stderr)
        return None
    if not isinstance(nodes, list):
        return None  # 列表缺失属于无法判定，不得断言"未关闭"
    unknown = False
    for node in nodes:
        if not isinstance(node, dict):
            unknown = True  # null 节点无法判定，不得据此断言「未关闭」
            continue
        if node.get("number") != issue_number:
            continue
        reference_repo = (node.get("repository") or {}).get("nameWithOwner")
        if not isinstance(reference_repo, str) or not reference_repo:
            unknown = True  # 编号命中但仓库未知：无法判定，不得断言「未关闭」
            continue
        if reference_repo.lower() == repo.lower():
            return True
    return None if truncated or unknown else False


def _url_is_pull_request(url) -> bool:
    """按 URL 的路径段判定（owner/repo 恰好叫 pull 时也不会误判）。"""
    if not isinstance(url, str):
        return False
    match = URL_TARGET.match(url)
    return bool(match) and match["kind"] == "pull"


def _probe_is_pull_request(repo: str, number: int) -> bool:
    """用 REST 探针区分 issue / PR，不依赖 gh 的英文报错文案。

    `repos/{repo}/issues/{number}` 对 issue 与 PR 都返回 200，只有 PR 带 `pull_request` 字段。
    """
    payload = load_gh(["api", f"repos/{repo}/issues/{number}"])
    if not isinstance(payload, dict):
        raise StatusError(f"unexpected gh payload for repos/{repo}/issues/{number}")
    return "pull_request" in payload


def _closing_reference(ref) -> dict:
    """`gh pr view` 的关闭引用只带 id/number/url；仓库从 url 推导，避免他仓同号 issue 被读成本仓。"""
    reference = ref if isinstance(ref, dict) else {}
    url = reference.get("url")
    repository = None
    if isinstance(url, str):
        match = URL_TARGET.match(url)
        if match:
            repository = f"{match['owner']}/{match['repo']}"
    return {"number": reference.get("number"), "url": url, "repository": repository}


def build_report(kind: str, number: int, repo: str) -> dict:
    issue = None
    if kind == "auto":
        try:
            issue = load_gh(["issue", "view", str(number), "--json", ISSUE_FIELDS], repo)
        except StatusError as exc:
            # 鉴权/限流/超时不是「这是 PR」的信号：只有 REST 探针确认是 PR 才改走 PR 分支。
            try:
                is_pull_request = _probe_is_pull_request(repo, number)
            except StatusError as probe_exc:
                raise StatusError(f"{exc}; PR probe also failed: {probe_exc}") from probe_exc
            if not is_pull_request:
                raise
            kind = "pr"
        else:
            # gh 的 issue view 对 PR 也会成功返回（url 指向 /pull/），此时必须按 PR 分支读取。
            if _url_is_pull_request(issue.get("url") if isinstance(issue, dict) else None):
                kind = "pr"
                issue = None
            else:
                kind = "issue"
    if kind == "issue":
        if issue is None:
            issue = load_gh(["issue", "view", str(number), "--json", ISSUE_FIELDS], repo)
        if _url_is_pull_request(issue.get("url") if isinstance(issue, dict) else None):
            # gh 的 issue view 对 PR 也会成功返回；显式要求 issue 时不得输出一份"PR 当 issue"的报告。
            raise StatusError(f"#{number} is a pull request, not an issue (use `pr {number}`)")
        pulls, flags = linked_pull_requests(repo, number)
        # 权威性只取决于 GraphQL 复核「确实关闭本仓该 issue」，与发现来源、条目级 closesIssue 标记无关：
        # 明细查询失败或被预算跳过时，条目级标记不可用，但 GraphQL 仍能独立判定。
        candidates = [entry for entry in pulls
                      if (entry["repository"] or "").lower() == repo.lower()
                      and entry["state"] == "MERGED" and entry["mergeCommit"]]
        candidates.sort(key=lambda entry: entry["mergedAt"] or "", reverse=True)
        latest = None
        verification_uncertain = False
        verification_truncated = len(candidates) > VERIFY_LIMIT
        for candidate in candidates[:VERIFY_LIMIT]:  # 复核预算：避免上百次串行 GraphQL 拖死查询
            if budget_exceeded():
                verification_uncertain = True  # 总预算耗尽：剩余候选无法核实，直接停止
                break
            verdict = verify_closing_reference(repo, candidate["number"], number)
            if verdict is True:
                latest = candidate
                break
            if verdict is None:
                verification_uncertain = True
        if verification_truncated and latest is None:
            verification_uncertain = True  # 预算内没核实出结果：不能断言"没有关闭 PR"
        # 发现阶段本身降级（时间线失败/截断，或标题检索被 SEARCH_LIMIT 截断）时，
        # "没找到关闭 PR"同样只是未知。
        discovery_degraded = bool(flags["timelineQueryFailed"] or flags["timelineTruncated"]
                                  or flags["truncated"])
        comments = issue.get("comments")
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
            "mergedAt": latest["mergedAt"] if latest else None,
            "closingIssues": [],
            "mergeCommit": latest["mergeCommit"] if latest else None,
            "checks": latest["checks"] if latest else None,
            "checksUnknown": latest is None or latest["checksNotQueried"],
            # 顶层字段未知（没有可核实的关闭引用，或发现/复核阶段降级）时为 true。
            "closingReferenceUnverified": latest is None and (verification_uncertain or discovery_degraded),
            # 存在更新的、未能核实的关闭候选：已给出的 mergeCommit/checks 可能不是最新的。
            "newerCandidateUnverified": latest is not None and verification_uncertain,
            # 候选按最新在前排序、命中即停：已核实到结果时，超出预算的候选只会更旧，不影响结论。
            "verificationTruncated": verification_truncated and latest is None,
            "lastComment": last_comment(comments),
            "commentsTruncated": len(comments or []) >= COMMENTS_LIMIT,
            **flags,
        }
    pull = load_gh(["pr", "view", str(number), "--json", PR_FIELDS], repo)
    entry = pull_request_entry(pull, repo, "timeline", None)
    comments = pull.get("comments")
    return {
        "kind": "pr",
        "repo": repo,
        "number": entry["number"],
        "title": entry["title"],
        "state": entry["state"],
        "closedAt": pull.get("closedAt"),
        "mergedAt": entry["mergedAt"],
        "labels": [label["name"] for label in pull.get("labels") or []],
        "url": entry["url"],
        "linkedPullRequests": [],
        "closingIssues": [_closing_reference(ref) for ref in pull.get("closingIssuesReferences") or []],
        "mergeCommit": entry["mergeCommit"],
        "checks": entry["checks"],
        "checksUnknown": entry["checksNotQueried"],
        "lastComment": last_comment(comments),
        "commentsTruncated": len(comments or []) >= COMMENTS_LIMIT,
        "timelineQueryFailed": False,
        "timelineTruncated": False,
        "truncated": False,
        "titleSearchOnly": False,
        "detailTruncated": entry["detailSkipped"] or entry["detailQueryFailed"],
        "closingReferenceUnverified": False,
        "newerCandidateUnverified": False,
        "verificationTruncated": False,
    }


def scrub(text) -> str:
    """远端可控字符串（标题/分支/标签/检查名）一律去控制字符与换行，避免 ANSI 注入伪造报告行。"""
    return CONTROL.sub("", str(text if text is not None else "")).replace("\n", " ")


def scrub_payload(value):
    """递归清洗：--json 与文本输出必须遵守同一套控制字符策略（json.dumps 只转义 <0x20）。"""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, list):
        return [scrub_payload(item) for item in value]
    if isinstance(value, dict):
        return {key: scrub_payload(item) for key, item in value.items()}
    return value


def format_checks(checks: dict | None) -> str:
    if not checks:
        return "checks: none"
    line = (f"checks: {checks['passed']} passed, {checks['failed']} failed, "
            f"{checks['skipped']} skipped, {checks['pending']} pending (total {checks['total']})")
    if checks.get("unknown"):
        line += f"\n    unknown (unreadable check nodes): {checks['unknown']}"
    if checks["failedNames"]:
        line += f"\n    failed: {', '.join(scrub(name) for name in checks['failedNames'])}"
    return line


def render(report: dict) -> str:
    lines = [f"{report['kind']} #{report['number']} [{scrub(report['state'])}] {scrub(report['repo'])}",
             f"title: {scrub(report['title'])}",
             f"url: {scrub(report['url'])}"]
    if report["kind"] == "issue":
        lines.append(f"closedAt: {report['closedAt'] or '-'}")
        lines.append(f"mergedAt: {report.get('mergedAt') or '-'}")
        lines.append(f"labels: {', '.join(scrub(label) for label in report['labels']) or '-'}")
    else:
        lines.append(f"mergedAt: {report['mergedAt'] or '-'}")
        refs = report.get("closingIssues") or []
        rendered = ", ".join(
            f"#{ref['number']}" + (f" ({scrub(ref['repository'])})" if ref.get("repository") else "")
            for ref in refs) or "-"
        lines.append(f"closingIssues: {rendered}")
    lines.append(f"mergeCommit: {scrub(report['mergeCommit']) if report['mergeCommit'] else '-'}")
    if report.get("checksUnknown"):
        reason = ("not queried for the verified closing pull request" if report.get("mergeCommit")
                  else "no verified closing pull request")
        lines.append(f"checks: unknown ({reason})")
    else:
        lines.append(format_checks(report["checks"]))
    pulls = report["linkedPullRequests"]
    if report["kind"] == "issue":
        lines.append(f"linked PRs: {len(pulls)}")
        for entry in pulls:
            flags = [entry["source"]]
            if entry["closesIssue"]:
                flags.append("closes-this-issue")
            if entry["detailQueryFailed"]:
                flags.append("detail-query-failed")
            if entry["detailSkipped"]:
                flags.append("detail-skipped")
            lines.append(f"  #{entry['number']} [{scrub(entry['state'])}] {scrub(entry['title'])}  ({', '.join(flags)})")
            lines.append(f"    repo={scrub(entry['repository'])} branch={scrub(entry['headRefName'])} "
                         f"mergedAt={entry['mergedAt'] or '-'} "
                         f"mergeCommit={scrub(entry['mergeCommit']) if entry['mergeCommit'] else '-'}")
            lines.append(f"    {format_checks(entry['checks']) if not entry.get('checksNotQueried') else 'checks: not queried'}")
    if report.get("timelineQueryFailed"):
        lines.append("warning: timeline query failed; linked PRs come from title search only")
    if report.get("titleSearchOnly"):
        lines.append("warning: no timeline link found; linked PRs are title-search guesses")
    if report.get("truncated"):
        lines.append("warning: result truncated at the retrieval limit; treat linked PR set as incomplete")
    if report.get("detailTruncated"):
        lines.append("warning: some PR details were skipped or failed; mergeCommit/checks may be unknown, not absent")
    if report.get("commentsTruncated"):
        lines.append(f"warning: comments truncated at {COMMENTS_LIMIT}; last comment may be stale")
    if report.get("closingReferenceUnverified"):
        lines.append("warning: closing-reference verification failed; mergeCommit/checks are unknown, not absent")
    if report.get("newerCandidateUnverified"):
        lines.append("warning: a newer merged closing PR could not be verified; mergeCommit/checks may be stale")
    if report.get("verificationTruncated"):
        lines.append(f"warning: closing-reference verification capped at {VERIFY_LIMIT} candidates; result may be incomplete")
    comment = report["lastComment"]
    if comment:
        lines.append(f"last comment: {scrub(comment['createdAt'])} by {scrub(comment['author'])} "
                     f"({comment['bodyLength']} chars)")
        lines.append(f"  {scrub(comment['url'])}")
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
    start_budget()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # 非 UTF-8 输出流（本地代码页重定向、PYTHONIOENCODING=ascii）下打印中文会抛 UnicodeEncodeError
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        kind, number, url_repo = parse_target(" ".join(args.target))
        if args.repo and url_repo and args.repo.lower() != url_repo.lower():
            raise StatusError(f"--repo {args.repo!r} conflicts with URL repository {url_repo!r}")
        repo = args.repo or url_repo or detect_repo()
        owner_part, slash, name_part = repo.partition("/")
        if not slash or not owner_part or not name_part or "/" in name_part:
            raise StatusError(f"invalid repository {repo!r}; expected owner/name")
        report = build_report(kind, number, repo)
    except StatusError as exc:
        print(f"status query failed: {scrub(str(exc))[:200]}", file=sys.stderr)
        return EXIT_ERROR
    except (KeyError, TypeError, AttributeError) as exc:  # gh 返回了形状不对的 payload
        print(scrub(f"status query failed: unexpected gh payload shape: {exc!r}")[:200], file=sys.stderr)
        return EXIT_ERROR
    try:
        print(json.dumps(scrub_payload(report), ensure_ascii=False, indent=2) if args.json
              else render(report))
    except BrokenPipeError:  # 管道被 head 之类提前关闭：不算查询失败
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())  # 防止解释器退出时再次 flush 失败（exit 120）
            os.close(devnull)
        except (OSError, ValueError):
            pass  # stdout 无真实 fd（进程内重定向）时放弃恢复，仍按成功返回
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
