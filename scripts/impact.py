#!/usr/bin/env python3
"""反向影响面查询：给定路径，输出**最低必读集**（#1061 Phase 1）。

定位与边界（写死，避免被当成权威）：

- ``required_ci_jobs`` 复用 `scripts/verify.py` 的既有 CI 策略（`ci_gate.plan_changes` + any 语义），
  **不另建测试路由权威**；与 `verify.py plan` 的差别只是输入从 git diff 换成显式路径。
- 必读规则从入口指南里**实际发出**的 `business-constraints.md#rule-*` 链接机械导出，
  不做语义推断；根指南的「跨域不变量摘要」对所有路径都必读。
- 本地测试只是按命名约定给出的**候选**，命中为空不等于没有测试，命中也不等于必须跑。
- 路由来自根 AGENTS.md §2 的机器可解析表（表头 `任务 | 路径前缀 | 默认加载 | 验证入口`）：
  缺表、表头不符或行列数不符即报错退出，不猜；写 `—` 的行由任务而非路径触发、不参与路径推导。
  单元格里的条件性加读机器无法区分，按防漏读优先一并列出（可能多列），取舍见 `limitations`。

用法：`python scripts/impact.py [--json] PATH [PATH ...]`
"""

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path[:0] = [str(SCRIPTS)]

import ci_gate  # noqa: E402
import verify  # noqa: E402


def _load_context_docs():
    spec = importlib.util.spec_from_file_location("check_context_docs", SCRIPTS / "check_context_docs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DOCS = _load_context_docs()

ROOT_GUIDE = "AGENTS.md"
ROUTING_HEADING = "## 2. 按任务加载"
ROUTING_COLUMNS = ("任务", "路径前缀", "默认加载", "验证入口")
NO_PREFIX = {"—", "-", "–", ""}
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")
TEST_PATTERNS = {
    "backend/": ("backend/tests/**/test_{stem}*.py", "backend/tests/**/{stem}*.py"),
    "ir-cli/": ("ir-cli/tests/**/test_{stem}*.py", "ir-cli/tests/**/{stem}*.py"),
    "scripts/": ("scripts/tests/**/test_{stem}*.py", "scripts/tests/**/{stem}*.py"),
    "frontend/": ("frontend/src/**/{stem}.test.ts", "frontend/src/**/{stem}.test.tsx",
                  "frontend/e2e/**/{stem}*.spec.ts"),
}


def normalize(root: Path, raw: str) -> str:
    path = raw.strip().replace("\\", "/")
    if not path:
        raise ValueError("空路径")
    if path.startswith("/") or urlsplit(path).scheme:
        raise ValueError(f"请给仓库相对路径：{raw}")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"路径逃出仓库：{raw}")
    return resolved.relative_to(root).as_posix()


def parse_prefixes(cell: str) -> list[str]:
    prefixes = []
    for raw in cell.split(","):
        token = raw.strip().strip("`").strip()
        if token in NO_PREFIX:
            continue
        prefixes.append(token)
    return prefixes


def routing_entries(root: Path) -> list[dict]:
    """解析根 AGENTS.md §2 的任务路由表（机器接口；缺表或表头不符即报错，不猜）。"""
    text = (root / ROOT_GUIDE).read_text(encoding="utf-8")
    start = text.find(ROUTING_HEADING)
    if start == -1:
        raise ValueError(f"{ROOT_GUIDE} 找不到 {ROUTING_HEADING}")
    rest = text[start + len(ROUTING_HEADING):]
    end = rest.find("\n## ")
    section = rest if end == -1 else rest[:end]
    rows = []
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            rows.append(stripped)
        elif rows:
            break  # 只取第一张表：§2 后面还有「高频实现与测试入口」等其它表
    if len(rows) < 3:
        raise ValueError(f"{ROOT_GUIDE} §2 任务路由表缺失或不足 3 行（表头 + 分隔 + 至少一行）")
    header = tuple(cell.strip() for cell in rows[0].strip("|").split("|"))
    if header != ROUTING_COLUMNS:
        raise ValueError(f"{ROOT_GUIDE} §2 路由表表头应为 {list(ROUTING_COLUMNS)}，实际 {list(header)}")
    entries = []
    for row in rows[2:]:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if len(cells) != len(ROUTING_COLUMNS):
            raise ValueError(f"路由表行列数不符：{row}")
        task, prefixes, load, verification = cells
        entries.append({
            "task": task,
            "prefixes": parse_prefixes(prefixes),
            "load": load,
            "verification": verification,
        })
    return entries


def matched_entries(entries: list[dict], paths: list[str]) -> list[dict]:
    matched = []
    for entry in entries:
        hits = [
            prefix for prefix in entry["prefixes"]
            if any(path.startswith(prefix) if prefix.endswith("/") else path == prefix for path in paths)
        ]
        if hits:
            matched.append({**entry, "matched_prefixes": hits})
    return matched


def cell_documents(root: Path, cell: str) -> list[str]:
    documents = []
    for target in LINK.findall(cell):
        url = urlsplit(target)
        if url.scheme or not url.path:
            continue
        resolved = (root / unquote(url.path)).resolve()
        if not resolved.is_relative_to(root) or not resolved.is_file():
            continue
        relative = resolved.relative_to(root).as_posix()
        if relative not in documents:
            documents.append(relative)
    return documents


def entry_guides(root: Path, matched: list[dict]) -> list[str]:
    """根指南常驻 + 命中行「默认加载」与「验证入口」两格里链接到的各模块 AGENTS.md。

    两格都取：有的行把指南写在验证入口里（例如「前端视觉」行的目检入口指向前端指南），
    只看默认加载会漏掉它——而那正是本工具要防的漏读。
    """
    guides = {ROOT_GUIDE}
    for entry in matched:
        for cell in (entry["load"], entry["verification"]):
            for document in cell_documents(root, cell):
                if document.endswith("AGENTS.md"):
                    guides.add(document)
    return sorted(guides)


def rule_links(root: Path, guide: str):
    """该指南实际链接到的 rule-*（机械导出，不做语义推断）。"""
    path = root / guide
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    rules = []
    for match in DOCS.LINK.finditer(text):
        url = urlsplit(match[1].strip("<>"))
        if url.scheme or not url.path:
            continue
        target = ((root / guide).parent / unquote(url.path)).resolve()
        if not target.is_relative_to(root) or target.relative_to(root).as_posix() != DOCS.BUSINESS_DOC:
            continue
        fragment = unquote(url.fragment)
        if fragment.startswith(DOCS.RULE_PREFIX):
            rules.append({
                "rule": fragment,
                "link": f"{DOCS.BUSINESS_DOC}#{fragment}",
                "from": guide,
                "line": text.count("\n", 0, match.start()) + 1,
            })
    return rules


def document_references(root: Path, paths):
    """受管文档里出现该路径的位置（精确字符串匹配，不含语义判断）。"""
    found = []
    for name in DOCS.MANAGED_DOCS:
        path = root / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for target in paths:
            start = text.find(target)
            while start != -1:
                found.append({"doc": name, "path": target, "line": text.count("\n", 0, start) + 1})
                start = text.find(target, start + len(target))
    return sorted(found, key=lambda item: (item["doc"], item["line"], item["path"]))


def test_candidates(root: Path, path: str):
    stem = Path(path).stem
    patterns = []
    for prefix, group in TEST_PATTERNS.items():
        if path.startswith(prefix):
            patterns = [pattern.format(stem=stem) for pattern in group]
            break
    hits = []
    for pattern in patterns:
        for hit in sorted(root.glob(pattern)):
            relative = hit.relative_to(root).as_posix()
            if relative != path and relative not in hits:
                hits.append(relative)
    return [{"path": hit, "reason": "命名约定候选，非权威"} for hit in hits]


def impact(root: Path, paths):
    policy = ci_gate.validate_policy(ci_gate.read_json((root / "scripts/ci_policy.json").read_text(encoding="utf-8")))
    controls = any(ci_gate.is_control(path) for path in paths)
    reasons = ci_gate.plan_changes(policy, paths, "pull_request", control_changed=controls)
    matched = matched_entries(routing_entries(root), paths)
    guides = entry_guides(root, matched)
    rules = {}
    for guide in guides:
        for entry in rule_links(root, guide):
            rules.setdefault(entry["rule"], entry)
    candidates = []
    seen = set()
    for path in paths:
        for candidate in test_candidates(root, path):
            if candidate["path"] not in seen:
                seen.add(candidate["path"])
                candidates.append(candidate)
    return {
        "kind": "impact",
        "paths": paths,
        "unknown_paths": [path for path in paths if not (root / path).exists()],
        "scopes": {key: value for key, value in reasons.items() if value},
        "required_ci_jobs": verify.required_jobs(policy, reasons),
        "must_read": {
            "routing": [
                {
                    "task": entry["task"],
                    "matched_prefixes": entry["matched_prefixes"],
                    "documents": cell_documents(root, entry["load"]),
                    "verification": cell_documents(root, entry["verification"]),
                }
                for entry in matched
            ],
            "entry_guides": guides,
            "rules": [rules[key] for key in sorted(rules)],
            "documents": document_references(root, paths),
        },
        "local_test_candidates": candidates,
        "limitations": (
            "最低必读集，不是完整影响面：CI 策略复用 verify.py；路由来自根 AGENTS.md §2 的机器可解析表，"
            "写 `—` 的行由任务而非路径触发、不参与推导；单元格里的条件性加读（如「改 E2E 才加读」）机器无法区分，"
            "按防漏读优先一并列出，可能多列；规则与文档引用为机械导出，"
            "本地测试仅为命名约定候选；根指南的跨域不变量对所有路径都必读，故规则集合可能接近全集；"
            "漏读与语义覆盖仍须评审与人工判断。"
        ),
    }


def render(report: dict) -> str:
    lines = [f"paths: {', '.join(report['paths'])}"]
    if report["unknown_paths"]:
        lines.append(f"unknown paths (仓库里不存在，仍按前缀映射): {', '.join(report['unknown_paths'])}")
    lines.append(f"required CI jobs: {', '.join(report['required_ci_jobs']) or '-'}")
    routing = report["must_read"]["routing"]
    lines.append(f"routing rows matched ({len(routing)}):")
    for entry in routing:
        lines.append(f"  {entry['task']}  ← {', '.join(entry['matched_prefixes'])}")
        lines.append(f"    read: {', '.join(entry['documents']) or '-'}")
        lines.append(f"    verify: {', '.join(entry['verification']) or '-'}")
    lines.append(f"entry guides: {', '.join(report['must_read']['entry_guides'])}")
    rules = report["must_read"]["rules"]
    lines.append(f"must-read rules ({len(rules)}):")
    for entry in rules:
        lines.append(f"  {entry['link']}  ← {entry['from']}:{entry['line']}")
    documents = report["must_read"]["documents"]
    lines.append(f"document references ({len(documents)}):")
    for entry in documents:
        lines.append(f"  {entry['doc']}:{entry['line']}  ({entry['path']})")
    candidates = report["local_test_candidates"]
    lines.append(f"local test candidates ({len(candidates)}):")
    for entry in candidates:
        lines.append(f"  {entry['path']}  ({entry['reason']})")
    lines.append(report["limitations"])
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="输出给定路径的最低必读集与既有 CI 策略命中")
    parser.add_argument("paths", nargs="+", metavar="PATH", help="仓库相对路径")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--root", default=str(ROOT), help="仓库根目录")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        paths = [normalize(root, raw) for raw in args.paths]
        report = impact(root, paths)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"impact failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
