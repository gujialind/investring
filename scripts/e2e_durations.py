#!/usr/bin/env python3
# Playwright JSON reporter 产物 → 按 project 的耗时汇总（issue #1190 Phase 0）。
#
#   e2e_durations.py --input <playwright.json> [--projects chromium,mobile] [--format markdown|json]
#
# 用途：回答「E2E 的时间花在哪个 project、并行度有没有跑满、重试占了多少」。这三个数
# 是并发/分片调整（Phase 2）的判据：只改 workers 而不看 mobile ÷ chromium 的倍数与
# `用例总时长 ÷ 墙钟`，无法判断收益来自并行还是来自「少跑了用例」。
#
# 刻意**不接 CI**（#1190 决策）：不进 Step Summary、不参与门禁，由人工对下载的 JSON
# artifact 执行。为一次性取证与后续复测保留同一份实现，避免每次手搓统计口径。
#
# 口径与 scripts/e2e_normalize.py、scripts/e2e_flaky_summary.py 共用同一套 JSON reporter
# 形态假设（issues #402/#410/#466）：
# - 用例节点 = 同时含 title 与 tests 的节点（title 在节点自身，Playwright 1.62 起
#   tests[] 不含 title）；
# - 形态守卫①：stats 四类之和（expected+unexpected+flaky+skipped）必须等于逐节点收集数；
#   守卫②：0 条用例记录视为异常；守卫③：stats.flaky 与逐节点 flaky 数一致。任一不一致
#   说明 reporter 形态/过滤配置已变，响亮失败（假绿灯比崩掉更坏）。
#
# 计时口径：
# - 用例时间取 `results[-1].duration`（最终一次尝试）。重试次数与重试耗时**单列**，
#   不混进正常耗时——否则用一次失败重试就会把「trace 加价/并发收益」的对照污染掉。
# - skipped 用例只计数，不进时长与分位数（它们的 duration 恒为 0，混进去会稀释 p50）。
# - p50/p90 用 nearest-rank，样本为本次运行的逐用例时长（不含被跳过的）。
#
# 退出码：形态守卫不一致、输入缺失/坏 JSON、请求的 project 无记录、`--projects` 为空
# 列表 → 非 0（取证工具宁响亮失败，也不输出一张会误导调参的空表）。

import argparse
import json
import math
import os
import sys

#: 不计入耗时的用例状态：Playwright 的 skipped 用例没有真实执行时长。
SKIPPED = "skipped"
#: stats 的四类之和（形态守卫①的对照基准）。
STATS_KEYS = ("expected", "unexpected", "flaky", "skipped")


def collect(data):
    """返回 (records, problems)。records 元素为 dict：
    project / skipped / duration(ms) / attempts / retry_duration(ms)。
    """
    records = []
    problems = []

    def walk(node):
        if isinstance(node, dict):
            if "title" in node and "tests" in node:
                for t in node["tests"]:
                    results = t.get("results") or []
                    last = results[-1] if results else {}
                    skipped = t.get("status") == SKIPPED or last.get("status") == SKIPPED
                    retry_duration = sum(r.get("duration", 0) for r in results[:-1])
                    records.append({
                        "project": t.get("projectName", "?"),
                        "skipped": skipped,
                        "duration": 0 if skipped else last.get("duration", 0),
                        "attempts": len(results),
                        "retry_duration": 0 if skipped else retry_duration,
                        "flaky": t.get("status") == "flaky",
                    })
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    stats = data.get("stats")
    if not isinstance(stats, dict):
        problems.append("产物没有 stats 节点——reporter 形态已变？口径见 scripts/e2e_normalize.py")
        return records, problems
    reported_total = sum(stats.get(k, 0) for k in STATS_KEYS)
    if reported_total != len(records):
        problems.append(
            f"逐节点收集 {len(records)} 条 ≠ reporter stats 总数 {reported_total}："
            "JSON reporter 形态可能已变（口径见 scripts/e2e_normalize.py）"
        )
    if not records:
        problems.append("reporter 产出 0 条用例记录：形态或过滤配置异常（静默丢覆盖）")
        return records, problems
    flaky_count = sum(1 for r in records if r["flaky"])
    if stats.get("flaky", 0) != flaky_count:
        problems.append(
            f"stats.flaky={stats.get('flaky', 0)} ≠ 逐节点收集 {flaky_count}："
            "JSON reporter 形态可能已变（口径见 scripts/e2e_normalize.py）"
        )
    return records, problems


def percentile(sorted_values, q):
    """nearest-rank 分位数（q ∈ (0, 1]）；空样本返回 0。"""
    if not sorted_values:
        return 0
    idx = max(0, min(len(sorted_values) - 1, math.ceil(q * len(sorted_values)) - 1))
    return sorted_values[idx]


def summarize(records, projects):
    """按 project 聚合。返回 (per_project, totals)。"""
    selected = set(projects)
    per_project = {}
    for r in records:
        if r["project"] not in selected:
            continue
        bucket = per_project.setdefault(r["project"], {
            "total": 0, "skipped": 0, "duration": 0,
            "durations": [], "retried": 0, "retry_duration": 0,
        })
        bucket["total"] += 1
        if r["skipped"]:
            bucket["skipped"] += 1
            continue
        bucket["duration"] += r["duration"]
        bucket["durations"].append(r["duration"])
        if r["attempts"] > 1:
            bucket["retried"] += 1
            bucket["retry_duration"] += r["retry_duration"]

    totals = {"total": 0, "skipped": 0, "duration": 0, "durations": [],
              "retried": 0, "retry_duration": 0}
    for bucket in per_project.values():
        for key in ("total", "skipped", "duration", "retried", "retry_duration"):
            totals[key] += bucket[key]
        totals["durations"].extend(bucket["durations"])
    for bucket in list(per_project.values()) + [totals]:
        bucket["durations"].sort()
        bucket["p50"] = percentile(bucket["durations"], 0.5)
        bucket["p90"] = percentile(bucket["durations"], 0.9)
        bucket["timed"] = bucket["total"] - bucket["skipped"]
        bucket["mean"] = bucket["duration"] / bucket["timed"] if bucket["timed"] else 0
    return per_project, totals


def fmt_duration(ms):
    if ms >= 60_000:
        return f"{ms / 60_000:.1f}min"
    return f"{ms / 1_000:.1f}s"


def emit_markdown(per_project, totals, wall_ms, order):
    print("### E2E 用例耗时（按 project）")
    print()
    print("| project | 执行数 | 跳过 | 计时用例 | 用例总时长 | 占比 | 均值 | p50 | p90 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    grand = totals["duration"] or 1
    for name in order:
        bucket = per_project[name]
        print(
            f"| {name} | {bucket['total']} | {bucket['skipped']} | {bucket['timed']} | "
            f"{fmt_duration(bucket['duration'])} | {bucket['duration'] / grand:.1%} | "
            f"{fmt_duration(bucket['mean'])} | {fmt_duration(bucket['p50'])} | "
            f"{fmt_duration(bucket['p90'])} |"
        )
    print(
        f"| **合计** | {totals['total']} | {totals['skipped']} | {totals['timed']} | "
        f"{fmt_duration(totals['duration'])} | 100.0% | {fmt_duration(totals['mean'])} | "
        f"{fmt_duration(totals['p50'])} | {fmt_duration(totals['p90'])} |"
    )
    print()
    if wall_ms:
        print(f"- 墙钟（stats.duration）：{fmt_duration(wall_ms)}")
        print(
            f"- 有效并行度 = 用例总时长 ÷ 墙钟 = {totals['duration'] / wall_ms:.2f}×"
            "（workers 是否跑满的直接判据；≈workers 数即无空转）"
        )
    else:
        print("- 墙钟（stats.duration）缺失，无法算有效并行度")
    if per_project:
        pairs = [per_project[n]["mean"] for n in order if per_project[n]["timed"]]
        if len(pairs) >= 2 and min(pairs) > 0:
            detail = " / ".join(f"{n} {fmt_duration(per_project[n]['mean'])}" for n in order)
            print(f"- 单例均值的 project 极差：{max(pairs) / min(pairs):.2f}×（{detail}）")
    print(
        f"- 重试：{totals['retried']} 个用例带重试，重试耗时合计 "
        f"{fmt_duration(totals['retry_duration'])}（已剔除：用例时间取 results[-1]）"
    )


def emit_json(per_project, totals, wall_ms, order):
    payload = {
        "wall_ms": wall_ms,
        "parallelism": (totals["duration"] / wall_ms) if wall_ms else None,
        "retried": totals["retried"],
        "retry_duration_ms": totals["retry_duration"],
        "projects": {},
    }
    for name in order:
        bucket = per_project[name]
        payload["projects"][name] = {
            k: bucket[k] for k in
            ("total", "skipped", "timed", "duration", "mean", "p50", "p90",
             "retried", "retry_duration")
        }
    payload["total"] = {k: totals[k] for k in
                        ("total", "skipped", "timed", "duration", "mean", "p50", "p90")}
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Playwright JSON reporter 产物 → 按 project 的耗时汇总（#1190 Phase 0）"
    )
    p.add_argument("--input", required=True, help="playwright JSON reporter 原始产物")
    p.add_argument(
        "--projects",
        default=None,
        help="逗号分隔的 project 白名单（默认收录产物里出现的全部 project；"
        "自动去空白/丢空项/去重保序，空列表报错）",
    )
    p.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="markdown（贴 issue / Summary，默认）或 json（机器对照）",
    )
    args = p.parse_args(argv)

    if not os.path.exists(args.input):
        sys.exit(f"❌ 未找到 {args.input}——先下载对应 run 的 e2e-raw-* artifact 再运行")
    try:
        with open(args.input, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:  # 坏 JSON = 这次运行本身坏了，不是用例 fail
        sys.exit(f"❌ {args.input} 不是合法 JSON（reporter 没写完/被中断？）：{e}")

    records, problems = collect(data)
    if problems:
        sys.exit("❌ " + "\n❌ ".join(problems))

    present = [r["project"] for r in records]
    order = []
    for name in present:
        if name not in order:
            order.append(name)
    if args.projects is not None:
        # 归一化（#1192 评审 S1）：去空白、丢空项、去重保序；空列表直接报错——
        # 否则 `--projects ","` 会打出一张全 0 的合计表并 exit 0，与「不输出误导调参的
        # 空表」的承诺相反；重复项会让 markdown 打重复行、占比/合计互相矛盾。
        requested = [x.strip() for x in args.projects.split(",") if x.strip()]
        if not requested:
            sys.exit(
                "❌ --projects 为空：要么不传（收录产物里全部 project），"
                "要么给至少一个 project 名（如 chromium,mobile）"
            )
        deduped = []
        for name in requested:
            if name not in deduped:
                deduped.append(name)
        missing = [x for x in deduped if x not in order]
        if missing:
            sys.exit(
                f"❌ 产物里没有 project {missing}（实际有 {order}）——"
                "--projects 写错或本次运行用了 --project 过滤"
            )
        order = [x for x in deduped if x in order]
    else:
        order = [x for x in order if x != "setup"] or order

    per_project, totals = summarize(records, order)
    wall_ms = data.get("stats", {}).get("duration", 0)
    if args.format == "json":
        emit_json(per_project, totals, wall_ms, order)
    else:
        emit_markdown(per_project, totals, wall_ms, order)


if __name__ == "__main__":
    main()
