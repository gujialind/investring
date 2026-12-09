"""Extract the #1061 context-loading baseline from CodeBuddy session logs.

只读聚合，不导出完整会话：输出原始提示词、匿名样本编号、文档读取区间，以及分开标注的度量
（工具返回字符 / 模型上报 input / tokenizer 估算 / 累计输入 / 单次峰值）。Phase 2 复测须用同一脚本。

口径要点：
- 工具返回字符取 `function_call_result.output.text`（`providerData.toolResult.content` 常是截断预览）。
- 文档口径：Read 仓库内 `.md`；Grep 以 `path` 判定（`pattern` 是搜索正则，不是文件过滤器；
  给了 `glob` 时以 `glob` 为准，只有筛到 `.md` 或 `docs` 目录才算文档返回）；
  Glob 以 `glob`/`pattern` 判定；作用域为 `docs` 目录也算。未给 `path` 的 Grep 不计入；
  未给 `path` 且模式为绝对路径或含 `..` 的 Glob 不计入（必然越出仓库）。
- 相对路径一律相对会话 `cwd` 解析，保证在任何工作目录运行得到同一结果；`cwd` 全程未知时
  `cwdKnown=false`，文档指标一律 0（不是"确认为零"），消费方应丢弃该样本。
- tokenizer 估算恒为 `null`：`scripts/` 保持 stdlib-only（ci.yml 约定），不引入 tiktoken。
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_SESSIONS = Path.home() / ".codebuddy/projects/home-ubuntu-investring"
PROMPT_LIMIT = 2000
MARKDOWN = re.compile(r"\.(?:md|markdown)(?![.\w~-])", re.IGNORECASE)
BRACE_MARKDOWN = re.compile(r"\{[^}]*\b(?:md|markdown)\b[^}]*\}", re.IGNORECASE)
EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,10})(?![.\w~-])")
BRACE_EXTENSION = re.compile(r"\.\{([^}]*)\}")
BRACE_ESCAPE = re.compile(r"\{[^}]*\.\.[^}]*\}")
MARKDOWN_SUFFIXES = (".md", ".markdown")


def markdown_filter(text: str) -> bool:
    """模式是否筛到 Markdown（含 `*.{md,txt}` 这类花括号展开）。"""
    return MARKDOWN.search(text) is not None or BRACE_MARKDOWN.search(text) is not None


def filters_non_markdown(pattern: str) -> bool:
    """模式带明确扩展名过滤且不含 Markdown（例如 `**/*.py`）：返回内容不是文档。

    只看最后一段（文件名部分），避免把 `docs/v1.2/**` 的 `.2` 当成扩展名过滤。
    """
    tail = pattern.rsplit("/", 1)[-1]
    extensions = {match.group(1).lower() for match in EXTENSION.finditer(tail)}
    for brace in BRACE_EXTENSION.finditer(tail):
        extensions.update(part.strip().lower() for part in brace.group(1).split(",") if part.strip())
    return bool(extensions) and not markdown_filter(tail)


def safe_text(text: str) -> str:
    """孤立代理字符（截断预览里常见）会让 UTF-8 输出抛 UnicodeEncodeError；统一替换掉。"""
    return text.encode("utf-8", "replace").decode("utf-8")


def sanitize(value):
    """导出前递归清洗字符串，保证 --json 与文本输出都能安全写进 UTF-8。"""
    if isinstance(value, str):
        return safe_text(value)
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    if isinstance(value, dict):
        return {sanitize(key): sanitize(item) for key, item in value.items()}
    return value


def result_text(record: dict) -> str:
    """优先 output.text：providerData.toolResult.content 常是 ~235 字符的截断预览。

    output 是 dict 但没有字符串 text 时，先整体序列化（信息更全），截断预览只作最后兜底。
    """
    output = record.get("output")
    if isinstance(output, dict) and isinstance(output.get("text"), str):
        return output["text"]
    if isinstance(output, str):
        return output
    if isinstance(output, (dict, list)):
        return json.dumps(output, ensure_ascii=False)
    provider = record.get("providerData")
    tool_result = provider.get("toolResult") if isinstance(provider, dict) else None
    content = tool_result.get("content") if isinstance(tool_result, dict) else None
    if isinstance(content, str):
        return content
    return ""


def arguments_malformed(record: dict) -> bool:
    """arguments 存在但无法解成 dict：这类记录会让文档口径与读取区间静默失真。"""
    raw = record.get("arguments")
    if isinstance(raw, dict) or raw is None:
        return False
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            return True
        return not isinstance(parsed, dict)
    return True


def call_arguments(record: dict) -> dict:
    raw = record.get("arguments")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _resolved(target: str, cwd: Path | None) -> Path | None:
    if cwd is None or target.startswith("~"):
        # `~` 要么被工具展开成家目录（越界），要么变成 <cwd>/~ 的虚构路径；两种都不该计入仓库内。
        return None
    try:
        return (cwd / target).resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _inside(target: str, cwd: Path | None) -> bool:
    resolved = _resolved(target, cwd)
    if resolved is None:
        return False
    try:
        resolved.relative_to(cwd.resolve())
    except (ValueError, OSError, RuntimeError):  # 符号链接环在 3.12 及以下抛 RuntimeError
        return False
    return True


def _docs_scoped(target: str) -> bool:
    normalized = target.rstrip("/")
    return (normalized == "docs" or normalized.startswith("docs/")
            or "/docs/" in normalized or normalized.endswith("/docs"))


def _pattern_head(pattern: str) -> list[str]:
    """模式的前导非通配段（通配之后的段无法静态验证；花括号展开同样视为通配）。"""
    head: list[str] = []
    for segment in pattern.split("/"):
        if any(char in segment for char in "*?[{}"):
            break
        head.append(segment)
    return head


def _pattern_stays_in_repo(pattern: str, base: str, cwd: Path | None) -> bool:
    """给了 `path` 时，模式的前导非通配段解析后仍须落在仓库内（绝对模式直接拒绝）。"""
    if pattern.startswith(("/", "~")):
        return False
    if BRACE_ESCAPE.search(pattern):
        return False  # 花括号展开里含 ..：无法静态验证，一律按可能越界处理
    segments = pattern.split("/")
    head = _pattern_head(pattern)
    if ".." in segments[len(head):]:
        return False  # 通配之后的 .. 无法静态验证，一律按可能越界处理
    if not head:
        return True
    joined = "/".join(head)
    candidate = f"{base.rstrip('/')}/{joined}" if base else joined
    return _inside(candidate, cwd)


def _pattern_docs_scoped(pattern: str, base: str, cwd: Path | None) -> bool:
    """模式的前导非通配段解析后落在 docs 目录才算文档作用域（避免 docs/../src 这类字面误判）。"""
    head = _pattern_head(pattern)
    if not head:
        return False
    joined = "/".join(head)
    candidate = f"{base.rstrip('/')}/{joined}" if base else joined
    return _docs_scoped(relative_doc(candidate, cwd))


def is_doc_call(name: str, arguments: dict, cwd: Path | None) -> bool:
    """文档口径判定；cwd 未知时一律不计入（否则仓库外 .md 会被误算成文档）。"""
    if cwd is None:
        return False
    target = str(arguments.get("file_path") or arguments.get("path") or "")
    if name == "Read":
        return target.lower().endswith(MARKDOWN_SUFFIXES) and _inside(target, cwd)
    if name == "Grep":
        glob = str(arguments.get("glob") or "")
        if not target or not _inside(target, cwd):
            return False
        rel = relative_doc(target, cwd)
        if glob:
            # glob 是文件过滤器（不同于 pattern）：只有筛到 Markdown 或 docs 目录才算文档返回。
            if filters_non_markdown(glob):
                return False  # 明确的非 Markdown 扩展名过滤优先于 docs 作用域（与 Glob 一致）
            return markdown_filter(glob) or _docs_scoped(glob) or _docs_scoped(rel)
        return rel.lower().endswith(MARKDOWN_SUFFIXES) or _docs_scoped(rel)
    if name == "Glob":
        pattern = str(arguments.get("glob") or arguments.get("pattern") or "")
        in_repo = (_inside(target, cwd) and _pattern_stays_in_repo(pattern, target, cwd)
                   if target else _pattern_stays_in_repo(pattern, "", cwd))
        rel = relative_doc(target, cwd) if target else ""
        if not in_repo:
            return False
        if filters_non_markdown(pattern):
            return False  # 明确的非 Markdown 扩展名过滤优先于 docs 作用域（与 Grep 的 glob 一致）
        # 模式有字面前导段时，docs 作用域以模式解析后的位置为准（避免 path=docs + ../src/** 误计）。
        docs_scope = (_pattern_docs_scoped(pattern, target, cwd) if _pattern_head(pattern)
                      else _docs_scoped(rel))
        return rel.lower().endswith(MARKDOWN_SUFFIXES) or markdown_filter(pattern) or docs_scope
    return False


def relative_doc(target: str, cwd: Path | None) -> str:
    resolved = _resolved(target, cwd)
    if resolved is None:
        return str(target)
    try:
        return resolved.relative_to(cwd.resolve()).as_posix()
    except (ValueError, OSError, RuntimeError):
        return str(target)


def export_target(target: str, cwd: Path | None) -> str:
    """导出用路径：仓库外目标一律脱敏，避免把本机目录结构写进可归档的基线。"""
    if not target:
        return ""
    if cwd is not None and _inside(target, cwd):
        return relative_doc(target, cwd)
    return "<out-of-repo>"


def read_range(arguments: dict) -> dict:
    """offset 缺省按 1 起；limit 缺省表示读到文件末尾。

    非正数与 bool 一律按缺省处理，避免导出 [1, 0] 之类的倒挂区间（原始值仍保留供排查）。
    """
    offset, limit = arguments.get("offset"), arguments.get("limit")
    valid_offset = isinstance(offset, int) and not isinstance(offset, bool) and offset >= 1
    valid_limit = isinstance(limit, int) and not isinstance(limit, bool) and limit > 0
    start = offset if valid_offset else 1
    end = start + limit - 1 if valid_limit else None
    return {"offset": offset, "limit": limit, "lines": [start, end]}


def is_permission_denial(text: str) -> bool:
    """只在错误形状的返回里判定：成功返回的大段内容可能引用拒绝文案，不能按子串误判。"""
    if text.startswith("Error: Permission"):
        return True
    return text.startswith("Error") and "Permission to use" in text and "denied" in text


def session_cwd(path: Path) -> Path | None:
    """预扫一遍取会话 cwd。

    增量学习会让先于首条 `cwd` 记录出现的调用被静默漏算（`cwdKnown` 仍报 true），
    破坏 Phase 2 复测的同口径要求，因此必须先确定 cwd 再分类。
    """
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if '"cwd"' not in line:
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):  # 含超长整数字面量等 ValueError 变体
                continue
            if (isinstance(record, dict) and isinstance(record.get("cwd"), str)
                    and record["cwd"] and Path(record["cwd"]).is_absolute()):
                # 相对 cwd 会被 resolve 到进程工作目录，口径随调用位置漂移：按未知处理。
                return Path(record["cwd"])
    return None


def summarize(path: Path, sample: str) -> dict:
    prompt = ""
    models: set[str] = set()
    inputs: list[int] = []
    tool_return_chars = 0
    doc_chars = 0
    tool_calls = 0
    calls: list[dict] = []
    doc_reads: dict[str, list[dict]] = {}
    denied = 0
    failed = 0
    skipped_lines = 0
    malformed_arguments = 0
    unmatched_results = 0
    recovered_results = 0
    assistant_messages = 0
    last_status = None
    last_output = ""
    cwd: Path | None = session_cwd(path)
    pending: dict[str | int, dict] = {}
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                skipped_lines += 1
                continue
            if not isinstance(record, dict):
                skipped_lines += 1
                continue
            if (isinstance(record.get("cwd"), str) and record["cwd"]
                    and Path(record["cwd"]).is_absolute()):
                cwd = Path(record["cwd"])
            kind = record.get("type")
            if kind == "message" and record.get("role") == "user" and not prompt:
                content = record.get("content")
                for part in content if isinstance(content, list) else []:
                    if isinstance(part, dict) and part.get("type") == "input_text":
                        text = part.get("text")
                        if isinstance(text, str) and text:  # 取第一条非空 input_text，避免被空片段抢占
                            prompt = text
                            break
            provider = record.get("providerData")
            provider = provider if isinstance(provider, dict) else {}
            model_id = provider.get("requestModelId") or provider.get("model")
            if isinstance(model_id, str) and model_id:
                models.add(model_id)
            message = record.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
            if not (isinstance(tokens, int) and not isinstance(tokens, bool)):
                # 无工具调用的那一轮只落 model-usage 记录、不带 message.usage（#1072）：
                # 回落 providerData.rawUsage.prompt_tokens，否则首轮会顺延到第二次调用。
                raw_usage = provider.get("rawUsage")
                tokens = raw_usage.get("prompt_tokens") if isinstance(raw_usage, dict) else None
            if isinstance(tokens, int) and not isinstance(tokens, bool):  # bool 是 int 子类，必须排除
                inputs.append(tokens)  # 每条记录只计一次：两者同值时不重复计数
            if kind == "message" and record.get("role") == "assistant":
                assistant_messages += 1
                last_status = record.get("status")
                content = record.get("content")
                parts = content if isinstance(content, list) else []
                last_output = "".join(part["text"] for part in parts
                                      if isinstance(part, dict) and part.get("type") == "output_text"
                                      and isinstance(part.get("text"), str))
            if kind == "function_call":
                tool_calls += 1
                if arguments_malformed(record):
                    malformed_arguments += 1
                call_id = record.get("callId")
                if (isinstance(call_id, (str, int)) and not isinstance(call_id, bool)
                        and call_id != ""):  # 整数 0 是合法 id，不能按 falsy 丢弃
                    pending[call_id] = {"name": record.get("name", ""),
                                        "arguments": call_arguments(record),
                                        "cwd": cwd}  # 快照调用时的 cwd，避免会话中途切换导致口径漂移
            if kind == "function_call_result":
                text = result_text(record)
                tool_return_chars += len(text)
                if arguments_malformed(record):
                    malformed_arguments += 1
                result_call_id = record.get("callId")
                matched = (pending.pop(result_call_id, None)
                           if isinstance(result_call_id, (str, int))
                           and not isinstance(result_call_id, bool) else None)
                if matched is None and (not record.get("name")
                                        or (record.get("name") in ("Read", "Grep", "Glob")
                                            and not call_arguments(record))):
                    # 无匹配调用且无法恢复文档目标：文档口径必然失真，必须让消费方看见
                    unmatched_results += 1
                elif matched is None:
                    # 用结果自身的 name/arguments 近似恢复：cwd 只能用当前值，属近似口径，单独计数
                    recovered_results += 1
                call = matched or {
                    "name": record.get("name", ""), "arguments": call_arguments(record), "cwd": cwd}
                name, arguments = call["name"], call["arguments"]
                call_cwd = call.get("cwd") or cwd  # 用调用发生时的 cwd 判定与导出
                status = record.get("status")
                errored = False
                if is_permission_denial(text):
                    denied += 1  # 拒绝可能以任意 status 返回，不能只在非 completed 时才判定
                    errored = True
                elif status is not None and status != "completed":
                    failed += 1  # status 缺失属于形状未知，不计入失败
                    errored = True
                target = str(arguments.get("file_path") or arguments.get("path") or "")
                if not target and name == "Glob":
                    target = str(arguments.get("glob") or arguments.get("pattern") or "")
                doc = is_doc_call(name, arguments, call_cwd)
                entry = {"tool": name, "doc": doc, "target": export_target(target, call_cwd),
                         "chars": len(text), "status": status, "errored": errored}
                entry.update(read_range(arguments) if name == "Read" else {"offset": None, "limit": None, "lines": None})
                calls.append(entry)
                if doc and not errored:
                    # 错误/拒绝返回不是文档内容：不得计入文档字符与 docReads（否则基线会把报错当文档读）。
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
        "failedToolResults": failed,
        "skippedLines": skipped_lines,
        "malformedArguments": malformed_arguments,
        "unmatchedResults": unmatched_results,
        "recoveredResults": recovered_results,
        "unmatchedCalls": len(pending),
        "toolCalls": tool_calls,
        "toolReturnChars": tool_return_chars,
        "docReturnChars": doc_chars,
        "cwdKnown": cwd is not None,
        "docShareOfToolReturn": (round(doc_chars / tool_return_chars, 4)
                                 if cwd is not None and tool_return_chars else None),
        "modelReportedInput": {
            "cumulativeInputTokens": sum(inputs),
            "peakInputTokens": max(inputs) if inputs else None,
            "firstCallInputTokens": inputs[0] if inputs else None,
            "calls": len(inputs),
        },
        "tokenizerEstimate": {
            "method": None,
            "tokens": None,
            "reason": "scripts/ 保持 stdlib-only（ci.yml 约定），不引入 tiktoken；跨模型可比指标只用字符数",
        },
        "calls": calls,
        "docReads": doc_reads,
    }


def sample_id(path: Path) -> str:
    # 文件名可能含非 UTF-8 字节（surrogateescape），必须显式指定错误处理才能保证不抛错。
    return "S-" + hashlib.sha256(path.stem.encode("utf-8", "surrogateescape")).hexdigest()[:8]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # 非 UTF-8 输出流下 argparse 的中文帮助/报错也会抛 UnicodeEncodeError，必须最先固定编码。
            stream.reconfigure(encoding="utf-8", errors="replace")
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
        print("session directory not found: " + safe_text(str(directory)), file=sys.stderr)
        return 2
    reports = []
    skipped_sessions: list[str] = []
    try:
        session_paths = sorted(directory.glob("*.jsonl"))
    except OSError as exc:  # 目录存在但不可读：与其他失败路径一样给诊断 + exit 2
        print("cannot list session directory: " + safe_text(str(exc)), file=sys.stderr)
        return 2
    for path in session_paths:
        sample = sample_id(path)  # 只哈希文件名，不会失败；必须在 try 之前绑定
        try:
            if path.stat().st_size == 0:
                continue
            if args.sample and sample != args.sample:
                continue
            report = summarize(path, sample)
            if args.show_session_ids:
                report["sessionFile"] = path.name
            report = sanitize(report)  # 深度嵌套的原始字段可能在这里触发 RecursionError
        except (OSError, RecursionError) as exc:
            # 文件名/异常文本可能含孤立代理字符，stderr 未固定编码时会抛 UnicodeEncodeError
            print(safe_text(f"warning: skipped unreadable session file {path.name}: {exc}"),
                  file=sys.stderr)
            skipped_sessions.append(sample)  # 只导出匿名编号，真实文件名仅留在本机 stderr
            continue
        if args.model and args.model not in report["models"]:
            continue
        if report["toolReturnChars"] < args.min_chars:
            continue
        reports.append(report)
    if not reports:
        if args.json:
            print(json.dumps({"reports": [], "skippedSessions": skipped_sessions},
                             ensure_ascii=False, indent=2))
        print("no matching sessions (check --sessions/--sample/--model/--min-chars)", file=sys.stderr)
        return 2
    payload = {"reports": reports, "skippedSessions": skipped_sessions}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    for report in payload["reports"]:
        print(f"{report['sample']}  models={','.join(report['models']) or '-'}  calls={report['modelCalls']}  "
              f"toolChars={report['toolReturnChars']}  docChars={report['docReturnChars']}  "
              f"cwdKnown={report['cwdKnown']}  "
              f"peak={report['modelReportedInput']['peakInputTokens']}  "
              f"cumulative={report['modelReportedInput']['cumulativeInputTokens']}  "
              f"denied={report['deniedToolResults']}  failed={report['failedToolResults']}  "
              f"skippedLines={report['skippedLines']}  "
              f"malformedArgs={report['malformedArguments']}  "
              f"unmatchedResults={report['unmatchedResults']}  "
              f"recoveredResults={report['recoveredResults']}  "
              f"unmatchedCalls={report['unmatchedCalls']}  completed={report['completed']}")
        print(f"  prompt: {report['prompt'][:120]}")
        if args.show_session_ids:
            print(f"  session: {report.get('sessionFile')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
