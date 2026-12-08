import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "extract_context_baseline.py"
SPEC = importlib.util.spec_from_file_location("extract_context_baseline", SCRIPT)
baseline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(baseline)

CWD = "/home/ubuntu/investring"


def _write(tmp_path, records):
    path = tmp_path / "session.jsonl"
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


def test_read_range_defaults_offset_to_one_and_open_end():
    assert baseline.read_range({"offset": 70, "limit": 30})["lines"] == [70, 99]
    assert baseline.read_range({"limit": 25})["lines"] == [1, 25]
    assert baseline.read_range({"offset": 385})["lines"] == [385, None]
    assert baseline.read_range({})["lines"] == [1, None]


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
    assert report["completed"] is True
    assert report["modelReportedInput"]["cumulativeInputTokens"] == 30000
    assert report["modelReportedInput"]["peakInputTokens"] == 20000
    assert report["modelReportedInput"]["firstCallInputTokens"] == 10000
    assert report["tokenizerEstimate"]["method"] is None
    assert report["docReads"]["AGENTS.md"][0]["lines"] == [40, 64]


def test_summarize_marks_incomplete_session(tmp_path):
    path = _write(tmp_path, [
        {"type": "message", "role": "user", "cwd": CWD, "content": [{"type": "input_text", "text": "任务"}]},
        _assistant(100, text="", status="incomplete"),
    ])
    assert baseline.summarize(path, "S-test")["completed"] is False


def test_summarize_skips_malformed_lines(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text("not json\n" + json.dumps(_assistant(10)) + "\n", encoding="utf-8")
    assert baseline.summarize(path, "S-test")["modelCalls"] == 1
