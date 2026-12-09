#!/usr/bin/env python3
"""反向影响面查询：给定路径，输出**最低必读集**（#1061 Phase 1）。

定位与边界（写死，避免被当成权威）：

- ``required_ci_jobs`` 复用 `scripts/verify.py` 的既有 CI 策略（`ci_gate.plan_changes` + any 语义），
  **不另建测试路由权威**；与 `verify.py plan` 的差别只是输入从 git diff 换成显式路径。
- 必读规则从入口指南里**实际发出**的 `business-constraints.md#rule-*` 链接机械导出，
  不做语义推断；根指南的「跨域不变量摘要」对所有路径都必读。
- 本地测试只是按命名约定给出的**候选**，命中为空不等于没有测试，命中也不等于必须跑。
- 根 AGENTS.md §2 的任务路由表尚未机器可解析（Phase 2 才改），因此本工具只能给最低必读集，
  漏读仍须由评审与人工判断兜底。

用法：`python scripts/impact.py [--json] PATH [PATH ...]`
"""

import argparse
import importlib.util
import json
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

GUIDE_BY_PREFIX = (
    ("frontend/e2e/", "frontend/e2e/AGENTS.md"),
    ("backend/", "backend/AGENTS.md"),
    ("frontend/", "frontend/AGENTS.md"),
    ("ir-cli/", "ir-cli/AGENTS.md"),
)
ROOT_GUIDE = "AGENTS.md"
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


def entry_guides(paths):
    guides = {ROOT_GUIDE}
    for path in paths:
        # 不 break：前缀可能层层包含（frontend/e2e/ 同时命中 frontend/），只取首个命中会漏掉
        # 前端指南；根 AGENTS.md §2 要求改 E2E 时前端指南与 E2E 指南两份都读。
        for prefix, guide in GUIDE_BY_PREFIX:
            if path.startswith(prefix):
                guides.add(guide)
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
    guides = entry_guides(paths)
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
            "entry_guides": guides,
            "rules": [rules[key] for key in sorted(rules)],
            "documents": document_references(root, paths),
        },
        "local_test_candidates": candidates,
        "limitations": (
            "最低必读集，不是完整影响面：CI 策略复用 verify.py，规则与文档引用为机械导出，"
            "本地测试仅为命名约定候选；根指南的跨域不变量对所有路径都必读，故规则集合可能接近全集；"
            "漏读与语义覆盖仍须评审与人工判断。"
        ),
    }


def render(report: dict) -> str:
    lines = [f"paths: {', '.join(report['paths'])}"]
    if report["unknown_paths"]:
        lines.append(f"unknown paths (仓库里不存在，仍按前缀映射): {', '.join(report['unknown_paths'])}")
    lines.append(f"required CI jobs: {', '.join(report['required_ci_jobs']) or '-'}")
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
