"""Extract the #1061 context-loading baseline from CodeBuddy session logs.

只读聚合，不导出完整会话：输出原始提示词、匿名样本编号、文档读取区间，以及五类分开标注的度量
（工具返回字符 / 模型上报 input / tokenizer 估算 / 累计输入 / 单次峰值）。Phase 2 复测须用同一脚本。
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

DEFAULT_SESSIONS = Path.home() / ".codebuddy/projects/home-ubuntu-investring"
PROMPT_LIMIT = 2000
DOC_SUFFIXES = (".md",)


def result_text(record: dict) -> str:
    """优先 output.text：providerData.toolResult.content 常是 ~235 字符的截断预览。"""
    output = record.get("output")
    if isinstance(output, dict) and isinstance(output.get("text"), str):
        return output["text"]
    if isinstance(output, str):
        return output
    content = ((record.get("providerData") or {}).get("toolResult") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(output, dict):
        return json.dumps(output, ensure_ascii=False)
    return ""


def call_arguments(record: dict) -> dict:
    raw = record.get("arguments")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def is_doc_call(name: str, arguments: dict, cwd: Path) -> bool:
    """文档口径：Read 仓库内 .md；Grep/Glob 显式以 .md 为目标，或作用域是 docs/ 目录。

    未给 path 的 Grep/Glob 作用域是整个仓库，返回混合内容，不计入文档。
    """
    target = str(arguments.get("file_path") or arguments.get("path") or "")
    pattern = str(arguments.get("pattern") or arguments.get("glob") or "")
    if name == "Read":
        return target.endswith(DOC_SUFFIXES) and _inside(target, cwd)
    if name in {"Grep", "Glob"}:
        if ".md" in target or ".md" in pattern:
            return True
        return target.startswith("docs/") or "/docs/" in target or target.endswith("/docs")
    return False


def _inside(target: str, cwd: Path) -> bool:
    try:
        Path(str(target)).resolve().relative_to(cwd.resolve())
    except (ValueError, OSError):
        return False
    return True


def relative_doc(target: str, cwd: Path) -> str:
    try:
        return Path(str(target)).resolve().relative_to(cwd.resolve()).as_posix()
    except (ValueError, OSError):
        return str(target)


def tokenizer_estimate(texts: list[str]) -> dict:
    """scripts/ 保持 stdlib-only：没有 tiktoken 就明确留空，不伪造 token 数。"""
    try:
        import tiktoken  # noqa: PLC0415
    except ImportError:
        return {"method": None, "tokens": None,
                "reason": "tiktoken unavailable (scripts/ stays stdlib-only); compare characters instead"}
    encoding = tiktoken.get_encoding("o200k_base")
    return {"method": "o200k_base", "tokens": sum(len(encoding.encode(text)) for text in texts),
            "reason": None}


def read_range(arguments: dict) -> dict:
    """offset 缺省按 1 起；limit 缺省表示读到文件末尾。"""
    offset, limit = arguments.get("offset"), arguments.get("limit")
    start = offset if isinstance(offset, int) else 1
    end = start + limit - 1 if isinstance(limit, int) else None
    return {"offset": offset, "limit": limit, "lines": [start, end]}


def summarize(path: Path, sample: str) -> dict:
    prompt = ""
    models: set[str] = set()
    inputs: list[int] = []
    tool_return_chars = 0
    doc_chars = 0
    texts: list[str] = []
    tool_calls = 0
    calls: list[dict] = []
    doc_reads: dict[str, list[dict]] = {}
    denied = 0
    assistant_messages = 0
    last_status = None
    last_output = ""
    cwd = Path("/")
    pending: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("cwd"):
            cwd = Path(record["cwd"])
        kind = record.get("type")
        if kind == "message" and record.get("role") == "user" and not prompt:
            for part in record.get("content") or []:
                if part.get("type") == "input_text":
                    prompt = part.get("text") or ""
                    break
        provider = record.get("providerData") or {}
        if provider.get("requestModelId") or provider.get("model"):
            models.add(provider.get("requestModelId") or provider["model"])
        usage = (record.get("message") or {}).get("usage") or {}
        if isinstance(usage.get("input_tokens"), int):
            inputs.append(usage["input_tokens"])
        if kind == "message" and record.get("role") == "assistant":
            assistant_messages += 1
            last_status = record.get("status")
            last_output = "".join(part.get("text") or "" for part in record.get("content") or []
                                  if part.get("type") == "output_text")
        if kind == "function_call":
            tool_calls += 1
            pending[record.get("callId")] = {"name": record.get("name", ""), "arguments": call_arguments(record)}
        if kind == "function_call_result":
            text = result_text(record)
            texts.append(text)
            tool_return_chars += len(text)
            call = pending.get(record.get("callId"), {"name": record.get("name", ""), "arguments": {}})
            name, arguments = call["name"], call["arguments"]
            status = record.get("status")
            if status != "completed" or text.startswith("Error: Permission"):
                denied += 1
            target = arguments.get("file_path") or arguments.get("path") or arguments.get("pattern") \
                or arguments.get("glob") or ""
            doc = is_doc_call(name, arguments, cwd)
            entry = {"tool": name, "doc": doc, "target": relative_doc(target, cwd) if target else "",
                     "chars": len(text), "status": status}
            entry.update(read_range(arguments) if name == "Read" else {"offset": None, "limit": None, "lines": None})
            calls.append(entry)
            if doc:
                doc_chars += len(text)
                doc_reads.setdefault(entry["target"], []).append(entry)
    return {
        "sample": sample,
        "prompt": prompt[:PROMPT_LIMIT],
        "models": sorted(models),
        "modelCalls": len(inputs),
        "assistantMessages": assistant_messages,
        "completed": last_status == "completed" and bool(last_output),
        "deniedToolResults": denied,
        "toolCalls": tool_calls,
        "toolReturnChars": tool_return_chars,
        "docReturnChars": doc_chars,
        "docShareOfToolReturn": round(doc_chars / tool_return_chars, 4) if tool_return_chars else None,
        "modelReportedInput": {
            "cumulativeInputTokens": sum(inputs),
            "peakInputTokens": max(inputs) if inputs else None,
            "firstCallInputTokens": inputs[0] if inputs else None,
            "calls": len(inputs),
        },
        "tokenizerEstimate": tokenizer_estimate(texts),
        "calls": calls,
        "docReads": doc_reads,
    }


def sample_id(path: Path) -> str:
    return "S-" + hashlib.sha256(path.stem.encode()).hexdigest()[:8]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate CodeBuddy session logs into the #1061 baseline record.")
    parser.add_argument("--sessions", default=str(DEFAULT_SESSIONS), help="session jsonl 目录")
    parser.add_argument("--model", help="只保留出现过该 requestModelId 的会话")
    parser.add_argument("--sample", help="只输出该匿名样本编号（Phase 2 复测对照用）")
    parser.add_argument("--min-chars", type=int, default=0, help="只保留工具返回字符不少于该值的会话")
    parser.add_argument("--show-session-ids", action="store_true", help="输出样本编号到会话文件的映射（仅本机核对用）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)
    directory = Path(args.sessions).expanduser()
    if not directory.is_dir():
        print(f"session directory not found: {directory}", file=sys.stderr)
        return 2
    reports = []
    for path in sorted(directory.glob("*.jsonl")):
        if path.stat().st_size == 0:
            continue
        report = summarize(path, sample_id(path))
        if args.model and args.model not in report["models"]:
            continue
        if args.sample and report["sample"] != args.sample:
            continue
        if report["toolReturnChars"] < args.min_chars:
            continue
        if args.show_session_ids:
            report["sessionFile"] = path.name
        reports.append(report)
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
        return 0
    for report in reports:
        print(f"{report['sample']}  models={','.join(report['models']) or '-'}  calls={report['modelCalls']}  "
              f"toolChars={report['toolReturnChars']}  docChars={report['docReturnChars']}  "
              f"peak={report['modelReportedInput']['peakInputTokens']}  "
              f"cumulative={report['modelReportedInput']['cumulativeInputTokens']}  "
              f"denied={report['deniedToolResults']}  completed={report['completed']}")
        print(f"  prompt: {report['prompt'][:120]}")
        if args.show_session_ids:
            print(f"  session: {report.get('sessionFile')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
