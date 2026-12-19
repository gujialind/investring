import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check_context_docs.py"
SPEC = importlib.util.spec_from_file_location("check_context_docs", SCRIPT)
docs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(docs)

RULE_IDS = ("rule-alpha", "rule-beta")
SLICE = "docs/rules/rule-snapshot.md"
SLICE_FRONTMATTER = (
    "---\n"
    "rule_id: rule-snapshot\n"
    f"authority: {docs.BUSINESS_DOC}#rule-snapshot\n"
    "load_when: backend/app/services/snapshot_service.py\n"
    "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
    "---\n\n"
)
RULE_SLICES = {
    SLICE: SLICE_FRONTMATTER,
    "docs/rules/rule-trading-day.md": (
        "---\n"
        "rule_id: rule-trading-day\n"
        f"authority: {docs.BUSINESS_DOC}#rule-trading-day\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-product.md": (
        "---\n"
        "rule_id: rule-product\n"
        f"authority: {docs.BUSINESS_DOC}#rule-product\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-event.md": (
        "---\n"
        "rule_id: rule-event\n"
        f"authority: {docs.BUSINESS_DOC}#rule-event\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-event-dividend.md": (
        "---\n"
        "rule_id: rule-event-dividend\n"
        f"authority: {docs.BUSINESS_DOC}#rule-event-dividend\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-event-detect.md": (
        "---\n"
        "rule_id: rule-event-detect\n"
        f"authority: {docs.BUSINESS_DOC}#rule-event-detect\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-event-method.md": (
        "---\n"
        "rule_id: rule-event-method\n"
        f"authority: {docs.BUSINESS_DOC}#rule-event-method\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-event-dates.md": (
        "---\n"
        "rule_id: rule-event-dates\n"
        f"authority: {docs.BUSINESS_DOC}#rule-event-dates\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-cash.md": (
        "---\n"
        "rule_id: rule-cash\n"
        f"authority: {docs.BUSINESS_DOC}#rule-cash\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-cash-override.md": (
        "---\n"
        "rule_id: rule-cash-override\n"
        f"authority: {docs.BUSINESS_DOC}#rule-cash-override\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-cash-transit.md": (
        "---\n"
        "rule_id: rule-cash-transit\n"
        f"authority: {docs.BUSINESS_DOC}#rule-cash-transit\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-cash-flow.md": (
        "---\n"
        "rule_id: rule-cash-flow\n"
        f"authority: {docs.BUSINESS_DOC}#rule-cash-flow\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-trade.md": (
        "---\n"
        "rule_id: rule-trade\n"
        f"authority: {docs.BUSINESS_DOC}#rule-trade\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-trade-leg.md": (
        "---\n"
        "rule_id: rule-trade-leg\n"
        f"authority: {docs.BUSINESS_DOC}#rule-trade-leg\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-trade-read.md": (
        "---\n"
        "rule_id: rule-trade-read\n"
        f"authority: {docs.BUSINESS_DOC}#rule-trade-read\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-precision.md": (
        "---\n"
        "rule_id: rule-precision\n"
        f"authority: {docs.BUSINESS_DOC}#rule-precision\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-cumulative-profit.md": (
        "---\n"
        "rule_id: rule-cumulative-profit\n"
        f"authority: {docs.BUSINESS_DOC}#rule-cumulative-profit\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-ledger-portfolio.md": (
        "---\n"
        "rule_id: rule-ledger-portfolio\n"
        f"authority: {docs.BUSINESS_DOC}#rule-ledger-portfolio\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-portfolio.md": (
        "---\n"
        "rule_id: rule-portfolio\n"
        f"authority: {docs.BUSINESS_DOC}#rule-portfolio\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-subscription.md": (
        "---\n"
        "rule_id: rule-subscription\n"
        f"authority: {docs.BUSINESS_DOC}#rule-subscription\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-lifecycle.md": (
        "---\n"
        "rule_id: rule-lifecycle\n"
        f"authority: {docs.BUSINESS_DOC}#rule-lifecycle\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-auth.md": (
        "---\n"
        "rule_id: rule-auth\n"
        f"authority: {docs.BUSINESS_DOC}#rule-auth\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-ledger.md": (
        "---\n"
        "rule_id: rule-ledger\n"
        f"authority: {docs.BUSINESS_DOC}#rule-ledger\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
    "docs/rules/rule-investor.md": (
        "---\n"
        "rule_id: rule-investor\n"
        f"authority: {docs.BUSINESS_DOC}#rule-investor\n"
        "load_when: backend/app/services/snapshot_service.py\n"
        "invariants_test: backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding\n"
        "---\n\n"
    ),
}


@pytest.fixture
def doc_tree(tmp_path):
    contents = {name: "# Guide\n" for name in (*docs.MANAGED_DOCS, *docs.SOURCE_REFERENCES)}
    for name, references in docs.REQUIRED_REFERENCES.items():
        for reference in sorted(references):
            target, _, anchor = reference.partition("#")
            contents.setdefault(target, "# Target\n")
            if anchor:
                marker = f'<a id="{anchor}"></a>\n'
                if marker not in contents[target]:
                    contents[target] += marker
            relative = os.path.relpath(tmp_path / target, (tmp_path / name).parent)
            if name == "CLAUDE.md":
                contents[name] += f"@{relative}\n"
            else:
                contents[name] += f"[reference]({relative}{'#' + anchor if anchor else ''})\n"
    # 规则可达性（#1061 Phase 1）：显式 rule ID 由 business-constraints.md 持有，链接分摊到各入口指南，
    # 根指南只链文档本身——刻意不逐条枚举，钉住「不要求根指南枚举每条规则」的口径。
    contents[docs.BUSINESS_DOC] += "".join(f'<a id="{rule}"></a>\n' for rule in RULE_IDS)
    contents["AGENTS.md"] += f"[rules]({docs.BUSINESS_DOC})\n"
    contents["backend/AGENTS.md"] += f"[alpha](../{docs.BUSINESS_DOC}#rule-alpha)\n"
    contents["ir-cli/AGENTS.md"] += f"[beta](../{docs.BUSINESS_DOC}#rule-beta)\n"
    # 规则单元切片（#1061 Phase 2 试点）：入口锚点仍在 business-constraints.md，切片带机器字段并被入口链回。
    for name, frontmatter in RULE_SLICES.items():
        rule_id = frontmatter.split("rule_id: ", 1)[1].split("\n", 1)[0]
        contents[docs.BUSINESS_DOC] += f'<a id="{rule_id}"></a>\n'
        contents[docs.BUSINESS_DOC] += f"[rule slice](../rules/{Path(name).name})\n"
        contents["backend/AGENTS.md"] += f"[{rule_id}](../{docs.BUSINESS_DOC}#{rule_id})\n"
        contents[name] = frontmatter + "# Guide\n"
    # 服务切片（#1061 Phase 2 第 4 条试点 / #1071 通用保护）：必须被 backend/AGENTS.md 链到，否则判孤岛。
    for name in docs.MANAGED_DOCS:
        if not name.startswith(docs.SERVICE_DIR):
            continue
        relative = os.path.relpath(tmp_path / name, (tmp_path / "backend/AGENTS.md").parent)
        contents["backend/AGENTS.md"] += f"[service slice]({relative})\n"
    for name, text in contents.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    test_file = tmp_path / "backend/tests/unit/test_snapshot_service.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("class TestValueSnapshotFourDecimalRounding:\n    pass\n", encoding="utf-8")
    return tmp_path


def _append(path, text):
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")


def _drop_lines(path, needle):
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(line for line in lines if needle not in line), encoding="utf-8")


def test_valid_managed_tree(doc_tree):
    assert docs.check(doc_tree) == []


def test_repository_links_and_entries():
    assert docs.check() == []


def test_every_rule_slice_on_disk_is_registered():
    """#1087 S5：登记表由 MANAGED_DOCS 派生，删掉一条登记仍会全绿；用磁盘现状钉住完整性。"""
    root = SCRIPT.parent.parent
    on_disk = {path.relative_to(root).as_posix() for path in (root / "docs/rules").glob("*.md")}
    registered = {name for name in docs.MANAGED_DOCS if name.startswith(docs.RULE_DIR)}
    assert on_disk == registered


def test_missing_managed_file(doc_tree):
    (doc_tree / "CLAUDE.md").unlink()
    assert "CLAUDE.md:1: missing managed file" in docs.check(doc_tree)


def test_missing_link_target_reports_source_line(doc_tree):
    path = doc_tree / "docs/reference/documentation.md"
    path.write_text("# Docs\n[missing](absent.md)\n", encoding="utf-8")
    assert "docs/reference/documentation.md:2: missing link target: absent.md" in docs.check(doc_tree)


def test_missing_rule_anchor(doc_tree):
    path = doc_tree / docs.BUSINESS_DOC
    path.write_text(path.read_text(encoding="utf-8").replace('<a id="rule-alpha"></a>', ""), encoding="utf-8")
    errors = docs.check(doc_tree)
    assert any("missing anchor:" in e and "#rule-alpha" in e for e in errors)
    # ID 已被删掉时无可扫描对象：可达性只对仍存在的 rule ID 生效，不重复报第二条。
    assert not any("unreachable rule ID" in e for e in errors)


def test_heading_does_not_replace_explicit_rule_id(doc_tree):
    path = doc_tree / docs.BUSINESS_DOC
    path.write_text(path.read_text(encoding="utf-8").replace('<a id="rule-alpha"></a>', '## rule-alpha'), encoding="utf-8")
    assert any("missing explicit rule ID:" in e and "#rule-alpha" in e for e in docs.check(doc_tree))


@pytest.mark.parametrize("name", [docs.BUSINESS_DOC, "docs/reference/logging.md"])
def test_duplicate_rule_id_in_one_or_two_documents(doc_tree, name):
    _append(doc_tree / name, '<a id="rule-alpha"></a>\n')
    assert any("duplicate ID rule-alpha" in e for e in docs.check(doc_tree))


def test_new_rule_id_without_entry_link_is_unreachable(doc_tree):
    _append(doc_tree / docs.BUSINESS_DOC, '<a id="rule-gamma"></a>\n')
    errors = docs.check(doc_tree)
    assert any(
        e.startswith(f"{docs.BUSINESS_DOC}:") and "unreachable rule ID: rule-gamma" in e for e in errors
    )


def test_root_guide_need_not_enumerate_every_rule(doc_tree):
    assert docs.check(doc_tree) == []


def test_rule_may_be_reached_from_any_entry_guide(doc_tree):
    _drop_lines(doc_tree / "ir-cli/AGENTS.md", "#rule-beta")
    _append(doc_tree / "frontend/AGENTS.md", f"[beta](../{docs.BUSINESS_DOC}#rule-beta)\n")
    assert docs.check(doc_tree) == []


def test_root_guide_must_link_the_business_document(doc_tree):
    _drop_lines(doc_tree / "AGENTS.md", docs.BUSINESS_DOC)
    assert f"AGENTS.md:1: missing required reference: {docs.BUSINESS_DOC}" in docs.check(doc_tree)


def test_plain_heading_is_not_a_scanned_rule(doc_tree):
    _append(doc_tree / docs.BUSINESS_DOC, "## rule-delta\n")
    assert docs.check(doc_tree) == []


def test_missing_required_navigation_reference(doc_tree):
    path = doc_tree / "AGENTS.md"
    path.write_text(path.read_text().replace("[reference](backend/AGENTS.md)\n", ""), encoding="utf-8")
    assert "AGENTS.md:1: missing required reference: backend/AGENTS.md" in docs.check(doc_tree)


@pytest.mark.parametrize("reference", [
    "根 `AGENTS.md` §2.11", "根 §2.5/§2.3", "根 AGENTS.md「快照」节",
])
def test_legacy_root_reference_in_source(doc_tree, reference):
    path = doc_tree / "frontend/src/lib/tradePairs.ts"
    path.write_text(f"// {reference}\n", encoding="utf-8")
    assert any(e.startswith("frontend/src/lib/tradePairs.ts:1: legacy root") for e in docs.check(doc_tree))


def test_module_sections_and_fenced_examples_are_not_legacy_root(doc_tree):
    _append(doc_tree / "backend/AGENTS.md", "## 2. 跑测试\n")  # 让首行的跨文件 §2 有真实落点
    path = doc_tree / "docs/reference/documentation.md"
    path.write_text("backend/AGENTS.md §2\n```text\n根 AGENTS.md §2.5\n[x](missing.md)\n```\n", encoding="utf-8")
    assert docs.check(doc_tree) == []


def test_section_reference_resolves_inside_the_same_document(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "## 2. 条目\n见 §2 与本节。\n")
    assert docs.check(doc_tree) == []


def test_renumbering_a_heading_turns_its_section_reference_red(doc_tree):
    path = doc_tree / "docs/reference/documentation.md"
    _append(path, "## 2. 条目\n见 §2。\n")
    path.write_text(path.read_text(encoding="utf-8").replace("## 2. 条目", "## 3. 条目"), encoding="utf-8")
    assert ("docs/reference/documentation.md:3: missing section: §2 in docs/reference/documentation.md"
            in docs.check(doc_tree))


def test_missing_section_number_reports_its_line(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "见 §9.9 的细节。\n")
    assert ("docs/reference/documentation.md:2: missing section: §9.9 in docs/reference/documentation.md"
            in docs.check(doc_tree))


def test_cross_file_section_reference_resolves_in_the_named_document(doc_tree):
    _append(doc_tree / "docs/design/visual-spec.md", "## 1.5 豁免登记\n")
    _append(doc_tree / "docs/reference/logging.md", "豁免见 `docs/design/visual-spec.md` §1.5。\n")
    assert docs.check(doc_tree) == []


def test_cross_file_section_reference_reports_the_named_document(doc_tree):
    _append(doc_tree / "docs/design/visual-spec.md", "## 1.5 豁免登记\n")
    _append(doc_tree / "docs/reference/logging.md", "豁免见 `docs/design/visual-spec.md` §9.9。\n")
    assert any("missing section: §9.9 in docs/design/visual-spec.md" in e for e in docs.check(doc_tree))


def test_root_agents_section_reference_resolves_from_a_nested_document(doc_tree):
    _append(doc_tree / "AGENTS.md", "### 3.5 AI AGENT铁律\n")
    _append(doc_tree / "docs/reference/code-review.md", "权限见根 `AGENTS.md` §3.5。\n")
    assert docs.check(doc_tree) == []


def test_missing_section_target_file_is_reported(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "见 `absent.md` §9.9。\n")
    assert any("missing section target: absent.md" in e for e in docs.check(doc_tree))


def test_section_number_in_a_heading_is_not_a_reference(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "### 6.1 §9.9 处置留痕\n")
    assert docs.check(doc_tree) == []


@pytest.mark.parametrize("reference", ["§9.9（已过时）\n", "旧口径见 §9.9 （已过时）。\n"])
def test_explicitly_marked_historical_section_reference_is_exempt(doc_tree, reference):
    _append(doc_tree / "docs/reference/documentation.md", reference)
    assert docs.check(doc_tree) == []


@pytest.mark.parametrize("reference", [
    "#1037 决策：当前规范见 §9.9\n",
    "颜色 #666 按 §9.9\n",
    "原有 §9.9 的口径\n",
    "曾在 §9.9 写过\n",
    "§9.9 已过时\n",
    "#237（§9.9 已过时）\n",
])
def test_issue_numbers_colors_and_plain_history_words_do_not_exempt(doc_tree, reference):
    _append(doc_tree / "docs/reference/documentation.md", reference)
    assert any("missing section: §9.9" in e for e in docs.check(doc_tree))


def test_historical_marker_only_exempts_the_reference_it_follows(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "旧口径见 §9.9（已过时），现行见 §8.8。\n")
    errors = docs.check(doc_tree)
    assert not any("§9.9" in e for e in errors)
    assert any("missing section: §8.8" in e for e in errors)


def test_historical_marker_must_follow_the_reference(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "见 §9.9 与（已过时）说明\n")
    assert any("missing section: §9.9" in e for e in docs.check(doc_tree))


def test_section_reference_inside_a_fence_is_not_checked(doc_tree):
    _append(doc_tree / "docs/reference/documentation.md", "```text\n见 §9.9\n```\n")
    assert docs.check(doc_tree) == []


def test_section_references_outside_managed_docs_are_not_checked(doc_tree):
    # #1039 后 CLI_MANUAL 已受管；用仍未受管的 CHANGELOG.md 验证「受管外 § 引用不校验」。
    path = doc_tree / "CHANGELOG.md"
    path.write_text("# Changelog\n见 §9.9 的说明。\n", encoding="utf-8")
    assert docs.check(doc_tree) == []


def test_reference_definition_and_heading_anchor(doc_tree):
    path = doc_tree / "docs/reference/documentation.md"
    path.write_text("# 标题\n[here]: #标题\n[missing]: #不存在\n", encoding="utf-8")
    assert docs.check(doc_tree) == ["docs/reference/documentation.md:3: missing anchor: #不存在"]


def test_unmanaged_files_and_external_sites_are_not_read(doc_tree):
    (doc_tree / "history.md").write_text("[broken](absent.md)", encoding="utf-8")
    path = doc_tree / "docs/reference/documentation.md"
    path.write_text("[external](https://example.invalid/missing#anchor)\n", encoding="utf-8")
    assert docs.check(doc_tree) == []


@pytest.mark.parametrize("local_link", ["file:///tmp/guide.md", "file://localhost/tmp/guide.md", "/tmp/guide.md"])
def test_absolute_and_outside_links_are_rejected(doc_tree, local_link):
    path = doc_tree / "docs/reference/documentation.md"
    path.write_text(f"[local]({local_link})\n[out](../../../outside.md)\n", encoding="utf-8")
    errors = docs.check(doc_tree)
    assert any("repository-relative" in e for e in errors)
    assert any("link escapes repository" in e for e in errors)


def test_cli_failure_is_nonzero_from_another_cwd(doc_tree, tmp_path):
    script = doc_tree / "scripts/check_context_docs.py"
    script.parent.mkdir(exist_ok=True)
    script.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    (doc_tree / "CLAUDE.md").write_text("# Missing entry\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(script)], cwd=tmp_path.parent,
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "CLAUDE.md:1: missing required reference: AGENTS.md" in result.stderr


# ── 源码锚点（#1048 / #1061 Phase 1）─────────────────────────────────────────

SOURCE = """\
CONSTANT = {"a": 1}


def present(value):
    return value + 1


class Holder:
    def method(self):
        return 1
"""


def _write_source(doc_tree, relative="backend/app/sample.py", text=SOURCE):
    path = doc_tree / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _anchor(doc_tree, text, doc="backend/AGENTS.md"):
    _append(doc_tree / doc, text)


def test_dead_source_anchor_is_red(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::absent`。\n")
    assert any("dead source anchor: app/sample.py::absent" in e for e in docs.check(doc_tree))


def test_missing_anchor_target_is_red(doc_tree):
    _anchor(doc_tree, "实现见 `app/absent.py::whatever`。\n")
    assert any("missing anchor target: app/absent.py::whatever" in e for e in docs.check(doc_tree))


def test_ambiguous_anchor_target_is_red(doc_tree):
    _write_source(doc_tree, "backend/app/sample.py")
    _write_source(doc_tree, "backend/tests/sample.py")
    _anchor(doc_tree, "实现见 `sample.py::present`。\n")
    errors = docs.check(doc_tree)
    assert any("ambiguous anchor target: sample.py::present" in e for e in errors)


def test_module_constant_and_class_member_anchors_resolve(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "常量 `app/sample.py::CONSTANT`，方法 `app/sample.py::Holder.method`。\n")
    assert docs.check(doc_tree) == []


def test_continuation_anchor_resolves_against_the_same_line(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "守门：`app/sample.py::present` 与 `::Holder.method`。\n")
    assert docs.check(doc_tree) == []


def test_unresolvable_continuation_anchor_is_red(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "守门：`app/sample.py::present` 与 `::absent`。\n")
    assert any("unresolvable continuation anchor: ::absent" in e for e in docs.check(doc_tree))


def test_stale_fingerprint_is_red(doc_tree, capsys):
    source = _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    source.write_text(SOURCE.replace("return value + 1", "return value + 2"), encoding="utf-8")
    errors, tier2, _ = docs.report(doc_tree)
    assert errors == []
    assert any("锚点绑定内容已变" in e and "app/sample.py::present" in e for e in tier2)
    assert any("--refresh-anchors" in e for e in tier2)
    assert docs.main(["--root", str(doc_tree)]) == 1
    captured = capsys.readouterr()
    assert "锚点绑定内容已变" in captured.err
    assert "--refresh-anchors" in captured.err


def test_tier2_fingerprint_message_reports_doc_line(doc_tree):
    """#1048 跟进：Tier2 指纹变化消息必须带 `文档:行`，定位形态与 Tier1 一致。"""
    source = _write_source(doc_tree)
    doc = doc_tree / "backend/AGENTS.md"
    anchor_line = len(doc.read_text(encoding="utf-8").splitlines()) + 1
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    source.write_text(SOURCE.replace("return value + 1", "return value + 2"), encoding="utf-8")
    _, tier2, _ = docs.report(doc_tree)
    message = next(error for error in tier2 if "锚点绑定内容已变" in error)
    assert message.startswith(f"backend/AGENTS.md:{anchor_line}: ")
    assert "app/sample.py::present" in message


def test_tier2_message_lists_every_line_for_repeated_key(doc_tree):
    """同一 key 在同一文档两行重复时，消息列出全部 `文档:行`；entries 仍折叠为 key -> str。"""
    source = _write_source(doc_tree)
    doc = doc_tree / "backend/AGENTS.md"
    first_line = len(doc.read_text(encoding="utf-8").splitlines()) + 1
    _anchor(doc_tree, "第一处 `app/sample.py::present`。\n")
    _anchor(doc_tree, "第二处 `app/sample.py::present`。\n")
    key = "backend/AGENTS.md|backend/app/sample.py::present"
    _, _, entries = docs.report(doc_tree)
    assert list(entries) == [key]
    assert isinstance(entries[key], str)
    docs.write_lock(doc_tree, entries)
    source.write_text(SOURCE.replace("return value + 1", "return value + 2"), encoding="utf-8")
    _, tier2, _ = docs.report(doc_tree)
    message = next(error for error in tier2 if "锚点绑定内容已变" in error and key in error)
    assert message.startswith(
        f"backend/AGENTS.md:{first_line}, backend/AGENTS.md:{first_line + 1}: "
    )


def test_anchor_location_prefix_deduplicates_repeated_line_numbers():
    """同一 key 的重复行号（同一行的完整锚点与续行锚点）只渲染一次。

    钉住 anchor_location_prefix() 中 dict.fromkeys 的去重：移除去重后本用例必须变红
    （[3, 3, 5] 不得渲染成 文档:3, 文档:3, 文档:5）。
    """
    key = "backend/AGENTS.md|backend/app/sample.py::present"
    prefix = docs.anchor_location_prefix(key, {key: [3, 3, 5]})
    assert prefix == "backend/AGENTS.md:3, backend/AGENTS.md:5: "


def test_lockfile_structure_remains_flat_key_to_string(doc_tree):
    """诊断行号映射不得改形写锁：顶层 version/selfCheck/anchors，anchors 仍是 key -> str。"""
    _write_source(doc_tree)
    _anchor(doc_tree, "第一处 `app/sample.py::present`。\n")
    _anchor(doc_tree, "第二处 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    lock_path = docs.write_lock(doc_tree, entries)
    raw = lock_path.read_text(encoding="utf-8")
    payload = json.loads(raw)
    # sort_keys=True 的磁盘键序与两空格缩进、末尾换行一并钉住。
    assert list(payload) == ["anchors", "selfCheck", "version"]
    assert payload["version"] == 1
    assert payload["selfCheck"] == docs.lock_self_check(payload["anchors"])
    assert payload["anchors"] == entries
    assert len(payload["anchors"]) == 1  # 两行同一 key 不产生两条锁记录
    assert all(isinstance(key, str) and isinstance(value, str) for key, value in payload["anchors"].items())
    assert raw.endswith("\n")

    # 仓库现行 lock 同样保持该结构与 selfCheck，防止诊断改造误提交 lock 结构漂移。
    repo_root = SCRIPT.parent.parent
    repo_lock = json.loads((repo_root / docs.LOCKFILE).read_text(encoding="utf-8"))
    assert set(repo_lock) == {"version", "selfCheck", "anchors"}
    assert repo_lock["version"] == 1
    assert repo_lock["selfCheck"] == docs.lock_self_check(repo_lock["anchors"])
    assert repo_lock["anchors"]
    assert all(isinstance(key, str) and isinstance(value, str) for key, value in repo_lock["anchors"].items())


def test_comment_and_formatting_change_do_not_warn(doc_tree):
    source = _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    source.write_text(SOURCE.replace("    return value + 1", "\n    # 仅加注释与空行\n    return   value + 1\n"), encoding="utf-8")
    errors, tier2, _ = docs.report(doc_tree)
    assert errors == []
    assert tier2 == []


def test_hand_edited_lockfile_is_rejected(doc_tree, capsys):
    _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    lock = doc_tree / docs.LOCKFILE
    lock.write_text(lock.read_text(encoding="utf-8").replace("present", "present "), encoding="utf-8")
    _, tier2, _ = docs.report(doc_tree)
    assert any("被手工编辑" in e and "selfCheck" in e for e in tier2)
    assert docs.main(["--root", str(doc_tree)]) == 1
    captured = capsys.readouterr()
    assert "被手工编辑" in captured.err
    assert "--refresh-anchors" in captured.err


def test_empty_type_params_does_not_change_the_fingerprint():
    """3.12 起 FunctionDef 多出 `type_params=[]`，指纹必须与不含该字段的节点一致。

    不做归一化时，3.11 生成的基线在 3.12 上会整批假 warning（Tier2 信号被噪声淹没）。
    """
    node = docs.find_symbol(ast.parse(SOURCE), "present")
    with_field = docs.fingerprint(node)
    if hasattr(node, "type_params"):
        del node.type_params
    assert docs.fingerprint(node) == with_field


def test_non_empty_type_params_still_takes_part_in_the_fingerprint():
    """归一化只剔除**空** type_params：真泛型参数仍参与哈希，不掩盖真实漂移。"""
    dumped = "FunctionDef(name='f', type_params=[TypeVar(name='T')])"
    assert docs._EMPTY_TYPE_PARAMS.sub("", dumped) == dumped


GOLD_SOURCE = """\
CONSTANT = 42


def present():
    present()


class Holder:
    pass
"""


def test_golden_fingerprints_are_stable_across_versions():
    """金标准指纹（所有版本常跑）：无参调用、无参函数、无基类空类。

    3.11.16 / 3.12.14 / 3.13.5 上结果一致；期望值由 CPython 3.12.14 生成。
    """
    tree = ast.parse(GOLD_SOURCE)
    assert docs.fingerprint(docs.find_symbol(tree, "CONSTANT")) == "95db9dad73f45a48"
    assert docs.fingerprint(docs.find_symbol(tree, "present")) == "87e171deba7015a9"
    assert docs.fingerprint(docs.find_symbol(tree, "Holder")) == "bb5766e55fb9790f"


def test_dump_anchor_preserves_empty_fields():
    """3.13 默认省略空字段（gh-116023），归一化后的 dump 仍须保留空 [] 字段。"""
    func = ast.parse("def f():\n    pass\n").body[0]
    dumped = docs._dump_anchor(func)
    assert "posonlyargs=[]" in dumped
    assert "args=[]" in dumped
    call = ast.parse("f()").body[0].value
    dumped_call = docs._dump_anchor(call)
    assert "args=[]" in dumped_call
    assert "keywords=[]" in dumped_call


def _cross_version_interpreters():
    py312 = os.environ.get("IR_TEST_PY312") or shutil.which("python3.12")
    py313 = os.environ.get("IR_TEST_PY313") or shutil.which("python3.13")
    if not (py312 and py313):
        pytest.skip("需要 3.12 与 3.13 两个解释器（可用 IR_TEST_PY312 / IR_TEST_PY313 指定）")
    return py312, py313


_CROSS_VERSION_PROBE = """\
import ast, importlib.util, json, sys
spec = importlib.util.spec_from_file_location("check_context_docs", sys.argv[1])
docs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(docs)
tree = ast.parse(sys.argv[2])
names = ("CONSTANT", "present", "Holder")
print(json.dumps({name: docs.fingerprint(docs.find_symbol(tree, name)) for name in names}, sort_keys=True))
"""


def test_fingerprints_match_across_312_and_313_subprocesses():
    """跨解释器回归：同一份源码在 3.12 与 3.13 子进程下指纹一致（stdlib + pytest）。"""
    py312, py313 = _cross_version_interpreters()
    outputs = [
        subprocess.run(
            [interp, "-c", _CROSS_VERSION_PROBE, str(SCRIPT), GOLD_SOURCE],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        for interp in (py312, py313)
    ]
    assert outputs[0] == outputs[1]


def test_new_anchor_without_baseline_is_red(doc_tree, capsys):
    _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    _anchor(doc_tree, "另有 `app/sample.py::Holder.method`。\n")
    errors, tier2, _ = docs.report(doc_tree)
    assert errors == []
    assert any("无指纹基线" in e and "Holder.method" in e for e in tier2)
    assert docs.main(["--root", str(doc_tree)]) == 1
    captured = capsys.readouterr()
    assert "无指纹基线" in captured.err
    assert "::warning::" not in captured.err


def test_missing_lockfile_is_red_and_refresh_recovers(doc_tree, capsys):
    _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    errors, tier2, _ = docs.report(doc_tree)
    assert errors == []
    assert any("尚无基线" in e and "--refresh-anchors" in e for e in tier2)
    assert docs.main(["--root", str(doc_tree)]) == 1
    captured = capsys.readouterr()
    assert "尚无基线" in captured.err
    assert "--refresh-anchors" in captured.err
    assert docs.main(["--root", str(doc_tree), "--refresh-anchors"]) == 0
    assert docs.main(["--root", str(doc_tree)]) == 0


def test_invalid_lockfile_is_red(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    (doc_tree / docs.LOCKFILE).write_text("{broken json", encoding="utf-8")
    errors, tier2, _ = docs.report(doc_tree)
    assert errors == []
    assert any("无法解析" in e and "--refresh-anchors" in e for e in tier2)
    assert docs.main(["--root", str(doc_tree)]) == 1


def test_refresh_anchors_recovers_from_tier2_error(doc_tree):
    source = _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    source.write_text(SOURCE.replace("return value + 1", "return value + 2"), encoding="utf-8")
    assert docs.main(["--root", str(doc_tree)]) == 1
    assert docs.main(["--root", str(doc_tree), "--refresh-anchors"]) == 0
    assert docs.main(["--root", str(doc_tree)]) == 0
    lock = json.loads((doc_tree / docs.LOCKFILE).read_text(encoding="utf-8"))
    assert lock["anchors"]["backend/AGENTS.md|backend/app/sample.py::present"] != entries[
        "backend/AGENTS.md|backend/app/sample.py::present"
    ]


def test_refresh_anchors_still_rejects_tier1_errors(doc_tree):
    _anchor(doc_tree, "实现见 `app/absent.py::whatever`。\n")
    assert docs.main(["--root", str(doc_tree), "--refresh-anchors"]) == 1
    assert not (doc_tree / docs.LOCKFILE).exists()


def test_json_output_reports_tier2_as_errors_with_empty_warnings(doc_tree, capsys):
    source = _write_source(doc_tree)
    _anchor(doc_tree, "实现见 `app/sample.py::present`。\n")
    _, _, entries = docs.report(doc_tree)
    docs.write_lock(doc_tree, entries)
    source.write_text(SOURCE.replace("return value + 1", "return value + 2"), encoding="utf-8")
    assert docs.main(["--root", str(doc_tree), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["warnings"] == []
    assert any("锚点绑定内容已变" in e for e in payload["errors"])


def test_no_fingerprint_marker_exempts_tier2_only(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "举例引用 `app/sample.py::present`（不绑指纹）。\n")
    errors, _, entries = docs.report(doc_tree)
    assert errors == []
    assert entries == {}


def test_no_fingerprint_marker_still_checks_existence(doc_tree):
    _write_source(doc_tree)
    _anchor(doc_tree, "举例引用 `app/sample.py::absent`（不绑指纹）。\n")
    assert any("dead source anchor" in e for e in docs.check(doc_tree))


def test_excluded_documents_and_error_code_table_produce_no_anchor_findings(doc_tree):
    _anchor(doc_tree, "实现见 `lib/absent.ts::whatever`。\n", doc="docs/design/visual-spec.md")
    _anchor(doc_tree, "| `X` | `absent.py::nope` |\n", doc=docs.ERROR_CODES_DOC)
    assert docs.check(doc_tree) == []


def test_business_doc_outside_pointer_still_checks_anchors(doc_tree):
    """#1108：排除对象是新码表整份，不是旧 business-constraints.md 全文。"""
    _anchor(doc_tree, "实现见 `app/absent.py::nope`。\n", doc=docs.BUSINESS_DOC)
    errors = docs.check(doc_tree)
    assert any("missing anchor target: app/absent.py::nope" in e for e in errors)


def test_non_python_anchor_only_checks_the_file(doc_tree):
    target = doc_tree / "frontend/src/app/providers.tsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("export const ThemeProvider = () => null;\n", encoding="utf-8")
    _anchor(doc_tree, "主题入口 `src/app/providers.tsx::ThemeProvider`。\n", doc="frontend/AGENTS.md")
    errors, _, entries = docs.report(doc_tree)
    assert errors == []
    assert entries == {}


def test_repo_root_relative_anchor_in_module_doc_resolves(doc_tree):
    """模块文档里的新增锚点按 documentation.md 写仓库根相对路径也必须可解析（#1060）。"""
    target = doc_tree / "frontend/src/app/providers.tsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("export const ThemeProvider = () => null;\n", encoding="utf-8")
    _anchor(doc_tree, "主题入口 `frontend/src/app/providers.tsx::ThemeProvider`。\n", doc="frontend/AGENTS.md")
    errors, _, entries = docs.report(doc_tree)
    assert errors == []
    assert entries == {}


# ── 规则单元切片（#1061 Phase 2 试点）────────────────────────────────────────

SLICE_FIELDS = {
    "rule_id": "rule-snapshot",
    "authority": f"{docs.BUSINESS_DOC}#rule-snapshot",
    "load_when": "backend/app/services/snapshot_service.py",
    "invariants_test": "backend/tests/unit/test_snapshot_service.py::TestValueSnapshotFourDecimalRounding",
}


def _slice(doc_tree, drop=(), **overrides):
    fields = dict(SLICE_FIELDS)
    fields.update(overrides)
    lines = ["---"]
    lines += [f"{key}: {value}" for key, value in fields.items() if key not in drop]
    lines += ["---", "", "# Guide"]
    (doc_tree / SLICE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_rule_slice_without_frontmatter_is_red(doc_tree):
    (doc_tree / SLICE).write_text("# Guide\n", encoding="utf-8")
    assert any("missing or malformed rule frontmatter" in e for e in docs.check(doc_tree))


def test_rule_slice_forbids_last_verified(doc_tree):
    _slice(doc_tree, last_verified="2026-12-09")
    assert any("forbidden rule field: last_verified" in e for e in docs.check(doc_tree))


def test_rule_slice_missing_field_is_red(doc_tree):
    _slice(doc_tree, drop=("load_when",))
    assert any("missing rule field(s): load_when" in e for e in docs.check(doc_tree))


def test_rule_slice_id_must_match_filename_and_business_doc(doc_tree):
    _slice(doc_tree, rule_id="rule-alpha")
    errors = docs.check(doc_tree)
    assert any("与文件名" in e for e in errors)
    _slice(doc_tree, rule_id="rule-unknown")
    assert any("没有对应的显式 ID" in e for e in docs.check(doc_tree))


def test_rule_slice_authority_must_exist_and_link_back(doc_tree):
    _slice(doc_tree, authority="docs/reference/absent.md#rule-snapshot")
    assert any("authority target not found" in e for e in docs.check(doc_tree))
    _slice(doc_tree)
    _drop_lines(doc_tree / docs.BUSINESS_DOC, "../rules/rule-snapshot.md")
    assert any("does not link back" in e for e in docs.check(doc_tree))


def test_rule_slice_machine_fields_must_resolve(doc_tree):
    _slice(doc_tree, load_when="backend/app/services/absent.py")
    assert any("load_when target not found" in e for e in docs.check(doc_tree))
    _slice(doc_tree, invariants_test="backend/tests/unit/absent.py::Whatever")
    assert any("invariants_test target not found" in e for e in docs.check(doc_tree))
    _slice(doc_tree, invariants_test="backend/tests/unit/test_snapshot_service.py::Absent")
    assert any("invariants_test symbol not found" in e for e in docs.check(doc_tree))


def test_service_slice_must_be_linked_from_the_backend_guide(doc_tree):
    assert docs.check(doc_tree) == []
    _drop_lines(doc_tree / "backend/AGENTS.md", "agents/snapshot_service.md")
    assert any("service slice is not linked from backend/AGENTS.md" in e for e in docs.check(doc_tree))
