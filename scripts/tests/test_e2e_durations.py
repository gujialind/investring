# scripts/e2e_durations.py 的单测（issue #1190 Phase 0）。
# 与 test_e2e_flaky_summary.py 同构：合成 JSON fixture 是「Playwright JSON reporter 形态
# 不变」这条外部假设的登记处，Playwright 升级后先跑这里（比人肉实跑一整轮便宜）。
# 重点固定的三件事：跳过用例不进时长、重试耗时单列、形态守卫不一致必须响亮失败
# （一张会误导调参的空表比崩掉更坏）。
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import e2e_durations


def entry(project, status, results):
    """results: [(status, duration_ms), ...]；tests[] 刻意不放 title（#402 形态）。"""
    return {
        "projectName": project,
        "status": status,
        "results": [
            {"status": result, "duration": duration, "annotations": []}
            for result, duration in results
        ],
    }


def spec_node(title, tests):
    return {"title": title, "ok": True, "id": "x", "tags": [], "tests": tests,
            "file": "e2e/demo.spec.ts", "line": 42, "column": 1}


def report(specs, stats):
    suite = {"title": "e2e/demo.spec.ts", "file": "e2e/demo.spec.ts", "line": 1,
             "column": 1, "suites": [{"title": "分组", "specs": specs}]}
    return {"config": {}, "suites": [suite], "stats": stats}


def stats(expected=0, unexpected=0, flaky=0, skipped=0, duration=1):
    return {"expected": expected, "unexpected": unexpected, "flaky": flaky,
            "skipped": skipped, "startTime": "t", "duration": duration}


def run(tmp_path, data, capsys, argv=None):
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    e2e_durations.main(["--input", str(raw)] + (argv or []))
    return capsys.readouterr().out


def test_per_project_totals_and_parallelism(tmp_path, capsys):
    data = report(
        [
            spec_node("A", [entry("chromium", "expected", [("passed", 1000)])]),
            spec_node("B", [entry("chromium", "expected", [("passed", 3000)])]),
            spec_node("C", [entry("mobile", "expected", [("passed", 2000)])]),
        ],
        stats(expected=3, duration=3000),
    )
    payload = json.loads(run(tmp_path, data, capsys, ["--format", "json"]))
    assert payload["projects"]["chromium"]["duration"] == 4000
    assert payload["projects"]["mobile"]["duration"] == 2000
    assert payload["total"]["duration"] == 6000
    assert payload["parallelism"] == pytest.approx(2.0)


def test_skipped_tests_do_not_enter_timing(tmp_path, capsys):
    data = report(
        [
            spec_node("A", [entry("chromium", "expected", [("passed", 1000)])]),
            spec_node("B", [entry("chromium", "skipped", [("skipped", 0)])]),
        ],
        stats(expected=1, skipped=1),
    )
    payload = json.loads(run(tmp_path, data, capsys, ["--format", "json"]))
    chromium = payload["projects"]["chromium"]
    assert (chromium["total"], chromium["skipped"], chromium["timed"]) == (2, 1, 1)
    assert chromium["duration"] == 1000
    assert chromium["p50"] == 1000, "跳过用例不得稀释分位数"


def test_retry_uses_last_result_and_is_reported_separately(tmp_path, capsys):
    data = report(
        [spec_node("A", [entry("mobile", "flaky",
                               [("failed", 5000), ("passed", 1000)])])],
        stats(flaky=1),
    )
    payload = json.loads(run(tmp_path, data, capsys, ["--format", "json"]))
    mobile = payload["projects"]["mobile"]
    assert mobile["duration"] == 1000, "用例时间取 results[-1]，不能累加失败尝试"
    assert mobile["retried"] == 1
    assert payload["retry_duration_ms"] == 5000


def test_projects_filter_and_setup_excluded_by_default(tmp_path, capsys):
    data = report(
        [
            spec_node("A", [entry("setup", "expected", [("passed", 900)])]),
            spec_node("B", [entry("chromium", "expected", [("passed", 1000)])]),
        ],
        stats(expected=2),
    )
    out = run(tmp_path, data, capsys)
    assert "chromium" in out
    assert "setup" not in out, "默认表不含 setup（登录一次的一次性成本，不是用例耗时）"


def test_projects_duplicates_are_deduped(tmp_path, capsys):
    """#1192 评审 S1：重复项不能打出重复行，且行序按用户给的顺序。

    只断言 JSON 是假测：`projects` 取自字典、`emit_json` 又 `sort_keys=True`，
    把去重整段换回 `deduped = requested` 后 JSON 侧完全看不出差别（复审 head dbd81a8c
    的结论）。真正的区分点是 markdown 的行数与行序。
    """
    data = report(
        [
            spec_node("A", [entry("chromium", "expected", [("passed", 1000)])]),
            spec_node("B", [entry("mobile", "expected", [("passed", 3000)])]),
        ],
        stats(expected=2, duration=2000),
    )
    out = run(tmp_path, data, capsys,
              ["--projects", "chromium, chromium,chromium,mobile,chromium"])
    rows = [
        line.split("|")[1].strip()
        for line in out.splitlines()
        if line.startswith("| ")
        and not line.startswith(("| project", "| ---", "| **合计**"))
    ]
    assert out.count("| chromium |") == 1, "去重失效时会打出重复行、占比与合计互相矛盾"
    assert rows == ["chromium", "mobile"], "去重必须保序（JSON 的 dict + sort_keys 掩盖了这半）"


def test_empty_projects_list_fails(tmp_path):
    """#1192 评审 S1：空过滤器必须非 0 退出，不能打一张全 0 的空表。"""
    data = report([spec_node("A", [entry("chromium", "expected", [("passed", 1000)])])],
                  stats(expected=1))
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(raw), "--projects", " , "])
    assert "--projects" in str(exc.value)


def test_unknown_project_filter_fails(tmp_path, capsys):
    data = report([spec_node("A", [entry("chromium", "expected", [("passed", 1000)])])],
                  stats(expected=1))
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(raw), "--projects", "webkit"])
    assert "webkit" in str(exc.value)


def test_stats_total_mismatch_fails(tmp_path):
    data = report([spec_node("A", [entry("chromium", "expected", [("passed", 1000)])])],
                  stats(expected=2))
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(raw)])
    assert "形态" in str(exc.value)


def test_flaky_count_mismatch_fails(tmp_path):
    data = report([spec_node("A", [entry("chromium", "expected", [("passed", 1000)])])],
                  stats(expected=1, flaky=1))
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(raw)])
    assert "flaky" in str(exc.value)


def test_empty_report_fails(tmp_path):
    data = report([], stats())
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(raw)])
    assert "0 条" in str(exc.value)


def test_missing_input_fails(tmp_path):
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(tmp_path / "absent.json")])
    assert "未找到" in str(exc.value)


def test_missing_stats_fails(tmp_path):
    data = {"suites": [{"title": "分组", "specs": [
        spec_node("A", [entry("chromium", "expected", [("passed", 1000)])])]}]}
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        e2e_durations.main(["--input", str(raw)])
    assert "stats" in str(exc.value)
