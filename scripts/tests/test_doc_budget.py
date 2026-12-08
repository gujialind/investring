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
    assert budget.section_text(text, "1.3").strip().endswith("乙")
    assert "丙" not in budget.section_text(text, "1.3")
    assert "丁" in budget.section_text(text, "2")
    assert "戊" not in budget.section_text(text, "2")


def test_section_text_returns_empty_for_unknown_number():
    assert budget.section_text("# t\n\n## 1. 架构\n", "9.9") == ""


def test_measure_reports_actual_limit_and_headroom(tree):
    rows = budget.measure(tree, ("AGENTS.md",), {"AGENTS.md": 4})
    assert rows[0]["actual"] == 7  # "# 指南" + "正文内容"
    assert rows[0]["limit"] == 4
    assert rows[0]["headroom"] == -3
    assert rows[0]["over"] is True


def test_measure_without_limit_leaves_headroom_none(tree):
    rows = budget.measure(tree, ("AGENTS.md",), {})
    assert rows[0]["limit"] is None
    assert rows[0]["headroom"] is None
    assert rows[0]["over"] is None


def test_measure_marks_missing_document(tree):
    rows = budget.measure(tree, ("absent.md",), {"absent.md": 10})
    assert rows[0]["missing"] is True
    assert rows[0]["actual"] is None


def test_measure_adds_declared_section_rows(tree, monkeypatch):
    monkeypatch.setitem(budget.SECTIONS, "backend/AGENTS.md", (("1.3", "2"),))
    rows = budget.measure(tree, ("backend/AGENTS.md",), {})
    section = next(row for row in rows if row["scope"] == "§1.3+§2")
    # 章节口径含标题本身（与 #1061 基线 24,275 同口径）：§1.3 = 12，§2 = 10。
    assert section["actual"] == 22
    assert section["limit"] is None


def test_parse_limits_overrides_and_validates():
    assert budget.parse_limits(["docs/a.md=120"])["docs/a.md"] == 120
    assert budget.parse_limits([]) == budget.LIMITS
    with pytest.raises(ValueError):
        budget.parse_limits(["docs/a.md"])


def test_repository_report_is_report_only():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--list"], cwd=ROOT,
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    assert "AGENTS.md" in proc.stdout
    assert "headroom" in proc.stdout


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
