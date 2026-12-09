"""Report resident-context document sizes against declared budgets (#1061 Phase 0).

只报告不判红：超限只标记 `over`，超限不改变退出码（报告路径恒为 0；setup 错误退出 2）。体量是复核信号而非门禁
（docs/reference/documentation.md §重构与同步），未声明 limit 的文档只给 actual。
章节口径与 `scripts/check_context_docs.py` 对齐（先去掉代码围栏、允许标题前 0–3 个空白）。
每行带 `caliber` 字段：`file` 行按原始文本（含代码围栏），章节行按 `without_fences` 口径，两者不可直接互比。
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
ATX = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.*)$", re.MULTILINE)
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?!\.?\d)")


def load_checker():
    """动态加载同目录的 `check_context_docs`；任何加载/形状问题都归一为 ValueError（setup 错误 → exit 2）。

    复测依赖同一加载路径，因此不能把 SyntaxError/ImportError/spec 为 None 漏成裸 traceback。
    """
    path = Path(__file__).resolve().parent / "check_context_docs.py"
    spec = importlib.util.spec_from_file_location("check_context_docs", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load checker module from {path}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # 执行整个模块，导入期可能抛任意异常；一律归一为 setup 错误
        raise ValueError(f"cannot load checker module from {path}: {exc}") from exc
    for attribute in ("MANAGED_DOCS", "without_fences"):
        if not hasattr(module, attribute):
            raise ValueError(f"checker module {path} no longer exposes {attribute}")
    return module


def non_whitespace(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def section_text(text: str, number: str, checker) -> str:
    """取编号章节正文：从该编号标题到下一个同级或更高级标题之前（不论其是否编号）。

    checker 必传：章节口径必须与 `check_context_docs.without_fences()` 一致，
    省略会让复测得到看似合理但不同的数字。
    """
    text = checker.without_fences(text)
    headings = list(ATX.finditer(text))
    for index, heading in enumerate(headings):
        numbered = NUMBERED.match(heading[2].strip())
        if not numbered or numbered[1] != number:
            continue
        level = len(heading[1])
        end = len(text)
        for following in headings[index + 1:]:
            if len(following[1]) <= level:
                end = following.start()
                break
        return text[heading.start():end]
    return ""


def parse_limits(values: list[str], docs: tuple[str, ...]) -> dict[str, int]:
    limits = dict(LIMITS)
    for name in limits:
        # 内置预算同样要校验：受管文档改名后若静默丢弃，唯一真实预算会变成"0 with limit"的假绿报告。
        if name not in docs:
            raise ValueError(f"built-in limit path {name!r} is not a managed document")
    for name in SECTIONS:
        # 章节基线条目也不能静默消失，否则 Phase 2 复测会与归档基线失去可比性。
        if name not in docs:
            raise ValueError(f"built-in section path {name!r} is not a managed document")
    for value in values:
        path, _, limit = value.rpartition("=")
        if not path or not (limit.isascii() and limit.isdigit()):
            raise ValueError(f"invalid --limit {value!r} (use PATH=N)")
        if path not in docs:
            raise ValueError(f"--limit path {path!r} is not a managed document")
        limits[path] = int(limit)
    return limits


def measure(root: Path, docs: tuple[str, ...], limits: dict[str, int], checker) -> list[dict]:
    rows = []
    for name in docs:
        path = root / name
        if not path.is_file():
            rows.append({**_row(name, "file", None, limits.get(name)), "missing": True})
            for numbers in SECTIONS.get(name, ()):
                # 声明的章节基线条目必须显式报 missing，不能凭空消失（否则 Phase 2 对照会少行）。
                rows.append({**_row(name, "§" + "+§".join(numbers), None, None,
                                    caliber="fence-stripped"), "missing": True})
            continue
        text = path.read_text(encoding="utf-8")
        rows.append(_row(name, "file", non_whitespace(text), limits.get(name)))
        for numbers in SECTIONS.get(name, ()):
            scope = "§" + "+§".join(numbers)
            parts = [section_text(text, number, checker) for number in numbers]
            if any(not part for part in parts):
                # 章节找不到时不得报 0：那会让基线看起来像一次合法测量。
                rows.append({**_row(name, scope, None, None, caliber="fence-stripped"),
                             "missing": True})
                continue
            rows.append(_row(name, scope, sum(non_whitespace(part) for part in parts), None,
                             caliber="fence-stripped"))
    return rows


def _row(path: str, scope: str, actual: int | None, limit: int | None, caliber: str = "raw") -> dict:
    return {
        "path": path,
        "scope": scope,
        "actual": actual,
        "limit": limit,
        "headroom": None if limit is None or actual is None else limit - actual,
        "over": None if limit is None or actual is None else actual > limit,
        "missing": False,
        # file 行按原始文本计量（含代码围栏），章节行按 without_fences 口径；两者不可直接互比。
        "caliber": caliber,
    }


def render(rows: list[dict]) -> str:
    lines = [f"{'path':<48} {'scope':<10} {'actual':>8} {'limit':>8} {'headroom':>9}  note"]
    for row in rows:
        limit = "-" if row["limit"] is None else str(row["limit"])
        headroom = "-" if row["headroom"] is None else str(row["headroom"])
        actual = "-" if row["actual"] is None else str(row["actual"])
        note = "missing" if row["missing"] else ("over" if row["over"] else "")
        lines.append(f"{row['path']:<48} {row['scope']:<10} {actual:>8} {limit:>8} {headroom:>9}  {note}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report document budgets (report-only, never fails on over-limit).")
    parser.add_argument("--list", action="store_true", help="逐条列出 actual / limit / headroom")
    parser.add_argument("--limit", action="append", default=[], metavar="PATH=N", help="覆盖或新增预算")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--root", default=str(REPO_ROOT), help="仓库根目录")
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve()
        if not root.is_dir():
            raise ValueError(f"--root {args.root!r} is not a directory")
        if not (root / "AGENTS.md").is_file():
            raise ValueError(f"--root {args.root!r} does not look like the repository root (AGENTS.md missing)")
        checker = load_checker()
        limits = parse_limits(args.limit, checker.MANAGED_DOCS)
        rows = measure(root, checker.MANAGED_DOCS, limits, checker)
    except (ValueError, OSError, AttributeError, TypeError) as exc:
        print(f"doc budget report failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"reportOnly": True, "rows": rows}, ensure_ascii=False, indent=2))
        return 0
    if args.list:
        print(render(rows))
        return 0
    doc_rows = [row for row in rows if row["scope"] == "file"]
    measured = [row for row in doc_rows if not row["missing"]]
    limited = [row for row in measured if row["limit"] is not None]
    over = [row for row in limited if row["over"]]
    print(f"documents: {len(measured)} measured, {len(doc_rows) - len(measured)} missing, "
          f"{len(limited)} with limit, {len(over)} over limit "
          f"({len(rows)} rows incl. section scopes; report-only, exit 0)")
    for row in over:
        print(f"  over: {row['path']} actual={row['actual']} limit={row['limit']} headroom={row['headroom']}")
    for row in doc_rows:
        if row["missing"]:
            print(f"  missing document: {row['path']}")
    for row in rows:
        if row["scope"] != "file" and row["missing"]:
            print(f"  missing section: {row['path']} {row['scope']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
