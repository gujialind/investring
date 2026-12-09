"""Check the bounded AI documentation entry points, not all repository Markdown."""

import re
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
MANAGED_DOCS = (
    "AGENTS.md",
    "CLAUDE.md",
    "backend/AGENTS.md",
    "frontend/AGENTS.md",
    "frontend/e2e/AGENTS.md",
    "ir-cli/AGENTS.md",
    "docs/reference/documentation.md",
    "docs/reference/business-constraints.md",
    "docs/reference/logging.md",
    "docs/reference/code-review.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    "docs/runbooks/493-model-cutover.md",
    "docs/reference/versioning.md",
    "docs/design/visual-spec.md",
    "docs/reference/frontend-component-contracts.md",
    "docs/runbooks/deploy-rollback.md",
)
SOURCE_REFERENCES = (
    "backend/app/services/snapshot_service.py",
    "backend/app/services/trade_service.py",
    "backend/tests/unit/test_error_codes_doc_sync.py",
    "backend/tests/seed_base.py",
    "backend/tests/integration/test_audit_log.py",
    "frontend/src/lib/tradePairs.ts",
    "frontend/src/lib/tradePairs.test.ts",
    "frontend/e2e/datepicker-in-dialog.spec.ts",
)
BUSINESS_DOC = "docs/reference/business-constraints.md"
# 规则可达性的扫描对象是 business-constraints.md 里的**显式 rule-* ID**（<a id="rule-x"></a>），
# 不是普通标题：标题会被重命名，ID 才是稳定机器接口（#1061 Phase 1 / #1039 第三项）。
RULE_PREFIX = "rule-"
# 入口指南：可达性只看这些文档发出的链接。根指南不要求逐条枚举每条规则，只要求链接到
# business-constraints.md 本身；每条 rule-* 至少要有一份入口指南链接到它。
ENTRY_GUIDES = ("AGENTS.md", "backend/AGENTS.md", "frontend/AGENTS.md", "ir-cli/AGENTS.md")
REQUIRED_REFERENCES = {
    "AGENTS.md": {
        "backend/AGENTS.md", "frontend/AGENTS.md", "ir-cli/AGENTS.md",
        "ir-cli/CLI_MANUAL.md", "docs/reference/documentation.md",
        "docs/reference/logging.md", "docs/reference/code-review.md",
        "docs/reference/versioning.md", "docs/design/visual-spec.md",
    },
    "CLAUDE.md": {"AGENTS.md"},
    "backend/AGENTS.md": {BUSINESS_DOC, "docs/reference/documentation.md",
                           "docs/reference/logging.md#logging-audit"},
    "frontend/AGENTS.md": {BUSINESS_DOC, "docs/reference/documentation.md",
                            "docs/design/visual-spec.md",
                            "docs/reference/frontend-component-contracts.md"},
    "ir-cli/AGENTS.md": {BUSINESS_DOC, "docs/reference/documentation.md",
                          "ir-cli/CLI_MANUAL.md"},
}
LINK = re.compile(r"!?\[[^\]\n]*\]\((<[^>\n]+>|[^\s()]+)(?:\s+\"[^\"\n]*\")?\)")
REFERENCE = re.compile(r"^\s*\[[^\]\n]+\]:\s*(<[^>\n]+>|\S+)", re.MULTILINE)
INCLUDE = re.compile(r"^@(AGENTS\.md)\s*$", re.MULTILINE)
EXPLICIT_ID = re.compile(r"<a\s+id=[\"']([^\"']+)[\"']\s*></a>")
LEGACY_ROOT = re.compile(
    r"(?:根(?:指南|文档)?\s*(?:`?AGENTS\.md`?)?|(?<![\w/])`?AGENTS\.md`?)"
    r"\s*(?:§\s*2(?:\.\d+)*|[「\"](?:核心领域模型|平台与现金账本|快照)[」\"])"
)
# 散文章节引用（§N.M）不是链接，链接检查看不见它，故单列一类：必须解析到真实编号标题。
SECTION = re.compile(r"§\s*(\d+(?:\.\d+)*)")
SECTION_PATH = re.compile(r"`?((?:[\w.-]+/)+[\w.-]+|[\w.-]+\.md)`?")
SECTION_CLAUSE = re.compile(r"[^\n。；;！？]+")
SECTION_HEADING_LINE = re.compile(r"^[ \t]{0,3}#{1,6}\s", re.MULTILINE)
NUMBERED_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}\s+(\d+(?:\.\d+)*)(?!\.?\d)", re.MULTILINE)
# 只有紧跟在编号后的显式标记才豁免该引用本身（#1037）。issue 号、色值与普通历史词不再整句豁免：
# 前置扫描会把同一小句里的现行引用一并放过，而本仓几乎每句都带 issue 号。
HISTORICAL_MARKER = re.compile(r"\s*（已过时）")


def without_fences(text: str) -> str:
    lines = []
    fence = ""
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker and not fence:
            fence = marker[1]
            lines.append("\n")
        elif fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = ""
            lines.append("\n")
        else:
            lines.append(line)
    return "".join(lines)


def anchors(text: str) -> set[str]:
    text = without_fences(text)
    result = set(EXPLICIT_ID.findall(text))
    counts = Counter()
    for heading in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", text, re.MULTILINE):
        title = re.sub(r"<[^>]+>", "", heading[1])
        slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
        index = counts[slug]
        counts[slug] += 1
        result.add(f"{slug}-{index}" if index else slug)
    return result


def section_numbers(text: str) -> set[str]:
    return set(NUMBERED_HEADING.findall(without_fences(text)))


def section_target(root: Path, name: str, raw: str) -> Path | None:
    """解析小句里的 Markdown 路径提示（先相对当前文件目录，再回落仓库根，允许 `.md` 补全）。

    解析不到 Markdown 文件返回 None：无提示或非文档路径（如 `.ts`）由调用方回落到本文，
    只有显式写成 `.md` 却不存在时才是缺陷。
    """
    base = (root / name).parent
    for candidate in (raw, f"{raw}.md"):
        for parent in (base, root):
            target = (parent / candidate).resolve()
            if target.is_relative_to(root) and target.is_file() and target.suffix == ".md":
                return target
    return None


def check(root: Path = REPO_ROOT) -> list[str]:
    root = root.resolve()
    errors = []
    texts = {}
    rule_locations = {}
    target_anchors = {}
    target_explicit_ids = {}
    section_index = {}
    links = {}
    for name in (*MANAGED_DOCS, *SOURCE_REFERENCES):
        path = root / name
        if not path.is_file():
            errors.append(f"{name}:1: missing managed file")
            continue
        text = path.read_text(encoding="utf-8")
        texts[name] = without_fences(text) if name in MANAGED_DOCS else text

    for name, text in texts.items():
        def report(offset: int, reason: str) -> None:
            line = text.count("\n", 0, offset) + 1
            errors.append(f"{name}:{line}: {reason}")

        for match in LEGACY_ROOT.finditer(text):
            report(match.start(), f"legacy root domain reference: {match[0]}")
        if name in MANAGED_DOCS:
            for match in EXPLICIT_ID.finditer(text):
                anchor = match[1]
                if anchor.startswith("rule-"):
                    if anchor in rule_locations:
                        report(match.start(), f"duplicate ID {anchor}; first in {rule_locations[anchor]}")
                    else:
                        rule_locations[anchor] = name

            line_starts = [0] + [i + 1 for i, char in enumerate(text) if char == "\n"]
            heading_lines = {match.start() for match in SECTION_HEADING_LINE.finditer(text)}
            for clause in SECTION_CLAUSE.finditer(text):
                body = clause[0]
                hints = [(hit.start(), hit[1]) for hit in SECTION_PATH.finditer(body)]
                for match in SECTION.finditer(body):
                    offset = clause.start() + match.start()
                    if line_starts[bisect_right(line_starts, offset) - 1] in heading_lines:
                        continue  # 标题里的 § 是被引对象的标签，不是引用
                    if HISTORICAL_MARKER.match(body, match.end()):
                        continue
                    hint = ""
                    for position, path in hints:
                        if position < match.start():
                            hint = path
                    target = section_target(root, name, hint)
                    if target is None:
                        if hint.endswith(".md"):
                            report(offset, f"missing section target: {hint}")
                            continue
                        target = root / name  # 无提示或提示不是文档：按本文解析
                    if target not in section_index:
                        section_index[target] = section_numbers(target.read_text(encoding="utf-8"))
                    if match[1] not in section_index[target]:
                        report(offset, f"missing section: §{match[1]} in {target.relative_to(root).as_posix()}")

        found = set()
        patterns = (LINK, REFERENCE, INCLUDE) if name == "CLAUDE.md" else (LINK, REFERENCE)
        for pattern in patterns:
            for match in pattern.finditer(text):
                raw = match[1].strip("<>")
                url = urlsplit(raw)
                if url.scheme in {"http", "https", "mailto"} or (not url.scheme and url.netloc):
                    continue
                if url.scheme or url.path.startswith("/"):
                    report(match.start(), f"use a repository-relative link: {raw}")
                    continue
                target = ((root / name).parent / unquote(url.path)).resolve() if url.path else root / name
                if not target.is_relative_to(root):
                    report(match.start(), f"link escapes repository: {raw}")
                    continue
                relative = target.relative_to(root).as_posix()
                fragment = unquote(url.fragment)
                found.add(relative + (f"#{fragment}" if fragment else ""))
                if not target.exists():
                    report(match.start(), f"missing link target: {raw}")
                    continue
                if fragment:
                    if target.suffix != ".md":
                        report(match.start(), f"use a stable symbol beside the source link: {raw}")
                        continue
                    if target not in target_anchors:
                        target_text = target.read_text(encoding="utf-8")
                        target_anchors[target] = anchors(target_text)
                        target_explicit_ids[target] = set(EXPLICIT_ID.findall(without_fences(target_text)))
                    if fragment not in target_anchors[target]:
                        report(match.start(), f"missing anchor: {raw}")
                    elif fragment.startswith("rule-") and fragment not in target_explicit_ids[target]:
                        report(match.start(), f"missing explicit rule ID: {raw}")
        links[name] = found
        for required in sorted(REQUIRED_REFERENCES.get(name, set()) - found):
            errors.append(f"{name}:1: missing required reference: {required}")
    errors.extend(unreachable_rules(root, texts, links))
    return errors


def unreachable_rules(root: Path, texts: dict, links: dict) -> list[str]:
    """扫描 business-constraints.md 的全部显式 rule-* ID，要求每条至少被一份入口指南链接到。

    口径（#1061 Phase 1）：扫描对象是显式 rule ID，不是普通标题；根指南不要求逐条枚举，
    只要求它链接到 business-constraints.md 本身，其余规则由任一入口指南链接即可。
    """
    business = texts.get(BUSINESS_DOC)
    if business is None:
        return []
    errors = []
    linked = set()
    root_links_business = False
    for guide in ENTRY_GUIDES:
        for reference in links.get(guide, ()):
            path, _, fragment = reference.partition("#")
            if path != BUSINESS_DOC:
                continue
            if guide == "AGENTS.md":
                root_links_business = True
            if fragment.startswith(RULE_PREFIX):
                linked.add(fragment)
    for match in EXPLICIT_ID.finditer(business):
        anchor = match[1]
        if not anchor.startswith(RULE_PREFIX) or anchor in linked:
            continue
        line = business.count("\n", 0, match.start()) + 1
        errors.append(
            f"{BUSINESS_DOC}:{line}: unreachable rule ID: {anchor} "
            f"(no entry guide links {BUSINESS_DOC}#{anchor})"
        )
    if "AGENTS.md" in texts and not root_links_business:
        errors.append(f"AGENTS.md:1: missing required reference: {BUSINESS_DOC}")
    return errors


def main(root: Path = REPO_ROOT) -> int:
    errors = check(root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Context docs OK ({len(MANAGED_DOCS)} documents, {len(SOURCE_REFERENCES)} source-reference files; no recursive or external checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
