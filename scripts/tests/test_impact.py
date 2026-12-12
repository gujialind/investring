"""scripts/impact.py 的守门（#1061 Phase 1）：复用既有 CI 策略、输出最低必读集、拒绝越界路径。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts")]

import ci_gate  # noqa: E402
import impact  # noqa: E402
import verify  # noqa: E402

POLICY = ci_gate.validate_policy(ci_gate.read_json((ROOT / "scripts/ci_policy.json").read_text(encoding="utf-8")))


def expected_jobs(paths):
    reasons = ci_gate.plan_changes(
        POLICY, paths, "pull_request", control_changed=any(ci_gate.is_control(path) for path in paths)
    )
    return verify.required_jobs(POLICY, reasons)


def test_required_jobs_reuse_the_verify_policy():
    paths = ["backend/app/services/snapshot_service.py"]
    assert impact.impact(ROOT, paths)["required_ci_jobs"] == expected_jobs(paths)


def test_control_path_lights_the_full_matrix():
    paths = ["scripts/ci_policy.json"]
    report = impact.impact(ROOT, paths)
    assert report["required_ci_jobs"] == expected_jobs(paths)
    assert "backend-test" in report["required_ci_jobs"]


def test_backend_path_reports_entry_guides_rules_and_candidates():
    report = impact.impact(ROOT, ["backend/app/services/snapshot_service.py"])
    assert report["must_read"]["entry_guides"] == ["AGENTS.md", "backend/AGENTS.md"]
    rules = {entry["rule"] for entry in report["must_read"]["rules"]}
    assert {"rule-snapshot", "rule-precision", "rule-auth"} <= rules
    assert all(entry["link"].startswith("docs/reference/business-constraints.md#rule-") for entry in report["must_read"]["rules"])
    assert any(entry["doc"] == "docs/rules/rule-snapshot.md" for entry in report["must_read"]["documents"])
    assert any(entry["path"] == "backend/tests/unit/test_snapshot_service.py" for entry in report["local_test_candidates"])


def test_unknown_path_is_reported_not_silently_dropped():
    report = impact.impact(ROOT, ["scripts/not_there.py"])
    assert report["unknown_paths"] == ["scripts/not_there.py"]
    assert report["required_ci_jobs"] == expected_jobs(["scripts/not_there.py"])


def test_frontend_path_lists_frontend_and_e2e_guides():
    report = impact.impact(ROOT, ["frontend/src/lib/tradePairs.ts"])
    # 条件性加读已移到「验证入口」格（#1071 前端侧收窄）：默认加载只留跨任务通用约束与门禁，
    # 运行 E2E / 目检才适用的 E2E 指南不再进 read 列表；但 entry_guides 两格都取，故规则扫描口径不变。
    assert report["must_read"]["entry_guides"] == ["AGENTS.md", "frontend/AGENTS.md", "frontend/e2e/AGENTS.md"]
    routing = {entry["task"]: entry for entry in report["must_read"]["routing"]}
    assert "frontend/e2e/AGENTS.md" not in routing["前端交互"]["documents"]
    assert "frontend/e2e/AGENTS.md" in routing["前端交互"]["verification"]
    assert any(entry["path"] == "frontend/src/lib/tradePairs.test.ts" for entry in report["local_test_candidates"])


def test_visual_spec_path_includes_the_guide_its_verification_entry_requires():
    report = impact.impact(ROOT, ["docs/design/visual-spec.md"])
    # 「前端视觉」行把前端指南写在**验证入口**里（§5 双端目检），只看默认加载会漏掉它——
    # entry_guides 因此同时取两格。
    assert "frontend/AGENTS.md" in report["must_read"]["entry_guides"]
    routing = {entry["task"]: entry for entry in report["must_read"]["routing"]}
    assert "frontend/AGENTS.md" in routing["前端视觉"]["verification"]


def test_routing_rows_come_from_the_root_table():
    report = impact.impact(ROOT, ["backend/app/services/snapshot_service.py"])
    routing = {entry["task"]: entry for entry in report["must_read"]["routing"]}
    assert routing["后端业务"]["matched_prefixes"] == ["backend/"]
    assert "backend/AGENTS.md" in routing["后端业务"]["documents"]
    assert "docs/reference/business-constraints.md" in routing["后端业务"]["documents"]


def test_task_only_rows_are_not_matched_by_path():
    report = impact.impact(ROOT, ["docs/reference/logging.md"])
    tasks = {entry["task"] for entry in report["must_read"]["routing"]}
    assert "文档变更" in tasks
    assert "日志与任务记录" not in tasks  # 该行路径前缀为 —，由任务而非路径触发


def test_dash_prefix_yields_no_prefixes(tmp_path):
    """`—` 过滤的独立守门：清空 NO_PREFIX 时本用例会变红（其余用例不会）。"""
    (tmp_path / "AGENTS.md").write_text(
        "## 2. 按任务加载\n\n"
        "| 任务 | 路径前缀 | 默认加载 | 验证入口 |\n"
        "| --- | --- | --- | --- |\n"
        "| 代码审查 | — | x | y |\n",
        encoding="utf-8",
    )
    entries = impact.routing_entries(tmp_path)
    assert entries[0]["prefixes"] == []


def test_missing_routing_table_is_rejected(tmp_path):
    (tmp_path / "AGENTS.md").write_text("## 2. 按任务加载\n\n没有表\n", encoding="utf-8")
    with pytest.raises(ValueError):
        impact.routing_entries(tmp_path)


def test_wrong_header_names_are_rejected(tmp_path):
    """表头校验的独立守门：4 列齐全但列名不符——只有表头校验能拦（列数解包不会失败）。"""
    (tmp_path / "AGENTS.md").write_text(
        "## 2. 按任务加载\n\n"
        "| 任务 | 默认加载 | 验证入口 | 路径前缀 |\n"
        "| --- | --- | --- | --- |\n"
        "| 后端业务 | x | y | `backend/` |\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="表头应为"):
        impact.routing_entries(tmp_path)


def test_short_row_is_rejected(tmp_path):
    """行列数校验的独立守门：表头正确但某行少一列——只有列数校验能拦（表头校验已通过）。"""
    (tmp_path / "AGENTS.md").write_text(
        "## 2. 按任务加载\n\n"
        "| 任务 | 路径前缀 | 默认加载 | 验证入口 |\n"
        "| --- | --- | --- | --- |\n"
        "| 后端业务 | `backend/` | x |\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="行列数不符"):
        impact.routing_entries(tmp_path)


def test_e2e_path_adds_the_e2e_guide():
    report = impact.impact(ROOT, ["frontend/e2e/datepicker-in-dialog.spec.ts"])
    # 前缀层层包含：E2E 路径必须同时给出前端指南与 E2E 指南（根 AGENTS.md §2）。
    assert report["must_read"]["entry_guides"] == ["AGENTS.md", "frontend/AGENTS.md", "frontend/e2e/AGENTS.md"]


@pytest.mark.parametrize("raw", ["../outside.py", "/etc/passwd", "   "])
def test_paths_outside_the_repository_are_rejected(raw):
    with pytest.raises(ValueError):
        impact.normalize(ROOT, raw)


def test_json_output_is_machine_readable():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/impact.py"), "--json", "scripts/verify.py"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["kind"] == "impact"
    assert report["paths"] == ["scripts/verify.py"]
    assert report["required_ci_jobs"] == expected_jobs(["scripts/verify.py"])
    assert report["limitations"]


def test_cli_rejects_escaping_paths():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/impact.py"), "../outside.py"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert "impact failed" in result.stderr
