#!/usr/bin/env python3
"""项目级 .qoder hook：按路径把 backend/agents/common.md 原文注入上下文（#1071）。

机制与边界：只在 PreToolUse(Read) 命中 backend/ 时注入，每个 session×agent 一次；
状态键用 session_id + agent_id（实测子 Agent 与主 Agent 共用 session_id）；SessionStart
的 compact/clear 会重新武装；直接读该切片本身时不重复注入；任何异常 fail-open。
"""

import hashlib
import json
import os
import sys
import time

TARGET_REL = "backend/agents/common.md"
HEADER = (
    "【宿主注入】backend/agents/common.md 全文"
    "（由项目级 .qoder hook 按路径注入，原文未改动）"
)


def _load_stdin() -> dict:
    try:
        raw = sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    except Exception:
        return {}


def _project_dir() -> str:
    return os.environ.get("QODER_PROJECT_DIR") or os.getcwd()


def _state_dir(project_dir: str) -> str:
    return os.environ.get("IR_HOOK_STATE_DIR") or os.path.join(
        project_dir, ".qoder", "hook-state"
    )


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _relative_path(file_path: str, project_dir: str) -> str:
    if not file_path:
        return ""
    path = file_path if os.path.isabs(file_path) else os.path.join(project_dir, file_path)
    try:
        rel = os.path.relpath(os.path.normpath(path), project_dir)
    except ValueError:
        return ""
    return rel.replace(os.sep, "/")


def _log(state_dir: str, record: dict) -> None:
    try:
        os.makedirs(state_dir, exist_ok=True)
        with open(os.path.join(state_dir, "hook.log"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _claim_once(state_dir: str, session: str, agent: str) -> str:
    """返回 emitted / skipped_existing / no_session。状态不可写时 fail-open 注入。"""
    if not session:
        return "no_session"
    try:
        os.makedirs(state_dir, exist_ok=True)
    except OSError:
        return "emitted"
    state = os.path.join(state_dir, "injected-%s-%s" % (_digest(session), _digest(agent)))
    try:
        fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return "skipped_existing"
    except OSError:
        return "emitted"
    try:
        os.write(fd, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()).encode("utf-8"))
    finally:
        os.close(fd)
    return "emitted"


def _rearm(state_dir: str, session: str) -> int:
    if not session:
        return 0
    prefix = "injected-%s-" % _digest(session)
    removed = 0
    try:
        for name in os.listdir(state_dir):
            if name.startswith(prefix):
                try:
                    os.remove(os.path.join(state_dir, name))
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def _base_record(event: str, data: dict) -> dict:
    return {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": event,
        "session_id": data.get("session_id"),
        "agent_id": data.get("agent_id"),
        "tool_name": data.get("tool_name"),
        "source": data.get("source"),
    }


def _handle_session_start(data: dict, project_dir: str) -> int:
    source = str(data.get("source") or "")
    if source not in {"compact", "clear"}:
        return 0
    state_dir = _state_dir(project_dir)
    removed = _rearm(state_dir, str(data.get("session_id") or ""))
    record = _base_record("SessionStart", data)
    record.update({"rearm_removed": removed})
    _log(state_dir, record)
    return 0


def _handle_pre_tool_use(data: dict, project_dir: str) -> int:
    if data.get("tool_name") != "Read":
        return 0
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    rel = _relative_path(str(tool_input.get("file_path") or ""), project_dir)
    if not rel.startswith("backend/") or rel == TARGET_REL:
        return 0
    try:
        with open(os.path.join(project_dir, *TARGET_REL.split("/")), encoding="utf-8") as fh:
            body = fh.read()
    except Exception:
        return 0
    state_dir = _state_dir(project_dir)
    session = str(data.get("session_id") or "")
    agent = str(data.get("agent_id") or "main")
    decision = _claim_once(state_dir, session, agent)
    record = _base_record("PreToolUse", data)
    record.update({"file": rel, "dedup": decision, "payload_bytes": 0})
    if decision == "emitted" or decision == "no_session":
        payload = HEADER + "\n\n" + body
        record["payload_bytes"] = len(payload.encode("utf-8"))
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "additionalContext": payload,
                    }
                },
                ensure_ascii=False,
            )
        )
    _log(state_dir, record)
    return 0


def main() -> int:
    data = _load_stdin()
    project_dir = _project_dir()
    event = data.get("hook_event_name")
    if event == "SessionStart":
        return _handle_session_start(data, project_dir)
    if event == "PreToolUse":
        return _handle_pre_tool_use(data, project_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
