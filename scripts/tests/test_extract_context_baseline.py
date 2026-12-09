import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "extract_context_baseline.py"
SPEC = importlib.util.spec_from_file_location("extract_context_baseline", SCRIPT)
baseline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(baseline)

CWD = "/home/ubuntu/investring"


def _write(tmp_path, records, name="session.jsonl"):
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
                    encoding="utf-8")
    return path


def _call(call_id, name, arguments):
    return {"type": "function_call", "callId": call_id, "name": name, "arguments": json.dumps(arguments),
            "cwd": CWD}


def _result(call_id, name, text, status="completed", preview=None):
    record = {"type": "function_call_result", "callId": call_id, "name": name, "status": status,
              "output": {"type": "text", "text": text}, "cwd": CWD}
    if preview is not None:
        record["providerData"] = {"toolResult": {"content": preview}}
    return record


def _assistant(input_tokens, text="done", status="completed"):
    return {"type": "message", "role": "assistant", "status": status, "cwd": CWD,
            "providerData": {"requestModelId": "hy4flash-free"},
            "message": {"usage": {"input_tokens": input_tokens}},
            "content": [{"type": "output_text", "text": text}]}


def test_result_text_prefers_full_output_over_truncated_preview():
    record = _result("c1", "Read", "x" * 9000, preview="x" * 235)
    assert len(baseline.result_text(record)) == 9000


def test_result_text_falls_back_to_tool_result_content():
    record = {"type": "function_call_result", "providerData": {"toolResult": {"content": "fallback"}}}
    assert baseline.result_text(record) == "fallback"


def test_is_doc_call_only_for_markdown_targets():
    cwd = Path(CWD)
    assert baseline.is_doc_call("Read", {"file_path": f"{CWD}/AGENTS.md"}, cwd)
    assert not baseline.is_doc_call("Read", {"file_path": f"{CWD}/backend/app/main.py"}, cwd)
    assert not baseline.is_doc_call("Read", {"file_path": "/tmp/elsewhere/AGENTS.md"}, cwd)
    assert baseline.is_doc_call("Grep", {"pattern": "rule-", "path": "docs/reference"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.py"}, cwd)
    assert not baseline.is_doc_call("Grep", {"pattern": "SNAPSHOT_NOT_CONTINUOUS"}, cwd)


def test_is_doc_call_ignores_grep_pattern_as_file_filter():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Grep", {"pattern": r"\.md\b", "path": "backend/app"}, cwd)
    assert baseline.is_doc_call("Glob", {"pattern": "docs/**/*.md"}, cwd)


def test_is_doc_call_honors_grep_glob_file_filter():
    cwd = Path(CWD)
    assert baseline.is_doc_call("Grep", {"path": ".", "glob": "**/*.md"}, cwd)
    assert baseline.is_doc_call("Grep", {"path": "backend/app", "glob": "docs/**"}, cwd)
    assert not baseline.is_doc_call("Grep", {"path": "docs", "glob": "*.py"}, cwd)
    assert not baseline.is_doc_call("Grep", {"path": "backend/app", "glob": "*handler*"}, cwd)
    assert baseline.is_doc_call("Grep", {"path": ".", "glob": "*.{md,txt}"}, cwd)


def test_is_doc_call_applies_extension_override_to_glob():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Glob", {"path": "docs", "pattern": "**/*.py"}, cwd)
    assert not baseline.is_doc_call("Glob", {"path": "docs", "pattern": "**/*.{py,txt}"}, cwd)
    assert not baseline.is_doc_call("Grep", {"path": "docs", "glob": "docs/**/*.py"}, cwd)
    assert baseline.is_doc_call("Glob", {"path": "docs", "pattern": "**/*"}, cwd)
    assert baseline.is_doc_call("Glob", {"pattern": "**/*.{md,markdown}"}, cwd)
    assert baseline.is_doc_call("Read", {"file_path": f"{CWD}/README.MD"}, cwd)


def test_is_doc_call_handles_brace_expansion_and_docs_scope():
    cwd = Path(CWD)
    assert baseline.is_doc_call("Grep", {"path": "docs", "glob": "*documentation*"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "{..,docs}/**/*.md"}, cwd)
    # 花括号前导段无法静态解析：按保守口径不计入（宁可少计，不能把越界内容计成文档）
    assert not baseline.is_doc_call("Glob", {"pattern": "{docs,src}/**"}, cwd)


def test_summarize_counts_recovered_results(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        {"type": "function_call_result", "callId": "missing", "name": "Read", "status": "completed",
         "cwd": CWD, "arguments": json.dumps({"file_path": "AGENTS.md"}),
         "output": {"type": "text", "text": "d" * 500}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["recoveredResults"] == 1
    assert report["unmatchedResults"] == 0
    assert report["docReturnChars"] == 500


def test_is_doc_call_anchors_markdown_suffix():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Grep", {"path": "backend/app/notes.mdx"}, cwd)
    assert not baseline.is_doc_call("Grep", {"path": "backend/app/checksums.md5"}, cwd)
    assert baseline.is_doc_call("Grep", {"path": "backend/AGENTS.md"}, cwd)
    # docs/ 作用域下的调用一律计入：返回内容就是文档内容，与具体扩展名无关。
    assert baseline.is_doc_call("Grep", {"path": "docs/notes.mdx"}, cwd)


def test_is_doc_call_accepts_bare_docs_directory():
    cwd = Path(CWD)
    assert baseline.is_doc_call("Grep", {"path": "docs"}, cwd)
    assert baseline.is_doc_call("Grep", {"path": "docs/"}, cwd)
    assert baseline.is_doc_call("Grep", {"path": "/home/ubuntu/investring/docs"}, cwd)


def test_is_doc_call_returns_false_without_known_cwd():
    assert not baseline.is_doc_call("Read", {"file_path": f"{CWD}/AGENTS.md"}, None)


def test_is_doc_call_rejects_out_of_repo_grep_and_glob():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Grep", {"path": "/tmp/other-repo/docs"}, cwd)
    assert not baseline.is_doc_call("Grep", {"path": "/home/user/notes.md"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.md", "path": "/tmp/other-repo"}, cwd)


def test_is_doc_call_rejects_home_relative_targets():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Read", {"file_path": "~/notes.md"}, cwd)
    assert not baseline.is_doc_call("Grep", {"path": "~/docs"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.md", "path": "~/docs"}, cwd)


def test_is_doc_call_classifies_on_normalized_path():
    """docs/../src 解析后不在 docs 下，不得按原始字符串算作文档。"""
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Grep", {"path": "docs/../src"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.py", "path": "docs/../src"}, cwd)
    assert baseline.is_doc_call("Grep", {"path": "docs/reference"}, cwd)


def test_permission_denial_requires_error_shaped_output():
    assert baseline.is_permission_denial("Error: Permission to use Read has been denied")
    assert baseline.is_permission_denial("Error: something\nPermission to use Grep was denied")
    assert not baseline.is_permission_denial("文档正文引用：Permission to use Read has been denied")


def test_read_range_rejects_non_positive_and_boolean_values():
    assert baseline.read_range({"offset": 0, "limit": 0})["lines"] == [1, None]
    assert baseline.read_range({"offset": -5, "limit": -3})["lines"] == [1, None]
    assert baseline.read_range({"offset": True, "limit": True})["lines"] == [1, None]
    assert baseline.read_range({"offset": 70, "limit": 30})["lines"] == [70, 99]


def test_is_doc_call_rejects_escaping_glob_pattern_with_in_repo_path():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Glob", {"pattern": "../../**/*.md", "path": "docs"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "/etc/**/*.md", "path": "docs"}, cwd)
    # 通配之后的 .. 无法静态验证，一律按可能越界处理
    assert not baseline.is_doc_call("Glob", {"pattern": "*/../../*.md", "path": "docs"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "docs/*/../../*.md", "path": "docs"}, cwd)
    # 解析后仍落在仓库内的相对模式照常计入
    assert baseline.is_doc_call("Glob", {"pattern": "../*.md", "path": "docs/reference"}, cwd)


def test_summarize_classifies_with_call_time_cwd(tmp_path):
    """会话中途切换 cwd 时，调用必须按其发生时的 cwd 判定。"""
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        {"type": "function_call", "callId": "c1", "name": "Read", "cwd": CWD,
         "arguments": json.dumps({"file_path": "AGENTS.md"})},
        {"type": "message", "role": "assistant", "cwd": "/tmp/other-repo", "content": []},
        {"type": "function_call_result", "callId": "c1", "name": "Read", "status": "completed",
         "cwd": "/tmp/other-repo", "output": {"type": "text", "text": "d" * 1000}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["docReturnChars"] == 1000
    assert report["docReads"]["AGENTS.md"][0]["chars"] == 1000


def test_is_doc_call_normalizes_glob_pattern_docs_scope():
    cwd = Path(CWD)
    assert baseline.is_doc_call("Glob", {"pattern": "docs/**"}, cwd)
    assert not baseline.is_doc_call("Glob", {"path": ".", "pattern": "docs/../src/**"}, cwd)
    assert baseline.is_doc_call("Glob", {"path": ".", "pattern": "docs/reference/**"}, cwd)


def test_is_doc_call_counts_docs_scoped_glob_pattern():
    cwd = Path(CWD)
    assert baseline.is_doc_call("Glob", {"pattern": "docs/**"}, cwd)


def test_is_doc_call_rejects_out_of_repo_glob_pattern_without_path():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Glob", {"pattern": "/tmp/other-repo/docs/**"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "../docs/**/*.md"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "/tmp/elsewhere/README.md"}, cwd)
    assert baseline.is_doc_call("Glob", {"pattern": "docs/**/*.md"}, cwd)


def test_is_doc_call_anchors_glob_markdown_suffix():
    cwd = Path(CWD)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.mdx"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.md.bak"}, cwd)
    assert not baseline.is_doc_call("Glob", {"pattern": "**/*.md~"}, cwd)
    assert not baseline.is_doc_call("Glob", {"path": "backend/app/README.md.bak"}, cwd)
    assert baseline.is_doc_call("Glob", {"pattern": "**/*.md"}, cwd)
    assert baseline.is_doc_call("Glob", {"path": "backend/AGENTS.md"}, cwd)


def test_result_text_tolerates_non_dict_provider_data():
    record = {"type": "function_call_result", "providerData": "not-a-dict",
              "output": {"type": "list"}}
    assert baseline.result_text(record) == json.dumps(record["output"], ensure_ascii=False)


def test_summarize_tolerates_non_string_text_fields(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD,
         "content": [{"type": "input_text", "text": {"nested": 1}}]},
        {"type": "message", "role": "assistant", "cwd": CWD, "status": "completed",
         "content": [{"type": "output_text", "text": 42}]},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["prompt"] == ""
    assert report["completed"] is False


def test_read_range_defaults_offset_to_one_and_open_end():
    assert baseline.read_range({"offset": 70, "limit": 30})["lines"] == [70, 99]
    assert baseline.read_range({"limit": 25})["lines"] == [1, 25]
    assert baseline.read_range({"offset": 385})["lines"] == [385, None]
    assert baseline.read_range({})["lines"] == [1, None]


def test_summarize_skips_boolean_input_tokens(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "assistant", "cwd": CWD, "status": "completed",
         "providerData": {"requestModelId": "m"}, "message": {"usage": {"input_tokens": True}},
         "content": [{"type": "output_text", "text": "done"}]},
        _assistant(5000),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["modelCalls"] == 1
    assert report["modelReportedInput"]["cumulativeInputTokens"] == 5000


def test_summarize_counts_model_usage_raw_prompt_tokens(tmp_path):
    """无工具调用的那一轮只落 model-usage + rawUsage（#1072）：必须计入，且它是真正的首轮。"""
    path = _write(tmp_path, [
        {"type": "model-usage", "cwd": CWD,
         "providerData": {"requestModelId": "hy4flash-free", "rawUsage": {"prompt_tokens": 10448}}},
        _assistant(15427),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["modelReportedInput"]["firstCallInputTokens"] == 10448
    assert report["modelReportedInput"]["cumulativeInputTokens"] == 10448 + 15427
    assert report["modelReportedInput"]["calls"] == 2
    assert report["modelCalls"] == 2


def test_summarize_does_not_double_count_usage_and_raw_usage(tmp_path):
    """同一条记录两者都有（实测同值）时只计一次，否则累计与调用次数被撑大（#1072）。"""
    path = _write(tmp_path, [
        {"type": "message", "role": "assistant", "cwd": CWD, "status": "completed",
         "providerData": {"requestModelId": "m", "rawUsage": {"prompt_tokens": 7000}},
         "message": {"usage": {"input_tokens": 7000}},
         "content": [{"type": "output_text", "text": "done"}]},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["modelReportedInput"]["firstCallInputTokens"] == 7000
    assert report["modelReportedInput"]["cumulativeInputTokens"] == 7000
    assert report["modelReportedInput"]["calls"] == 1


def test_summarize_keeps_integer_zero_call_id(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        _call(0, "Read", {"file_path": f"{CWD}/AGENTS.md"}),
        _result(0, "Read", "d" * 1500),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["docReturnChars"] == 1500
    assert "AGENTS.md" in report["docReads"]


def test_summarize_counts_malformed_arguments(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        {"type": "function_call", "callId": "c1", "name": "Read", "cwd": CWD, "arguments": "{not json"},
        _result("c1", "Read", "d" * 100),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["malformedArguments"] == 1
    assert report["docReturnChars"] == 0  # 口径失真可被消费方识别


def test_summarize_treats_relative_cwd_as_unknown(tmp_path):
    """相对 cwd 会随调用目录漂移，必须按未知处理（cwdKnown=false）。"""
    path = _write(tmp_path, [
        {"type": "function_call", "callId": "c1", "name": "Read", "cwd": "investring",
         "arguments": json.dumps({"file_path": "AGENTS.md"})},
        {"type": "function_call_result", "callId": "c1", "name": "Read", "status": "completed",
         "cwd": "investring", "output": {"type": "text", "text": "d" * 2000}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["cwdKnown"] is False
    assert report["docReturnChars"] == 0


def test_summarize_counts_unmatched_results(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        {"type": "function_call_result", "callId": "missing", "status": "completed", "cwd": CWD,
         "output": {"type": "text", "text": "d" * 100}},
        {"type": "function_call_result", "callId": "missing2", "name": "Read", "status": "completed",
         "cwd": CWD, "output": {"type": "text", "text": "d" * 100}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["unmatchedResults"] == 2  # 无 name 与"有 name 但无 arguments"都要计数


def test_export_target_redacts_out_of_repo_paths():
    cwd = Path(CWD)
    assert baseline.export_target(f"{CWD}/AGENTS.md", cwd) == "AGENTS.md"
    assert baseline.export_target("/home/ubuntu/.codebuddy/memory.md", cwd) == "<out-of-repo>"
    assert baseline.export_target("~/notes.md", cwd) == "<out-of-repo>"
    assert baseline.export_target("", cwd) == ""


def test_sample_id_is_stable_and_distinct():
    assert baseline.sample_id(Path("a.jsonl")) == baseline.sample_id(Path("a.jsonl"))
    assert baseline.sample_id(Path("a.jsonl")) != baseline.sample_id(Path("b.jsonl"))
    assert baseline.sample_id(Path("a.jsonl")).startswith("S-")


def test_summarize_separates_the_five_metrics(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD,
         "content": [{"type": "input_text", "text": "分析快照"}]},
        _assistant(10000, text=""),
        _call("c1", "Read", {"file_path": f"{CWD}/AGENTS.md", "offset": 40, "limit": 25}),
        _result("c1", "Read", "d" * 5000, preview="d" * 235),
        _call("c2", "Read", {"file_path": f"{CWD}/backend/app/main.py"}),
        _result("c2", "Read", "s" * 1000),
        _call("c3", "Read", {"file_path": "/home/ubuntu/.codebuddy/memory.md"}),
        _result("c3", "Read", "Error: Permission to use Read has been denied", status="incomplete"),
        _assistant(20000),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["prompt"] == "分析快照"
    assert report["models"] == ["hy4flash-free"]
    assert report["toolReturnChars"] == 6000 + len("Error: Permission to use Read has been denied")
    assert report["docReturnChars"] == 5000
    assert report["deniedToolResults"] == 1
    assert report["failedToolResults"] == 0
    assert report["completed"] is True
    assert report["modelReportedInput"]["cumulativeInputTokens"] == 30000
    assert report["modelReportedInput"]["peakInputTokens"] == 20000
    assert report["modelReportedInput"]["firstCallInputTokens"] == 10000
    assert report["tokenizerEstimate"]["method"] is None
    assert report["tokenizerEstimate"]["tokens"] is None
    assert report["docReads"]["AGENTS.md"][0]["lines"] == [40, 64]


def test_summarize_separates_permission_denial_from_other_failures(tmp_path):
    path = _write(tmp_path, [
        _call("c1", "Read", {"file_path": f"{CWD}/AGENTS.md"}),
        _result("c1", "Read", "Error: Permission to use Read has been denied", status="incomplete"),
        _call("c2", "Grep", {"pattern": "x", "path": "docs"}),
        _result("c2", "Grep", "Error: request timed out", status="incomplete"),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["deniedToolResults"] == 1
    assert report["failedToolResults"] == 1


def test_summarize_does_not_count_status_less_results_as_failures(tmp_path):
    path = _write(tmp_path, [
        _call("c1", "Read", {"file_path": f"{CWD}/AGENTS.md"}),
        {"type": "function_call_result", "callId": "c1", "name": "Read", "cwd": CWD,
         "output": {"type": "text", "text": "d" * 100}},
        _call("c2", "Read", {"file_path": f"{CWD}/AGENTS.md"}),
        _result("c2", "Read", "Error: Permission to use Read has been denied", status="completed"),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["failedToolResults"] == 0
    assert report["deniedToolResults"] == 1  # 拒绝文本即使 status=completed 也要计数


def test_summarize_does_not_classify_docs_without_known_cwd(tmp_path):
    path = _write(tmp_path, [
        {"type": "function_call", "callId": "c1", "name": "Read",
         "arguments": json.dumps({"file_path": "/home/ubuntu/investring/AGENTS.md"})},
        {"type": "function_call_result", "callId": "c1", "name": "Read", "status": "completed",
         "output": {"type": "text", "text": "d" * 4000}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["docReturnChars"] == 0
    assert report["toolReturnChars"] == 4000
    assert report["cwdKnown"] is False  # 文档口径不可解析，消费方应据此丢弃该样本
    assert report["docShareOfToolReturn"] is None  # 未知不得报成确认的 0


def test_summarize_marks_known_cwd(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        _call("c1", "Read", {"file_path": f"{CWD}/AGENTS.md"}),
        _result("c1", "Read", "d" * 100),
    ])
    assert baseline.summarize(path, "S-test")["cwdKnown"] is True


def test_summarize_classifies_calls_seen_before_first_cwd_record(tmp_path):
    """cwd 必须预扫确定：先于首条 cwd 记录出现的调用不得被静默漏算。"""
    path = _write(tmp_path, [
        {"type": "function_call", "callId": "c1", "name": "Read",
         "arguments": json.dumps({"file_path": f"{CWD}/AGENTS.md"})},
        {"type": "function_call_result", "callId": "c1", "name": "Read", "status": "completed",
         "output": {"type": "text", "text": "d" * 3000}},
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["cwdKnown"] is True
    assert report["docReturnChars"] == 3000
    assert "AGENTS.md" in report["docReads"]


def test_summarize_does_not_misattribute_calls_without_call_id(tmp_path):
    """callId 缺失的调用不得写进 pending，否则后续同缺 callId 的结果会错配到无关调用。"""
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        {"type": "function_call", "callId": None, "name": "Grep", "cwd": CWD,
         "arguments": json.dumps({"path": "docs"})},
        {"type": "function_call", "callId": None, "name": "Read", "cwd": CWD,
         "arguments": json.dumps({"file_path": f"{CWD}/backend/app/main.py"})},
        {"type": "function_call_result", "callId": None, "name": "Read", "status": "completed", "cwd": CWD,
         "arguments": json.dumps({"file_path": f"{CWD}/AGENTS.md"}),
         "output": {"type": "text", "text": "d" * 2000}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["docReturnChars"] == 2000
    assert "AGENTS.md" in report["docReads"]


def test_summarize_resolves_relative_paths_against_session_cwd(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        _call("c1", "Read", {"file_path": "docs/reference/business-constraints.md"}),
        _result("c1", "Read", "d" * 3000),
    ])
    report = baseline.summarize(path, "S-test")
    assert report["docReturnChars"] == 3000
    assert "docs/reference/business-constraints.md" in report["docReads"]


def test_summarize_marks_incomplete_session(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": [{"type": "input_text", "text": "任务"}]},
        _assistant(100, text="", status="incomplete"),
    ])
    assert baseline.summarize(path, "S-test")["completed"] is False


def test_sanitize_replaces_lone_surrogates():
    assert baseline.safe_text("ok\ud800") == "ok?"
    payload = baseline.sanitize({"a": ["x\ud800"], "b": 1, "c": {"d": "y\udfff"}})
    assert payload == {"a": ["x?"], "b": 1, "c": {"d": "y?"}}
    json.dumps(payload, ensure_ascii=False)  # 不再抛 UnicodeEncodeError


def test_summarize_skips_lines_with_oversized_integer_literals(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text('{"type": "message", "n": ' + "9" * 5000 + '}\n'
                    + json.dumps(_assistant(10)) + "\n", encoding="utf-8")
    report = baseline.summarize(path, "S-test")
    assert report["skippedLines"] == 1
    assert report["modelCalls"] == 1


def test_summarize_skips_deeply_nested_lines(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text("[" * 100000 + "\n" + json.dumps(_assistant(10)) + "\n", encoding="utf-8")
    report = baseline.summarize(path, "S-test")
    assert report["skippedLines"] == 1
    assert report["modelCalls"] == 1


def test_summarize_skips_malformed_and_non_dict_lines(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text("not json\n[1, 2, 3]\n" + json.dumps(_assistant(10)) + "\n", encoding="utf-8")
    report = baseline.summarize(path, "S-test")
    assert report["modelCalls"] == 1
    assert report["skippedLines"] == 2


def test_result_text_serializes_dict_output_before_truncated_preview():
    record = {"type": "function_call_result", "output": {"type": "list", "items": ["a", "b"]},
              "providerData": {"toolResult": {"content": "x" * 235}}}
    text = baseline.result_text(record)
    assert text == json.dumps(record["output"], ensure_ascii=False)
    assert text != "x" * 235


def test_summarize_recovers_arguments_from_result_when_call_missing(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": []},
        {"type": "function_call_result", "callId": "missing", "name": "Read", "status": "completed",
         "cwd": CWD, "arguments": json.dumps({"file_path": "AGENTS.md"}),
         "output": {"type": "text", "text": "d" * 2000}},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["docReturnChars"] == 2000
    assert report["docReads"]["AGENTS.md"][0]["lines"] == [1, None]


def test_summarize_tolerates_unexpected_shapes(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": "纯字符串内容"},
        {"type": "message", "role": "assistant", "cwd": CWD, "status": "completed",
         "providerData": "not-a-dict", "message": "not-a-dict", "content": "not-a-list"},
    ])
    report = baseline.summarize(path, "S-test")
    assert report["modelCalls"] == 0
    assert report["completed"] is False
