import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check_doc_budget.py"
SPEC = importlib.util.spec_from_file_location("check_doc_budget", SCRIPT)
budget = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(budget)

ROOT = Path(__file__).resolve().parents[2]
CHECKER = budget.load_checker()


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# 指南\n\n正文内容\n", encoding="utf-8")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "AGENTS.md").write_text(
        "# backend\n\n## 1. 架构\n\n### 1.1 分层\n\n甲\n\n### 1.3 核心服务\n\n乙乙\n\n"
        "### 1.4 数据模型\n\n丙\n\n## 2. 跑测试\n\n丁丁丁\n\n## 3. 种子数据\n\n戊\n",
        encoding="utf-8",
    )
    return tmp_path


def test_non_whitespace_ignores_all_whitespace():
    assert budget.non_whitespace(" a b\n\tc 　d\n") == 4


def test_section_text_stops_at_next_same_level_heading():
    text = "# t\n\n## 1. 架构\n\n### 1.3 核心服务\n\n乙\n\n### 1.4 其他\n\n丙\n\n## 2. 跑测试\n\n丁\n"
    assert budget.section_text(text, "1.3", CHECKER).strip().endswith("乙")
    assert "丙" not in budget.section_text(text, "1.3", CHECKER)
    assert "丁" in budget.section_text(text, "2", CHECKER)
    assert "戊" not in budget.section_text(text, "2", CHECKER)


def test_section_text_stops_at_unnumbered_heading_of_same_level():
    text = "## 1. 架构\n\n甲\n\n## 附录\n\n乙\n\n## 2. 跑测试\n\n丙\n"
    section = budget.section_text(text, "1", CHECKER)
    assert "甲" in section
    assert "乙" not in section


def test_section_text_ignores_numbered_lines_inside_fences():
    text = "## 1. 架构\n\n甲\n\n```bash\n# 2. 这不是标题\n```\n\n## 2. 跑测试\n\n乙\n"
    section = budget.section_text(text, "1", CHECKER)
    assert "这不是标题" not in section
    assert "乙" not in section


def test_section_text_returns_empty_for_unknown_number():
    assert budget.section_text("# t\n\n## 1. 架构\n", "9.9", CHECKER) == ""


def test_measure_reports_actual_limit_and_headroom(tree):
    rows = budget.measure(tree, ("AGENTS.md",), {"AGENTS.md": 4}, CHECKER)
    assert rows[0]["actual"] == 7  # "# 指南" + "正文内容"
    assert rows[0]["limit"] == 4
    assert rows[0]["headroom"] == -3
    assert rows[0]["over"] is True


def test_measure_without_limit_leaves_headroom_none(tree):
    rows = budget.measure(tree, ("AGENTS.md",), {}, CHECKER)
    assert rows[0]["limit"] is None
    assert rows[0]["headroom"] is None
    assert rows[0]["over"] is None


def test_measure_marks_missing_document(tree):
    rows = budget.measure(tree, ("absent.md",), {"absent.md": 10}, CHECKER)
    assert rows[0]["missing"] is True
    assert rows[0]["actual"] is None


def test_measure_keeps_declared_section_rows_for_missing_document(tmp_path, monkeypatch):
    monkeypatch.setitem(budget.SECTIONS, "backend/AGENTS.md", (("1.3", "2"),))
    rows = budget.measure(tmp_path, ("backend/AGENTS.md",), {}, CHECKER)
    scopes = {row["scope"] for row in rows}
    assert scopes == {"file", "§1.3+§2"}
    assert all(row["missing"] is True for row in rows)


def test_measure_marks_missing_section_instead_of_zero(tree, monkeypatch):
    monkeypatch.setitem(budget.SECTIONS, "backend/AGENTS.md", (("9.9",),))
    rows = budget.measure(tree, ("backend/AGENTS.md",), {}, CHECKER)
    section = next(row for row in rows if row["scope"] == "§9.9")
    assert section["missing"] is True
    assert section["actual"] is None


def test_measure_adds_declared_section_rows(tree, monkeypatch):
    monkeypatch.setitem(budget.SECTIONS, "backend/AGENTS.md", (("1.3", "2"),))
    rows = budget.measure(tree, ("backend/AGENTS.md",), {}, CHECKER)
    section = next(row for row in rows if row["scope"] == "§1.3+§2")
    # 章节口径含标题本身（与 #1061 基线同口径）：§1.3 = 12，§2 = 10。
    assert section["actual"] == 22
    assert section["limit"] is None


def test_parse_limits_rejects_section_path_outside_managed_docs():
    with pytest.raises(ValueError) as excinfo:
        budget.parse_limits([], ("AGENTS.md",))
    assert "built-in section path" in str(excinfo.value)


def test_parse_limits_overrides_and_validates():
    docs = ("AGENTS.md", "backend/AGENTS.md", "docs/a.md")
    assert budget.parse_limits(["docs/a.md=120"], docs)["docs/a.md"] == 120
    assert budget.parse_limits([], docs) == budget.LIMITS
    with pytest.raises(ValueError):
        budget.parse_limits(["docs/a.md"], docs)
    with pytest.raises(ValueError):
        budget.parse_limits(["AGNETS.md=6000"], docs)
    with pytest.raises(ValueError):
        budget.parse_limits(["AGENTS.md=٦٠٠٠"], docs)


def test_rows_declare_measurement_caliber(tree, monkeypatch):
    monkeypatch.setitem(budget.SECTIONS, "backend/AGENTS.md", (("1.3", "2"),))
    rows = budget.measure(tree, ("AGENTS.md", "backend/AGENTS.md"), {}, CHECKER)
    file_row = next(row for row in rows if row["path"] == "AGENTS.md" and row["scope"] == "file")
    section_row = next(row for row in rows if row["scope"] == "§1.3+§2")
    assert file_row["caliber"] == "raw"
    assert section_row["caliber"] == "fence-stripped"


def test_render_uses_dash_for_missing_actual(tree):
    rows = budget.measure(tree, ("absent.md",), {}, CHECKER)
    assert "absent.md" in budget.render(rows)
    assert "None" not in budget.render(rows)


def test_repository_report_is_report_only():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--list"], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    assert "AGENTS.md" in proc.stdout
    assert "headroom" in proc.stdout


def test_repository_summary_counts_only_file_rows():
    proc = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    # 不写死受管文档份数：它随受管集合扩表变化（#1061 Phase 1 口径：易变计数不复制进测试）。
    measured = len([name for name in CHECKER.MANAGED_DOCS if (ROOT / name).is_file()])
    assert f"{measured} measured" in proc.stdout


def test_repository_json_marks_report_only():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--json"], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["reportOnly"] is True
    assert any(row["path"] == "AGENTS.md" for row in payload["rows"])


def test_invalid_limit_exits_with_error_code():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--limit", "broken"], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 2
    assert "doc budget report failed" in proc.stderr


def test_unmanaged_limit_path_exits_with_error_code():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--limit", "AGNETS.md=6000"], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 2
    assert "not a managed document" in proc.stderr


def test_invalid_root_exits_with_error_code(tmp_path):
    proc = subprocess.run([sys.executable, str(SCRIPT), "--root", str(tmp_path / "nope")], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 2
    assert "is not a directory" in proc.stderr


def test_wrong_but_existing_root_exits_with_error_code(tmp_path):
    proc = subprocess.run([sys.executable, str(SCRIPT), "--root", str(tmp_path)], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 2
    assert "does not look like the repository root" in proc.stderr


def test_load_checker_reports_missing_spec_as_setup_error(monkeypatch):
    monkeypatch.setattr(budget.importlib.util, "spec_from_file_location", lambda name, path: None)
    with pytest.raises(ValueError):
        budget.load_checker()


def test_load_checker_reports_broken_module_as_setup_error(tmp_path, monkeypatch):
    broken = tmp_path / "check_context_docs.py"
    broken.write_text("def broken(:\n", encoding="utf-8")
    monkeypatch.setattr(budget, "__file__", str(tmp_path / "check_doc_budget.py"))
    with pytest.raises(ValueError):
        budget.load_checker()


def test_load_checker_rejects_checker_without_required_attributes(tmp_path, monkeypatch):
    (tmp_path / "check_context_docs.py").write_text("MANAGED_DOCS = ()\n", encoding="utf-8")
    monkeypatch.setattr(budget, "__file__", str(tmp_path / "check_doc_budget.py"))
    with pytest.raises(ValueError) as excinfo:
        budget.load_checker()
    assert "without_fences" in str(excinfo.value)
