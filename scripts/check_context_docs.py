"""Check the bounded AI documentation entry points, not all repository Markdown."""

import argparse
import ast
import hashlib
import json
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
    "docs/rules/rule-snapshot.md",
    "docs/rules/rule-trading-day.md",
    "docs/rules/rule-product.md",
    "docs/rules/rule-event.md",
    "docs/rules/rule-event-dividend.md",
    "docs/rules/rule-event-detect.md",
    "docs/rules/rule-event-method.md",
    "docs/rules/rule-event-dates.md",
    "docs/rules/rule-cash.md",
    "docs/rules/rule-cash-override.md",
    "docs/rules/rule-cash-transit.md",
    "docs/rules/rule-cash-flow.md",
    "docs/rules/rule-trade.md",
    "docs/rules/rule-trade-leg.md",
    "docs/rules/rule-trade-read.md",
    "docs/rules/rule-precision.md",
    "docs/rules/rule-portfolio.md",
    "docs/rules/rule-cumulative-profit.md",
    "docs/rules/rule-subscription.md",
    "docs/rules/rule-ledger-portfolio.md",
    "docs/rules/rule-lifecycle.md",
    "docs/rules/rule-auth.md",
    "docs/rules/rule-ledger.md",
    "docs/rules/rule-investor.md",
    "backend/agents/snapshot_service.md",
    "backend/agents/trade_service.md",
    "backend/agents/subscription_service.md",
    "backend/agents/quantize.md",
    "backend/agents/share_change_event_service.md",
    "backend/agents/data_model.md",
    "backend/agents/common.md",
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

# ── 源码锚点（#1048 / #1061 Phase 1）─────────────────────────────────────────
# 语法沿用现状：`路径::符号`（含续行 `::符号`），不要求文档新增标注。
ANCHOR = re.compile(r"`([^`\n]*?)::([A-Za-z_][A-Za-z0-9_.]*)`")
# 仅豁免 Tier2 指纹，标记必须紧跟被豁免的锚点；Tier1 存在性仍判红。
NO_FINGERPRINT = "（不绑指纹）"
LOCKFILE = "context-anchors.lock.json"
# 第一阶段明确排除（不是碰巧没跑）：visual-spec 的 TS/TSX 锚点待 #1036 收口；
# 错误码总表由 backend/tests/unit/test_error_codes_doc_sync.py 持有唯一正文，不建第二套判定。
ANCHOR_EXCLUDED_DOCS = ("docs/design/visual-spec.md",)
ANCHOR_EXCLUDED_SECTIONS = {BUSINESS_DOC: ("错误码总表",)}
# 解析基准：先仓库根，再所在文档的模块根候选表；**禁止 basename 兜底**，命中多处即报歧义。
MODULE_BASES = {
    "backend/AGENTS.md": (
        "backend/", "backend/app/", "backend/app/services/", "backend/app/constants/",
        "backend/tests/", "backend/tests/unit/", "backend/tests/integration/",
    ),
    "frontend/AGENTS.md": ("frontend/", "frontend/src/", "frontend/src/lib/", "frontend/src/components/shared/"),
    # 跨模块入口：E2E 指南里的种子契约测试在 backend/tests/integration/ 下。
    "frontend/e2e/AGENTS.md": ("frontend/e2e/", "frontend/", "frontend/src/", "backend/tests/integration/"),
    "ir-cli/AGENTS.md": ("ir-cli/", "ir-cli/ir_cli/", "ir-cli/tests/"),
}
DOC_BASES = (
    "", "backend/", "backend/app/", "backend/app/services/", "backend/app/constants/",
    "backend/tests/", "backend/tests/unit/", "backend/tests/integration/",
    "frontend/", "frontend/src/", "frontend/src/lib/", "frontend/src/components/shared/",
    "ir-cli/", "ir-cli/ir_cli/", "ir-cli/tests/",
)
# Tier2 升级判据（写死，避免 warning 永久化）：观察期内每条 Tier2 warning 都须复核并记为
# 「真漂移 / 假红」；**假红为 0 时同批升级为判红**并回填 #1048 正文；若存在假红，先修归一化
# 规则再升级，不得靠扩大豁免清单让检查变绿（同 #1037 口径）。
TIER2_UPGRADE = (
    "观察期每条 Tier2 warning 复核为「真漂移 / 假红」；假红为 0 时同批升级为判红；"
    "有假红则先修归一化规则，禁止靠扩大豁免清单变绿。"
)

# ── 规则单元切片（#1061 Phase 2 试点）───────────────────────────────────────
RULE_DIR = "docs/rules/"
SERVICE_DIR = "backend/agents/"
SERVICE_ENTRY = "backend/AGENTS.md"
RULE_FIELDS = ("rule_id", "authority", "load_when", "invariants_test")
RULE_FORBIDDEN = ("last_verified",)
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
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


ATX = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.*)$", re.MULTILINE)


def section_ranges(text: str, titles: tuple[str, ...]) -> list[tuple[int, int]]:
    """标题以 ``titles`` 任一前缀开头的章节区间（到下一个同级或更高级标题为止）。"""
    headings = list(ATX.finditer(text))
    ranges = []
    for index, heading in enumerate(headings):
        if not any(heading[2].strip().startswith(title) for title in titles):
            continue
        level = len(heading[1])
        end = len(text)
        for following in headings[index + 1:]:
            if len(following[1]) <= level:
                end = following.start()
                break
        ranges.append((heading.start(), end))
    return ranges


def resolve_anchor(root: Path, name: str, path: str) -> list[str]:
    """按「仓库根 → 所在文档模块根候选表」解析锚点路径，返回全部命中的仓内文件。

    命中 0 个 → missing anchor target；命中多个 → ambiguous anchor target。
    刻意不做 basename 模糊匹配（实测 5 处同名 basename 就是这条规则的存在理由）。
    """
    hits = []
    for base in MODULE_BASES.get(name, DOC_BASES):
        candidate = (root / (base + path)).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            continue
        relative = candidate.relative_to(root).as_posix()
        if relative not in hits:
            hits.append(relative)
    return hits


def _declared(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        yield node.name, node
    elif isinstance(node, ast.Assign):
        for target in node.targets:
            yield from _target_names(target, node)
    elif isinstance(node, ast.AnnAssign):
        yield from _target_names(node.target, node)


def _target_names(target, node):
    if isinstance(target, ast.Name):
        yield target.id, node
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _target_names(element, node)


def find_symbol(tree: ast.Module, symbol: str):
    """定位符号节点：模块级函数/类/常量（含 AnnAssign），支持 `Class.member` 形态。

    已知缺口（不在第一阶段补）：`if TYPE_CHECKING` 等条件块内的声明、动态派发与字符串名
    不可静态判定，锚点指向它们时按 dead source anchor 判红，由评审判断是否改写引用。
    """
    parts = symbol.split(".")
    scope = {}
    for node in tree.body:
        for name, target in _declared(node):
            scope.setdefault(name, target)
    node = scope.get(parts[0])
    for part in parts[1:]:
        if not isinstance(node, ast.ClassDef):
            return None
        inner = {}
        for child in node.body:
            for name, target in _declared(child):
                inner.setdefault(name, target)
        node = inner.get(part)
        if node is None:
            return None
    return node


def parse_python(path: Path):
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return None


# ast.dump 的字段集随解释器版本变化：3.12（PEP 695）给 FunctionDef/AsyncFunctionDef/ClassDef
# 新增 `type_params=[]`，同一份源码在 3.11 与 3.12 下哈希输入不同，基线无法跨版本复现
# （Tier2 会在目标环境打出大量假 warning）。只剔除**空**的 type_params：非空（真泛型）
# 仍参与哈希，给符号加/改泛型参数仍会被判为漂移，不会被这条归一化掩盖。
_EMPTY_TYPE_PARAMS = re.compile(r"(?:,\s*type_params=\[\])|(?:type_params=\[\],\s*)")


def fingerprint(node) -> str:
    """归一化指纹：ast.dump 丢弃行号、列号、注释与空白，纯格式化与挪位置不触发；
    空 type_params 一并剔除，保证指纹跨 Python 版本可复现。"""
    dumped = _EMPTY_TYPE_PARAMS.sub("", ast.dump(node, include_attributes=False))
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()[:16]


def anchor_records(root: Path, texts: dict) -> list[dict]:
    records = []
    for name, text in texts.items():
        if name not in MANAGED_DOCS or name in ANCHOR_EXCLUDED_DOCS:
            continue
        excluded = section_ranges(text, ANCHOR_EXCLUDED_SECTIONS.get(name, ()))
        doc_records = []
        line_files = {}
        for match in ANCHOR.finditer(text):
            if any(start <= match.start() < end for start, end in excluded):
                continue
            line = text.count("\n", 0, match.start()) + 1
            path, symbol = match[1].strip(), match[2]
            record = {
                "doc": name, "line": line, "path": path, "symbol": symbol,
                "hits": [], "exempt": text.startswith(NO_FINGERPRINT, match.end()),
                "continuation": not path,
            }
            if path:
                record["hits"] = resolve_anchor(root, name, path)
                if len(record["hits"]) == 1:
                    line_files.setdefault(line, []).append(record["hits"][0])
            doc_records.append(record)
        for record in doc_records:
            if not record["continuation"]:
                continue
            # 续行锚点不猜「最近的前一个路径」：在同一行出现的完整锚点文件里按符号存在性唯一定位，
            # 0 或多处命中都交人工（unresolvable / ambiguous），不静默选一个。
            owners = []
            for candidate in line_files.get(record["line"], []):
                if not candidate.endswith(".py"):
                    continue
                tree = parse_python(root / candidate)
                if tree is not None and find_symbol(tree, record["symbol"]) is not None:
                    owners.append(candidate)
            record["hits"] = owners
        records.extend(doc_records)
    return records


def check_anchors(root: Path, texts: dict) -> tuple[list[str], dict]:
    """Tier1：锚点目标与符号存在性（判红）；返回 (errors, 指纹条目)。"""
    errors = []
    entries = {}
    for record in anchor_records(root, texts):
        label = f"{record['path']}::{record['symbol']}" if record["path"] else f"::{record['symbol']}"
        where = f"{record['doc']}:{record['line']}"
        hits = record["hits"]
        if not hits:
            if record["continuation"]:
                errors.append(f"{where}: unresolvable continuation anchor: {label} (同一行没有含该符号的完整锚点文件)")
            else:
                errors.append(f"{where}: missing anchor target: {label}")
            continue
        if len(hits) > 1:
            errors.append(f"{where}: ambiguous anchor target: {label} ({', '.join(hits)})")
            continue
        resolved = hits[0]
        if not resolved.endswith(".py"):
            continue  # 非 Python 目标第一阶段只判文件存在性，不算指纹
        tree = parse_python(root / resolved)
        if tree is None:
            errors.append(f"{where}: unparsable anchor target: {label} ({resolved})")
            continue
        node = find_symbol(tree, record["symbol"])
        if node is None:
            errors.append(f"{where}: dead source anchor: {label} ({resolved})")
            continue
        if not record["exempt"]:
            entries[f"{record['doc']}|{resolved}::{record['symbol']}"] = fingerprint(node)
    return errors, entries


def lock_self_check(anchors: dict) -> str:
    return hashlib.sha256(
        json.dumps(anchors, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]


def load_lock(root: Path):
    path = root / LOCKFILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "invalid"
    if not isinstance(data, dict) or not isinstance(data.get("anchors"), dict):
        return "invalid"
    return data


def write_lock(root: Path, entries: dict) -> Path:
    path = root / LOCKFILE
    payload = {"version": 1, "selfCheck": lock_self_check(entries), "anchors": dict(sorted(entries.items()))}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def stale_warnings(entries: dict, lock) -> list[str]:
    """Tier2：指纹陈旧只出 `::warning::`，第一阶段不判红。"""
    if lock is None:
        return [f"::warning:: 源码锚点指纹尚无基线（{LOCKFILE} 缺失）；运行 python scripts/check_context_docs.py --refresh-anchors 建立"]
    if lock == "invalid":
        return [f"::warning:: {LOCKFILE} 无法解析；请运行 --refresh-anchors 重新生成，不要手工编辑"]
    recorded = lock["anchors"]
    if lock.get("selfCheck") != lock_self_check(recorded):
        return [f"::warning:: {LOCKFILE} 被手工编辑（selfCheck 不匹配）；请运行 --refresh-anchors 重新生成"]
    warnings = []
    for key, value in sorted(entries.items()):
        if key not in recorded:
            warnings.append(f"::warning:: 新增源码锚点无指纹基线：{key}；复核正文后运行 --refresh-anchors")
        elif recorded[key] != value:
            warnings.append(f"::warning:: 锚点绑定内容已变，需复核正文：{key}")
    return warnings


def parse_frontmatter(text: str):
    """解析 `---` 包裹的 `key: value` frontmatter（stdlib-only，不引入 YAML 依赖）。"""
    match = FRONTMATTER.match(text)
    if match is None:
        return None
    fields = {}
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        key, separator, value = line.partition(":")
        if not separator:
            return None
        fields[key.strip()] = value.strip()
    return fields


def split_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def check_rule_slices(root: Path, texts: dict, links: dict) -> list[str]:
    """校验 `docs/rules/*.md` 的机器字段：格式、引用有效性与入口可达（#1061 Phase 2）。

    语义覆盖是否正确仍需审查；本函数只判机器可判定的部分，且不含 `last_verified`（刻意不加元数据体系）。
    """
    errors = []
    rule_ids = {match[1] for match in EXPLICIT_ID.finditer(texts.get(BUSINESS_DOC, ""))}
    for name in MANAGED_DOCS:
        if not name.startswith(RULE_DIR):
            continue
        text = texts.get(name)
        if text is None:
            continue
        where = f"{name}:1"
        fields = parse_frontmatter(text)
        if fields is None:
            errors.append(f"{where}: missing or malformed rule frontmatter (--- {' / '.join(RULE_FIELDS)} ---)")
            continue
        for forbidden in RULE_FORBIDDEN:
            if forbidden in fields:
                errors.append(f"{where}: forbidden rule field: {forbidden}（规则单元刻意不带验证时间元数据）")
        missing = [field for field in RULE_FIELDS if not fields.get(field)]
        if missing:
            errors.append(f"{where}: missing rule field(s): {', '.join(missing)}")
            continue
        rule_id = fields["rule_id"]
        if rule_id != Path(name).stem:
            errors.append(f"{where}: rule_id {rule_id} 与文件名 {Path(name).stem} 不一致")
        if rule_id not in rule_ids:
            errors.append(f"{where}: rule_id {rule_id} 在 {BUSINESS_DOC} 里没有对应的显式 ID")
        authority_path, _, authority_fragment = fields["authority"].partition("#")
        authority_target = (root / authority_path).resolve()
        if not authority_target.is_relative_to(root) or not authority_target.is_file():
            errors.append(f"{where}: authority target not found: {authority_path}")
        else:
            relative = authority_target.relative_to(root).as_posix()
            if authority_fragment and authority_fragment not in anchors(authority_target.read_text(encoding="utf-8")):
                errors.append(f"{where}: authority anchor not found: {authority_path}#{authority_fragment}")
            if not any(entry.partition("#")[0] == name for entry in links.get(relative, ())):
                errors.append(f"{where}: authority document {relative} does not link back to this rule slice")
        for entry in split_list(fields["load_when"]):
            candidate = root / entry
            if not candidate.exists():
                errors.append(f"{where}: load_when target not found: {entry}")
        for entry in split_list(fields["invariants_test"]):
            path, _, symbol = entry.partition("::")
            target = root / path
            if not target.is_file():
                errors.append(f"{where}: invariants_test target not found: {entry}")
                continue
            if not symbol:
                continue
            if target.suffix != ".py":
                errors.append(f"{where}: invariants_test symbol only supported for Python: {entry}")
                continue
            tree = parse_python(target)
            if tree is None or find_symbol(tree, symbol) is None:
                errors.append(f"{where}: invariants_test symbol not found: {entry}")
    return errors


def check_service_slices(root: Path, texts: dict, links: dict) -> list[str]:
    """服务切片必须被 `backend/AGENTS.md` 链接到，防止切片成为无人可达的孤岛（#1061 Phase 2 第 4 条）。"""
    errors = []
    for name in MANAGED_DOCS:
        if not name.startswith(SERVICE_DIR) or name not in texts:
            continue
        if not any(entry.partition("#")[0] == name for entry in links.get(SERVICE_ENTRY, ())):
            errors.append(f"{name}:1: service slice is not linked from {SERVICE_ENTRY}")
    return errors


def check(root: Path = REPO_ROOT) -> list[str]:
    return report(root)[0]


def report(root: Path = REPO_ROOT) -> tuple[list[str], list[str], dict]:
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
    errors.extend(check_rule_slices(root, texts, links))
    errors.extend(check_service_slices(root, texts, links))
    anchor_errors, entries = check_anchors(root, texts)
    errors.extend(anchor_errors)
    return errors, stale_warnings(entries, load_lock(root)), entries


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check bounded documentation entry points and source anchors")
    parser.add_argument("--json", action="store_true", help="机器可读输出（errors / warnings / anchors）")
    parser.add_argument("--refresh-anchors", action="store_true", help="重新生成源码锚点指纹基线（生成产物，不手改）")
    parser.add_argument("--root", default=str(REPO_ROOT), help="仓库根目录")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    errors, warnings, entries = report(root)
    if args.refresh_anchors:
        if errors:
            print("\n".join(errors), file=sys.stderr)
            print("存在判红项，拒绝在错误状态上刷新指纹基线", file=sys.stderr)
            return 1
        path = write_lock(root, entries)
        print(f"Anchor fingerprints refreshed: {path.relative_to(root).as_posix()} ({len(entries)} anchors)")
        return 0
    if args.json:
        print(json.dumps(
            {"ok": not errors, "errors": errors, "warnings": warnings, "anchors": len(entries)},
            ensure_ascii=False, indent=2,
        ))
        return 1 if errors else 0
    for warning in warnings:
        print(warning)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Context docs OK ({len(MANAGED_DOCS)} documents, {len(SOURCE_REFERENCES)} source-reference files; "
          f"{len(entries)} source anchors; no recursive or external checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
