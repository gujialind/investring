"""Report resident-context document sizes against declared budgets (#1061 Phase 0).

只报告不判红：超限只标记 `over`，退出码恒为 0。体量是复核信号而非门禁
（docs/reference/documentation.md §重构与同步），未声明 limit 的文档只给 actual。
"""

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# 只有 #1061 期望效果表里明确写死的预算才进表；其余文档不发明阈值。
LIMITS = {
    "AGENTS.md": 6000,
}
# #1061 基线里按章节统计的条目：只复现既有基线数字，不设 limit。
SECTIONS = {
    "backend/AGENTS.md": (("1.3", "2"),),
}
HEADING = re.compile(r"^(#{1,6})\s+(\d+(?:\.\d+)*)(?!\.?\d)", re.MULTILINE)


def load_managed_docs() -> tuple[str, ...]:
    path = Path(__file__).resolve().parent / "check_context_docs.py"
    spec = importlib.util.spec_from_file_location("check_context_docs", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.MANAGED_DOCS


def non_whitespace(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def section_text(text: str, number: str) -> str:
    """取编号章节正文：从该编号标题到下一个同级或更高级标题之前。"""
    headings = list(HEADING.finditer(text))
    for index, heading in enumerate(headings):
        if heading[2] != number:
            continue
        level = len(heading[1])
        end = len(text)
        for following in headings[index + 1:]:
            if len(following[1]) <= level:
                end = following.start()
                break
        return text[heading.start():end]
    return ""


def parse_limits(values: list[str]) -> dict[str, int]:
    limits = dict(LIMITS)
    for value in values:
        path, _, limit = value.rpartition("=")
        if not path or not limit.isdigit():
            raise ValueError(f"invalid --limit {value!r} (use PATH=N)")
        limits[path] = int(limit)
    return limits


def measure(root: Path, docs: tuple[str, ...], limits: dict[str, int]) -> list[dict]:
    rows = []
    for name in docs:
        path = root / name
        if not path.is_file():
            rows.append({"path": name, "scope": "file", "actual": None, "limit": limits.get(name),
                         "headroom": None, "over": None, "missing": True})
            continue
        text = path.read_text(encoding="utf-8")
        rows.append(_row(name, "file", non_whitespace(text), limits.get(name)))
        for numbers in SECTIONS.get(name, ()):
            scope = "§" + "+§".join(numbers)
            actual = sum(non_whitespace(section_text(text, number)) for number in numbers)
            rows.append(_row(name, scope, actual, None))
    return rows


def _row(path: str, scope: str, actual: int, limit: int | None) -> dict:
    return {
        "path": path,
        "scope": scope,
        "actual": actual,
        "limit": limit,
        "headroom": None if limit is None else limit - actual,
        "over": None if limit is None else actual > limit,
        "missing": False,
    }


def render(rows: list[dict]) -> str:
    lines = [f"{'path':<48} {'scope':<10} {'actual':>8} {'limit':>8} {'headroom':>9}  note"]
    for row in rows:
        limit = "-" if row["limit"] is None else str(row["limit"])
        headroom = "-" if row["headroom"] is None else str(row["headroom"])
        note = "missing" if row["missing"] else ("over" if row["over"] else "")
        lines.append(f"{row['path']:<48} {row['scope']:<10} {str(row['actual']):>8} {limit:>8} {headroom:>9}  {note}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report document budgets (report-only, never fails on over-limit).")
    parser.add_argument("--list", action="store_true", help="逐条列出 actual / limit / headroom")
    parser.add_argument("--limit", action="append", default=[], metavar="PATH=N", help="覆盖或新增预算")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--root", default=str(REPO_ROOT), help="仓库根目录")
    args = parser.parse_args(argv)
    try:
        limits = parse_limits(args.limit)
        rows = measure(Path(args.root).resolve(), load_managed_docs(), limits)
    except (ValueError, OSError) as exc:
        print(f"doc budget report failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"reportOnly": True, "rows": rows}, ensure_ascii=False, indent=2))
        return 0
    if args.list:
        print(render(rows))
        return 0
    measured = [row for row in rows if not row["missing"]]
    limited = [row for row in measured if row["limit"] is not None]
    over = [row for row in limited if row["over"]]
    print(f"documents: {len(measured)} measured, {len(rows) - len(measured)} missing, "
          f"{len(limited)} with limit, {len(over)} over limit (report-only, exit 0)")
    for row in over:
        print(f"  over: {row['path']} actual={row['actual']} limit={row['limit']} headroom={row['headroom']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
