# ============================================================================
# E2E 形态对比链路守门：判定体、豁免来源、needs、artifact 命名耦合（issue #490）、
# flaky 汇总的 outcome 接线（issue #570）与 2 shard × 2 workers + merge 拓扑（issue #1195）
# ============================================================================
# compare 系 job 是「纯测试重构 PR 假绿灯」的唯一防线（#410）：两侧各跑一遍全量 E2E，
# 归一化成 TSV 后比对。判定拆两类（#957）：形态列差异阻断、结果列只披露——判定本体在
# scripts/e2e_morph_compare.py，ci.yml 只剩调用、退出码分档与标签豁免。而**豁免分支与
# 退出码契约写在 shell 里**——删掉收尾的 `exit 1`、把 EXEMPT 写死成 true、让豁免吞掉
# rc=2、或从 ci-ok.needs 摘掉 e2e-compare，都不会让任何用例变红，只会让这道门禁永久
# 失效而 CI 依旧全绿。第二同类缺口是 artifact 命名：前缀字面量散在两个 workflow 的 7 行里
# （caller 声明 1 行 + 由它派生的 6 个比对位点），改一处就采不到数据（多数会响亮但难懂地
# 红，「同步改错」则是静默）。
#
# 为什么放 scripts/tests 而不是等一次真实 run：`changes.detect` 对 `.github/workflows/**`
# 有强制位（四栈全 true，见 ci.yml 该步注释），所以**只改 workflow 的 PR 必然执行
# cli-contract-check → pytest scripts/tests**——正是 #490 说「compare 永不执行」的那类
# 改动。缺口因此能在纯文本层面堵死。capture 分支的 runtime 面（只有形态 PR 才实跑）
# 仍按 e2e-stack.yml 头部登记 + 手动确认，理由见 #490 评论。
#
# 与 test_ci_mysql_account.py 同族：切块走 _ci_text；判据是模块级纯函数，反例用例把
# 注入后的**合成文本**喂进同一套判据（否则「守门会不会红」本身没有验证路径）；断言只
# 钉语义关键词与先后，不钉整句文案与缩进。真身读文件一律在 fixture 体内做——若在
# import 期读，job 改名会塌成一条 collection error（一个红格子、丢掉逐用例粒度）。
# ============================================================================

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ci_text import (  # noqa: E402
    code_lines,
    job_block,
    step_body,
    step_run_block,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STACK_YML = REPO_ROOT / ".github" / "workflows" / "e2e-stack.yml"

#: 豁免标签。改名要同时动仓库 label、这里与 label-hygiene 巡检（#483）。
MORPH_LABEL = "e2e-morph-expected"
SIDES = ("baseline", "candidate")
#: workflow 上下文占位符——它们出现在被断言的字面量里，命名出来只为不被 f-string 的
#: 花括号转义绕晕（`${{ }}` 在 f-string 里要写四遍花括号）。
MATRIX_SIDE = "${{ matrix.side }}"
INPUTS_SIDE = "${{ inputs.side }}"
BASE_SHA = "${{ github.event.pull_request.base.sha }}"
HEAD_SHA = "${{ github.event.pull_request.head.sha }}"
#: #827：对照基线取分叉点而不是 base.sha；两行都是引号承重位。
FORK_ASSIGN = 'FORK_SHA="$(git merge-base "$PR_BASE_SHA" "$PR_HEAD_SHA")"'
FORK_CHECKOUT = 'git checkout "$FORK_SHA" -- frontend/e2e'

COMPARE_JOB = "e2e-compare"
CAPTURE_JOB = "e2e-compare-capture"
DIFF_STEP = "Diff morphology"
SWAP_STEP = "Swap e2e to base (baseline only)"
CAPTURE_RUN_STEP = "Run Playwright tests (capture)"
RAW_UPLOAD_STEP = "Upload raw JSON"
#: flaky 汇总的接线（#570 → #1195）：分片后 outcome 来源改为 merge job 的 `needs.e2e.result`
#: （两个 shard 全成功才是 success），两档判红语义不变。
MAIN_RUN_STEP = "Run Playwright tests (main)"
FLAKY_STEP = "Summarize flaky tests"
E2E_OUTCOME_ENV = "E2E_OUTCOME"
E2E_NEEDS_RESULT = "${{ needs.e2e.result }}"
#: trace 取值的单点（#1190 Phase 0）：capture 步必须引用 `inputs.trace`，而默认值必须
#: 保持 #958 的取证口径——config 缺省 `on-first-retry` 在 `--retries=0` 下永不产 trace。
#: 取值写死在步骤里、或默认值被改成别的档，都不会让任何用例变红，只会静默丢失败证据。
TRACE_INPUT = "trace"
TRACE_EXPR = "${{ inputs.trace }}"
TRACE_DEFAULT = "retain-on-failure"
#: 分片与合并拓扑（#1195 方案 A）。
MERGE_JOB = "merge"
SHARD_UPLOAD_STEP = "Upload shard blob"
DOWNLOAD_BLOBS_STEP = "Download shard blobs"
COUNT_STEP = "Flatten and verify shard count"
MERGE_CAPTURE_STEP = "Merge reports (capture)"
MERGE_MAIN_STEP = "Merge reports (main)"
BLOB_OUTPUT_ENV = "PLAYWRIGHT_BLOB_OUTPUT_FILE"
BLOB_OUTPUT_VALUE = "/tmp/blob-${{ inputs.artifact_prefix }}-s${{ matrix.shard }}.zip"
BLOB_UPLOAD_NAME = "blob-${{ inputs.artifact_prefix }}-s${{ matrix.shard }}"
RAW_JSON_PREFIX = "e2e-raw-"
SHARD_ARG = "--shard=${{ matrix.shard }}/2"
SHARD_REPORTER = "--reporter=list,blob"
#: 必需数据产物（缺文件必须红，不带 continue-on-error）vs 诊断品（#414 不得染红 job）。
REQUIRED_DATA_UPLOAD_STEPS = (SHARD_UPLOAD_STEP, RAW_UPLOAD_STEP)
DIAG_UPLOAD_STEP = "Upload failure evidence"
DIAG_UPLOAD_NAME = "diag-${{ inputs.artifact_prefix }}-s${{ matrix.shard }}"
MERGED_JSON_UPLOAD_STEP = "Upload merged JSON"
MERGED_JSON_UPLOAD_NAME = "merged-json-${{ inputs.artifact_prefix }}"
DIAGNOSTIC_UPLOAD_STEPS = ("Upload failure evidence", "Upload Playwright report", MERGED_JSON_UPLOAD_STEP)

#: 前缀字面量在 workflow 里的登记清单（**含该前缀的行数**，不是行号也不是出现次数：
#: 行号会随无关改动漂移，而一行可能提到两次，如 `--input .../e2e-raw-x/e2e-raw-x.json`）。
#: 数字对不上即红：要么是新加的引用点没登记，要么是有人改名没同步本守门。
#: #1195 重新清点后的位点：ci.yml 4 处不变（caller 声明、download pattern、两侧 --input）；
#: e2e-stack.yml 3 处为 input description（前缀契约说明，改名即文档骗人）+ merge job 的
#: `PLAYWRIGHT_JSON_OUTPUT_FILE` 与 `Upload raw JSON` path（分片 job 内不再出现字面量）。
PREFIX_LITERAL_SITES = {
    ".github/workflows/ci.yml": 4,
    ".github/workflows/e2e-stack.yml": 3,
}


def _lines_with(text_lines: list[str], directive: str) -> bool:
    """某条 YAML 键是否存在（忽略行尾注释：code_lines 不剥行内注释，理由见其文档）。"""
    return any(line.startswith(directive) for line in text_lines)


def _body_lines_or_none(text: str, step: str, source: str) -> list[str] | None:
    """取步骤 code_lines；步骤不存在时返回 None 让判据记 problem，而非抛异常打断反例集。"""
    try:
        return code_lines(step_body(text, step=step, source=source))
    except pytest.fail.Exception:
        return None


def _run_lines_or_none(text: str, step: str, source: str) -> list[str] | None:
    try:
        return code_lines(step_run_block(text, step=step, source=source))
    except pytest.fail.Exception:
        return None


def _job_lines_or_none(text: str, job: str, source: str) -> list[str] | None:
    try:
        return code_lines(job_block(text, job=job, source=source))
    except pytest.fail.Exception:
        return None


def _job_props(text: str, job: str, source: str) -> list[str] | None:
    """job 自身的 4 空格缩进属性（排除步骤内同名的 `if: always()` 干扰）。"""
    try:
        raw = job_block(text, job=job, source=source)
    except pytest.fail.Exception:
        return None
    return [
        l.strip() for l in raw.splitlines()
        if l.strip() and not l.lstrip().startswith("#") and len(l) - len(l.lstrip()) == 4
    ]


def remove_step_block(text: str, step_name: str) -> str:
    """从合成 YAML 中删掉整个步骤块（用于「删计数步 / 少传 blob 上传」变异）。"""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        if line.strip() and not line.lstrip().startswith("#") and (len(line) - len(line.lstrip())) <= 6:
            skipping = False
        if line.rstrip("\n") == f"      - name: {step_name}":
            skipping = True
            continue
        if not skipping:
            out.append(line)
    return "".join(out)


# ============================================================================
# 判据（纯函数：真身与反例共用同一套）
# ============================================================================


def judge_body_problems(run_text: str) -> list[str]:
    """compare 判定体的约束 → 问题清单（空 = 合规）。

    #957 起判定本体在 `scripts/e2e_morph_compare.py`（形态列阻断、结果列只披露），本步
    只剩脚本调用、退出码分档与标签豁免。钉的是**语义与顺序**：脚本与三处入参齐全 →
    显式捕获退出码（且不得吞码）→ 通过早退 → 豁免分支（必须限定 rc=1，且在 ::error::
    之前 return）→ rc≠1 的致命分支 → ::error:: → 以 exit 1 收尾。少了任何一环，门禁
    要么重新被结果列抖动打红，要么从「拦合入」变成「打印红字后继续绿」。
    """
    lines = code_lines(run_text)
    problems: list[str] = []

    def first(needle, what):
        for i, line in enumerate(lines):
            if needle in line:
                return i
        problems.append(f"缺少{what}")
        return None

    first("scripts/e2e_morph_compare.py", "形态对比脚本调用（判定本体必须是这个脚本）")
    for needle, what in (
        ("--base /tmp/base.tsv", "baseline TSV 入参"),
        ("--candidate /tmp/cand.tsv", "candidate TSV 入参"),
        ('--summary "$GITHUB_STEP_SUMMARY"', "Step Summary 入参（结果列披露通道）"),
    ):
        if not any(needle in line for line in lines):
            problems.append(f"判定体缺少{what}（`{needle}`）")
    for swallow in ("|| true", "|| :", "|| rc=0"):
        if any(swallow in line for line in lines):
            problems.append(f"判定体用 `{swallow}` 吞掉脚本退出码——门禁会恒绿")
    i_diff = first("|| rc=$?", "显式捕获脚本退出码（`… || rc=$?`）")
    i_rc0 = first('[ "$rc" -eq 0 ]', "通过路径的早退分支")
    i_exempt = first('[ "$EXEMPT" = "true" ]', "豁免分支的条件判断")
    i_error = first("::error::", "非豁免路径的 ::error:: 注解")
    exit_ones = [i for i, line in enumerate(lines) if line == "exit 1"]
    if not exit_ones:
        problems.append("没有收尾的 `exit 1`——非预期形态变化只报注解、不影响 job 结果")
    if problems:
        return problems

    if lines[-1] != "exit 1":
        problems.append(f"`exit 1` 不是判定体最后一条语句（最后是 `{lines[-1]}`）")
    if len(exit_ones) != 1:
        problems.append(f"`exit 1` 有 {len(exit_ones)} 行，期望恰好 1 行")
    if not any(line == "exit 0" for line in lines[i_exempt:i_error]):
        problems.append("豁免分支里没有独立的 `exit 0`——豁免形同虚设")
    if not any('[ "$rc" -eq 1 ]' in line and '[ "$EXEMPT" = "true" ]' in line
               for line in lines):
        problems.append(
            "豁免分支没有限定 `[ \"$rc\" -eq 1 ]`——输入无效（rc=2）会被 e2e-morph-expected 一并放行"
        )
    if not any('[ "$rc" -ne 1 ]' in line for line in lines):
        problems.append("缺少 rc≠1 的致命分支——TSV 缺失/列序不符会被误当成形态差异处置")
    order = {"diff 捕获": i_diff, "通过早退": i_rc0, "豁免分支": i_exempt, "::error::": i_error}
    labels = list(order)
    for a, b in zip(labels, labels[1:]):
        if not order[a] < order[b]:
            problems.append(f"判定体顺序错了：`{a}` 必须早于 `{b}`")
    return problems


def exempt_problems(compare_lines: list[str]) -> list[str]:
    """EXEMPT 必须由标签派生，不能是常量或别的来源。"""
    expected = (
        f"EXEMPT: ${{{{ contains(github.event.pull_request.labels.*.name, "
        f"'{MORPH_LABEL}') }}}}"
    )
    if not any(line.startswith("EXEMPT:") for line in compare_lines):
        return ["compare job 里没有 EXEMPT 这个 env"]
    if expected not in compare_lines:
        return [f"EXEMPT 不是由 `{expected}` 派生——写死或换来源都能让豁免永久放行"]
    return []


def needs_problems(compare_lines: list[str], ci_ok_lines: list[str]) -> list[str]:
    """compare 必须依赖采集、且 ci-ok 必须依赖 compare——否则红也不拦。"""
    problems = []
    if f"needs: {CAPTURE_JOB}" not in compare_lines:
        problems.append(f"{COMPARE_JOB} 不再 `needs: {CAPTURE_JOB}`")
    for needed in (CAPTURE_JOB, COMPARE_JOB):
        if f"- {needed}" not in ci_ok_lines:
            problems.append(
                f"ci-ok.needs 里没有 {needed}——它红了也不会拦住 CI OK（required check 只认 ci-ok）"
            )
    return problems


def artifact_prefix(capture_lines: list[str]) -> str:
    """从 caller 的 `artifact_prefix` 反推前缀字面量（六处耦合的唯一基准）。"""
    for line in capture_lines:
        if line.startswith("artifact_prefix:"):
            value = line.split(":", 1)[1].strip()
            if not value.endswith(MATRIX_SIDE):
                pytest.fail(
                    f"`artifact_prefix: {value}` 不再是 `{MATRIX_SIDE}` 结尾的形态——"
                    "两侧 artifact 名不再由 matrix 决定？请同步本守门"
                )
            return value[: -len(MATRIX_SIDE)]
    pytest.fail(
        f"{CAPTURE_JOB} 里没有 `artifact_prefix:`——前缀改到别处声明了？请同步本守门"
    )


def naming_problems(prefix: str, compare_lines: list[str], stack_lines: list[str]) -> list[str]:
    """六处命名耦合必须与 caller 前缀同源。"""
    expected = [
        (compare_lines, "ci.yml e2e-compare 的 download pattern", f"pattern: {prefix}*"),
        *[
            (
                compare_lines,
                f"ci.yml e2e-compare 的 {side} 侧 --input",
                f"--input /tmp/raw/{prefix}{side}/{prefix}{side}.json",
            )
            for side in SIDES
        ],
        (
            stack_lines,
            "e2e-stack.yml 的 JSON 落盘路径",
            f"PLAYWRIGHT_JSON_OUTPUT_FILE: /tmp/{prefix}{INPUTS_SIDE}.json",
        ),
        (
            stack_lines,
            "e2e-stack.yml 的 raw JSON 上传 path",
            f"path: /tmp/{prefix}{INPUTS_SIDE}.json",
        ),
        (
            stack_lines,
            "e2e-stack.yml 的 raw JSON 上传 name",
            "name: ${{ inputs.artifact_prefix }}",
        ),
    ]
    return [
        f"{where} 应为 `{text}`——artifact 名由 caller 的 artifact_prefix 单点决定，"
        "只改一处会让 compare 采不到数据"
        for lines, where, text in expected
        if text not in lines
    ]


def input_block(text: str, name: str) -> list[str]:
    """切出 `on.workflow_call.inputs.<name>` 的原文行（inputs 条目缩进 6 空格）。"""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line == "  workflow_call:"), None)
    if start is None:
        return []
    end = next(
        (j for j in range(start + 1, len(lines)) if re.match(r"^  [\w-]+:\s*$", lines[j])),
        len(lines),
    )
    for i in range(start, end):
        if lines[i] != f"      {name}:":
            continue
        block = []
        for inner in lines[i + 1:]:
            if inner.strip() and len(inner) - len(inner.lstrip()) <= 6:
                break
            block.append(inner)
        return block
    return []


def trace_input_problems(stack_text: str) -> list[str]:
    """`trace` 取值的单点声明（#1190）→ 问题清单（空 = 合规）。

    默认值换成别的档不会让任何用例变红：`on-first-retry` 在 `--retries=0` 下不产 trace，
    等于把 #958 补上的失败证据再静默摘掉一次。
    """
    block = [line.strip() for line in input_block(stack_text, TRACE_INPUT)]
    if not block:
        return [
            f"workflow_call.inputs 里没有 `{TRACE_INPUT}` 入参——"
            "capture 的 trace 取值没有单点，A/B 采样与后续调整只能改步骤逻辑"
        ]
    if f"default: {TRACE_DEFAULT}" not in block:
        return [
            f"`{TRACE_INPUT}` 入参的 default 不是 `{TRACE_DEFAULT}`——"
            "config 缺省 on-first-retry 在 --retries=0 下永不产 trace，"
            "换默认值就等于静默丢掉 #958 的失败证据"
        ]
    return []


def capture_problems(stack_text: str, stack_lines: list[str], source: str) -> list[str]:
    """capture 分支、baseline 换目录步与上传产物分类「改了就静默失真」的结构约束。

    `--trace` 取值（#958/#1190）与 `--workers=2` 同属采集口径；#1195 起分片只产 blob，
    `if-no-files-found: error` 从「全局恰好 1 行（raw JSON）」演进为按产物类别收口：
    必需数据产物（`Upload shard blob`、`Upload raw JSON`）必须带 `error` 且不带
    `continue-on-error`，诊断品（`DIAGNOSTIC_UPLOAD_STEPS` 全部三项）必须带
    `continue-on-error: true` 且不得带 `error`（#414），且分片诊断品 `diag-*` 名带
    `-s${{ matrix.shard }}` 后缀（防同名上传失败被 continue-on-error 吞掉）。全局 `error` 行数也须
    恰好等于必需数据上传步数，防止其他未登记步骤偷挂 `error`。
    """
    problems = []
    run_lines = _run_lines_or_none(stack_text, CAPTURE_RUN_STEP, source)
    if run_lines is None:
        problems.append(f"找不到 `{CAPTURE_RUN_STEP}` 的 run 块——capture 采集步丢失或被改名")
    else:
        joined = " ".join(run_lines)
        for token in ("--retries=${{ inputs.retries }}", "--workers=2"):
            if token not in joined:
                problems.append(
                    f"capture 运行步丢了 `{token}`"
                    + ("（retry 会把 flaky 洗成 passed，形态对比失真）" if "retries" in token
                       else "（并发数一变，两侧时序分布不同，假 diff）")
                )
        if f"--trace {TRACE_EXPR}" not in joined:
            problems.append(
                f"capture 运行步没走 `--trace {TRACE_EXPR}`——取值必须由 inputs.trace 单点提供"
                f"（默认 {TRACE_DEFAULT}，#958）；写死或删掉都会让取证口径再度静默失效"
            )
    problems.extend(trace_input_problems(stack_text))
    swap_body = _body_lines_or_none(stack_text, SWAP_STEP, source)
    swap = _run_lines_or_none(stack_text, SWAP_STEP, source) or []
    if swap_body is None or f"if: inputs.mode == 'capture' && inputs.side == '{SIDES[0]}'" not in swap_body:
        problems.append(
            f"`{SWAP_STEP}` 的条件不再同时看 mode 与 side（或步骤丢失）——baseline 会被换到不该换的侧"
        )
    if "rm -rf frontend/e2e" not in swap:
        problems.append("swap 步丢了 `rm -rf frontend/e2e`——head 独有 spec 残留成并集")
    if not _lines_with(swap_body or [], f"PR_BASE_SHA: {BASE_SHA}"):
        problems.append("swap 步丢了 `PR_BASE_SHA` env——分叉点必须由 base.sha 参与计算（#827）")
    if not _lines_with(swap_body or [], f"PR_HEAD_SHA: {HEAD_SHA}"):
        problems.append("swap 步丢了 `PR_HEAD_SHA` env——少一半输入，merge-base 会退化成 base.sha")
    if FORK_ASSIGN not in swap:
        problems.append(
            "swap 步不再用分叉点：须为 `" + FORK_ASSIGN + "`——"
            "直接取 base.sha 会把 head 缺实现的用例误报成形态回归（#827）"
        )
    if FORK_CHECKOUT not in swap:
        problems.append(
            "swap 步的检出基准不再是分叉点（**带引号的** `$FORK_SHA`）——"
            "空值展开会让 baseline 静默等同 candidate，恒空 diff 且全绿（#490）"
        )

    for step in REQUIRED_DATA_UPLOAD_STEPS:
        body = _body_lines_or_none(stack_text, step, source)
        if body is None:
            problems.append(f"找不到必需数据上传步 `{step}`——产物链路不完整")
            continue
        if not _lines_with(body, "if-no-files-found: error"):
            problems.append(
                f"`{step}` 丢了 `if-no-files-found: error`——"
                "必需数据产物缺失必须响亮失败，不允许静默缺片/缺 raw JSON"
            )
        if _lines_with(body, "continue-on-error: true"):
            problems.append(f"必需数据上传步 `{step}` 不得带 `continue-on-error: true`")

    all_lines = code_lines(stack_text)
    moved = sum(1 for line in all_lines if line.startswith("if-no-files-found: error"))
    if moved != len(REQUIRED_DATA_UPLOAD_STEPS):
        problems.append(
            f"`if-no-files-found: error` 全文件有 {moved} 行（期望 {len(REQUIRED_DATA_UPLOAD_STEPS)} 行，"
            f"仅允许挂在 {list(REQUIRED_DATA_UPLOAD_STEPS)}）——诊断品缺文件不该染红 job（#414）"
        )
    for step in DIAGNOSTIC_UPLOAD_STEPS:
        body = _body_lines_or_none(stack_text, step, source)
        if body is None:
            problems.append(f"找不到诊断品上传步 `{step}`")
            continue
        if not _lines_with(body, "continue-on-error: true"):
            problems.append(f"诊断品步骤 `{step}` 丢了 continue-on-error: true（#414）")
        if _lines_with(body, "if-no-files-found: error"):
            problems.append(f"诊断品步骤 `{step}` 不得带 `if-no-files-found: error`（#414）")
    diag_ev = _body_lines_or_none(stack_text, DIAG_UPLOAD_STEP, source)
    if diag_ev is not None and not _lines_with(diag_ev, f"name: {DIAG_UPLOAD_NAME}"):
        problems.append(
            f"诊断品步骤 `{DIAG_UPLOAD_STEP}` 的 artifact 名必须是 `diag-<artifact_prefix>-s${{{{ matrix.shard }}}}`"
            "——丢了 shard 后缀会让两片同名上传硬失败并被 continue-on-error 静默吞掉"
        )
    return problems


def shard_topology_problems(stack_text: str, source: str = "e2e-stack.yml") -> list[str]:
    """#1195 分片（matrix shard=[1,2]）+ merge（摊平、2 片计数、merge-reports、canonical 产物）拓扑。"""
    problems: list[str] = []
    shard_num = 2
    e2e_lines = _job_lines_or_none(stack_text, "e2e", f"{source}:e2e")
    if e2e_lines is None:
        return [f"{source} 中找不到 `e2e` job"]
    if not _lines_with(e2e_lines, "fail-fast: false"):
        problems.append("e2e matrix 丢了 `fail-fast: false`——一片失败会取消另一片，掩盖缺片证据")
    shard_line = next((l for l in e2e_lines if l.startswith("shard:")), None)
    m = re.fullmatch(r"shard:\s*\[([^\]]*)\]", shard_line or "")
    shards = [x.strip() for x in m.group(1).split(",") if x.strip()] if m else []
    if shards != ["1", "2"]:
        problems.append(f"e2e matrix shard 必须是 `[1, 2]`（恰为 2 片），实际为 `{shard_line}`")
    else:
        shard_num = len(shards)

    # main 与 capture 两个运行步：都必须切 --shard、用 list,blob，且只写 shard 命名的 BLOB env。
    for step in (MAIN_RUN_STEP, CAPTURE_RUN_STEP):
        body = _body_lines_or_none(stack_text, step, source)
        run = _run_lines_or_none(stack_text, step, source)
        if body is None or run is None:
            problems.append(f"找不到 `{step}` 或其 run 块")
            continue
        joined = " ".join(run)
        if SHARD_ARG not in joined:
            problems.append(f"`{step}` 丢了 `{SHARD_ARG}`——未分片或分片参数来源不对")
        elif f"--shard=${{{{ matrix.shard }}}}/{shard_num}" not in joined:
            problems.append(f"`{step}` 的 `--shard` 分母与 matrix 片数（{shard_num}）不一致")
        if SHARD_REPORTER not in joined:
            problems.append(f"`{step}` 丢了 `{SHARD_REPORTER}`——分片须产 blob 供 merge 合并")
        if not _lines_with(body, f"{BLOB_OUTPUT_ENV}: {BLOB_OUTPUT_VALUE}"):
            problems.append(
                f"`{step}` 缺少唯一的 `{BLOB_OUTPUT_ENV}: {BLOB_OUTPUT_VALUE}`——"
                "blob 落盘名须含 artifact_prefix 与 matrix.shard"
            )
        if any(l.startswith("PLAYWRIGHT_JSON_OUTPUT_FILE") for l in body):
            problems.append(f"`{step}` 不应再直接产 `PLAYWRIGHT_JSON_OUTPUT_FILE`（JSON 由 merge 统一产出）")

    blob_body = _body_lines_or_none(stack_text, SHARD_UPLOAD_STEP, source)
    if blob_body is None:
        problems.append(f"缺少 `{SHARD_UPLOAD_STEP}` 步骤——少传一个分片 blob 会让 merge 只能静默合并单片")
    else:
        if not _lines_with(blob_body, f"name: {BLOB_UPLOAD_NAME}"):
            problems.append(
                f"`{SHARD_UPLOAD_STEP}` 的 artifact name 不是 `blob-<artifact_prefix>-s${{{{ matrix.shard }}}}`"
            )
        if not _lines_with(blob_body, f"path: {BLOB_OUTPUT_VALUE}"):
            problems.append(f"`{SHARD_UPLOAD_STEP}` 的上传 path 不是精确的 shard blob 文件路径")

    merge_lines = _job_lines_or_none(stack_text, MERGE_JOB, f"{source}:{MERGE_JOB}")
    if merge_lines is None:
        problems.append(f"{source} 缺少 `{MERGE_JOB}` job")
        return problems
    merge_props = _job_props(stack_text, MERGE_JOB, f"{source}:{MERGE_JOB}") or []
    if "needs: e2e" not in merge_props:
        problems.append(f"`{MERGE_JOB}` job 必须 `needs: e2e`")
    if "if: always()" not in merge_props:
        problems.append(f"`{MERGE_JOB}` job 必须 `if: always()`——某片失败时仍需 merge 显式报缺片")

    for required_in_merge in (DOWNLOAD_BLOBS_STEP, COUNT_STEP, MERGE_CAPTURE_STEP, MERGE_MAIN_STEP,
                              RAW_UPLOAD_STEP, "Upload Playwright report", MERGED_JSON_UPLOAD_STEP, FLAKY_STEP):
        if f"- name: {required_in_merge}" not in merge_lines:
            problems.append(f"`{MERGE_JOB}` job 内缺少步骤 `- name: {required_in_merge}`（被删或被挪出 merge）")

    mj_body = _body_lines_or_none(stack_text, MERGED_JSON_UPLOAD_STEP, source)
    if mj_body is not None:
        for expected_line, why in (
            (f"name: {MERGED_JSON_UPLOAD_NAME}", "内部产物名须含 merged-json- 前缀且不与 canonical 名冲突"),
            ("path: /tmp/e2e-flaky.json", "须上传 merge 产出的 main 合并 JSON"),
            ("retention-days: 3", "短保留 3 天，不长期占用产物配额"),
        ):
            if not _lines_with(mj_body, expected_line):
                problems.append(f"`{MERGED_JSON_UPLOAD_STEP}` 缺少 `{expected_line}`（{why}）")

    dl_body = _body_lines_or_none(stack_text, DOWNLOAD_BLOBS_STEP, source)
    if dl_body is not None:
        expected_pattern = "pattern: blob-${{ inputs.artifact_prefix }}-s*"
        if not _lines_with(dl_body, expected_pattern):
            problems.append(
                f"`{DOWNLOAD_BLOBS_STEP}` 的 pattern 必须是 `{expected_pattern}`——"
                "放宽成 `*` 或丢 artifact_prefix 会让 main/baseline/candidate 串片"
            )

    count_run = _run_lines_or_none(stack_text, COUNT_STEP, source)
    if count_run is not None:
        joined_count = " ".join(count_run)
        # 摊平：跨平台 POSIX/bash3.2 写法，不覆盖同名文件，merge 输入必须是单层 /tmp/blobs。
        if "find /tmp/blobs-dl" not in joined_count or "-print0" not in joined_count \
                or "read -r -d ''" not in joined_count or "set -C" not in joined_count \
                or 'cat "$f" > "/tmp/blobs/' not in joined_count:
            problems.append(
                f"`{COUNT_STEP}` 必须把 /tmp/blobs-dl 的 zip 摊平（find -print0 + read -d '' + set -C 不覆盖）到单层 /tmp/blobs——"
                "download-artifact 子目录直接喂 merge 会读到 0 个顶层 zip"
            )
        # 跨平台守门：macOS BSD userland 不支持这些 GNU 专属参数（L2 新 Nit），回退即判红。
        for non_portable in ("xargs -r", "xargs -0 -r", "cp -n", "--update=none", "-maxdepth", "-mindepth"):
            if non_portable in joined_count:
                problems.append(
                    f"`{COUNT_STEP}` 含非跨平台参数 `{non_portable}`（macOS 本地 TestShardCountRuntime 需直接可跑）"
                )
        if "shopt -s nullglob" not in joined_count or "ZIPS=(/tmp/blobs/*.zip)" not in joined_count \
                or "COUNT=${#ZIPS[@]}" not in joined_count:
            problems.append(f"`{COUNT_STEP}` 必须在摊平后的 /tmp/blobs 顶层 zip 上计数（nullglob 数组计数，不用 -maxdepth）")
        cond_text = f'if [ "$COUNT" -ne {shard_num} ]; then'
        if cond_text not in count_run:
            problems.append(
                f"`{COUNT_STEP}` 的判红条件必须是 `{cond_text}`（恰为 matrix 片数 {shard_num}，"
                "禁止 `-eq 1` / `-ge 1` / 只判 0 片等放宽）"
            )
        else:
            i_cond = count_run.index(cond_text)
            branch_end = next(
                (i for i in range(i_cond + 1, len(count_run)) if count_run[i] == "fi"),
                len(count_run),
            )
            branch = count_run[i_cond:branch_end]
            i_error = next((i for i, l in enumerate(branch) if "::error::" in l and "$COUNT" in l), None)
            if i_error is None:
                problems.append(f"`{COUNT_STEP}` 失败分支缺少打印实际片数的 `::error::` 注解")
            if not any(l.startswith("find ") for l in branch):
                problems.append(f"`{COUNT_STEP}` 失败分支缺少列出实际文件的 `find`")
            i_exit = next((i for i, l in enumerate(branch) if l == "exit 1"), None)
            if i_exit is None:
                problems.append(f"`{COUNT_STEP}` 失败分支没有显式 `exit 1`——缺片/0 片会被静默合并放行")
            elif i_error is None or i_error > i_exit:
                problems.append(f"`{COUNT_STEP}` 的 `exit 1` 必须排在 `::error::` 之后，否则报错进不了日志")

    for step, reporter, json_path in (
        (MERGE_CAPTURE_STEP, "json", f"/tmp/{RAW_JSON_PREFIX}{INPUTS_SIDE}.json"),
        (MERGE_MAIN_STEP, "html,json", "/tmp/e2e-flaky.json"),
    ):
        body = _body_lines_or_none(stack_text, step, source)
        run = _run_lines_or_none(stack_text, step, source)
        if body is None or run is None:
            if f"- name: {step}" in merge_lines:
                problems.append(f"`{step}` 缺少 run 块")
            continue
        joined = " ".join(run)
        expected_cmd = f"npx playwright merge-reports --reporter={reporter} /tmp/blobs"
        if not re.search(re.escape(expected_cmd) + r"(?:\s|$)", joined):
            problems.append(f"`{step}` 命令应为 `{expected_cmd}`——merge 输入须为摊平目录 /tmp/blobs")
        if not _lines_with(body, f"PLAYWRIGHT_JSON_OUTPUT_FILE: {json_path}"):
            problems.append(f"`{step}` 缺少 `PLAYWRIGHT_JSON_OUTPUT_FILE: {json_path}` 接线")
        if not _lines_with(body, "working-directory: frontend"):
            problems.append(f"`{step}` 缺少 `working-directory: frontend`（HTML 默认落 frontend/playwright-report）")
        for swallow in ("|| rc=$?", "|| true", "|| :"):
            if swallow in joined:
                problems.append(f"`{step}` 用 `{swallow}` 吞码——merge 只对 reporter 故障退出非 0，不应吞掉")
    return problems


def stack_structure_problems(stack_text: str) -> list[str]:
    """整份 e2e-stack.yml 的合成判据（真身总断言与反例共用入口）。"""
    return (
        capture_problems(stack_text, code_lines(stack_text), "e2e-stack.yml")
        + shard_topology_problems(stack_text)
        + flaky_wiring_problems(stack_text, source="e2e-stack.yml")
    )


def flaky_wiring_problems(stack_text: str, *, source: str) -> list[str]:
    """flaky 汇总 `--require-input` 的接线（#570 两档语义，#1195 outcome 源改为 merge 的 needs）。

    分片后主运行步在两个 shard runner 上各跑一次，单 runner 的 step outcome 不再代表全局：
    两档口径的判据必须是 merge job 的 `${{ needs.e2e.result }}`（且 merge `needs: e2e`、`if: always()`）。
    若改回 `steps.e2e_main.outcome`（本文件已无 `id: e2e_main`）或写死常量，GitHub 会把不存在的
    step 表达式解析成空串 ⇒ 条件恒假 ⇒ `--require-input` 静默失效。故这里钉死 env 精确来源。
    """
    problems: list[str] = []
    merge_lines = _job_lines_or_none(stack_text, MERGE_JOB, f"{source}:{MERGE_JOB}")
    if merge_lines is None or f"- name: {FLAKY_STEP}" not in merge_lines:
        problems.append(f"`{FLAKY_STEP}` 不在 `{MERGE_JOB}` job 内——合并后 JSON 在 merge job 产出")
    merge_props = _job_props(stack_text, MERGE_JOB, f"{source}:{MERGE_JOB}")
    if merge_props is not None and (
        "needs: e2e" not in merge_props or "if: always()" not in merge_props
    ):
        problems.append(f"`{MERGE_JOB}` 缺少 `needs: e2e` 或 `if: always()`，`needs.e2e.result` 无有效聚合来源")
    flaky_step = _body_lines_or_none(stack_text, FLAKY_STEP, source)
    run = _run_lines_or_none(stack_text, FLAKY_STEP, source)
    if flaky_step is None or run is None:
        problems.append(f"找不到 `{FLAKY_STEP}` 或其 run 块")
        return problems
    expected_env = f"{E2E_OUTCOME_ENV}: {E2E_NEEDS_RESULT}"
    if expected_env not in flaky_step:
        problems.append(
            f"`{FLAKY_STEP}` 的 {E2E_OUTCOME_ENV} 不再是 `{expected_env}`——"
            "outcome 改回不存在的 step id 或写死时表达式解析为空/恒真，"
            "`--require-input` 静默失效或恒判红（#491/#570/#1195）"
        )
    defaults = [i for i, line in enumerate(run) if line.startswith("ARGS=")]
    cond = [i for i, line in enumerate(run)
            if line.startswith("if ") and f"${E2E_OUTCOME_ENV}" in line and "success" in line]
    if not cond:
        problems.append(
            f"`{FLAKY_STEP}` 没有以 ${E2E_OUTCOME_ENV} 是否 success 为条件的分支——"
            "`--require-input` 要么恒生效（E2E 红了还判红，噪声）要么永不生效（静默空转），"
            "两档口径都不成立（#491/#570）"
        )
        return problems
    if not defaults or defaults[0] > cond[0]:
        problems.append(
            "条件分支前没有 `ARGS=` 的默认值初始化——bash -e 下 `[ cond ] && VAR=x` "
            "在条件为假时会让该步以 rc=1 结束（e2e-stack.yml 该步注释）"
        )
    # 判「在分支内」而不是「出现在条件行之后」：把赋值挪到 `fi` 后面同样脱离了两档口径
    # （变成恒生效），只按位置先后判会漏掉这种形态。找不到配对 `fi` 时退回「到末尾」。
    branch_end = next((i for i in range(cond[0] + 1, len(run)) if run[i] == "fi"), len(run))
    if not any("--require-input" in line for line in run[cond[0]:branch_end]):
        problems.append(
            f"`--require-input` 不在 success 分支内（`if … ${E2E_OUTCOME_ENV} … success` 与"
            "配对的 `fi` 之间）——E2E 成功却缺 JSON 产物时门禁不判红，"
            "json reporter 的 wiring 断了也全绿（#491 的收口判据）"
        )
    if not any("e2e_flaky_summary.py" in line and "$ARGS" in line for line in run):
        problems.append("汇总调用没有带上 `$ARGS`——条件算出的参数没有生效路径，两档口径形同虚设")
    return problems


# ============================================================================
# 反例底本：合规形态（与真身同形，但由本文件自持，见类注释）
# ============================================================================

COMPLIANT_JUDGE_BODY = """
rc=0
python3 scripts/e2e_morph_compare.py --base /tmp/base.tsv --candidate /tmp/cand.tsv --summary "$GITHUB_STEP_SUMMARY" || rc=$?
if [ "$rc" -eq 0 ]; then echo "✅ 形态一致（无形态列差异）"; exit 0; fi
if [ "$rc" -eq 1 ] && [ "$EXEMPT" = "true" ]; then
  echo "::warning::形态列有差异，经标签放行"
  exit 0
fi
if [ "$rc" -ne 1 ]; then
  echo "::error::形态对比脚本异常退出"
else
  echo "::error::E2E 形态非预期变化"
fi
exit 1
"""


def compliant_naming(prefix: str) -> tuple[list[str], list[str]]:
    """六处命名耦合的合规行文本（真身断言的是**同一批**字符串）。"""
    return (
        [
            f"pattern: {prefix}*",
            *[
                f"--input /tmp/raw/{prefix}{side}/{prefix}{side}.json"
                for side in SIDES
            ],
        ],
        [
            f"PLAYWRIGHT_JSON_OUTPUT_FILE: /tmp/{prefix}{INPUTS_SIDE}.json",
            f"path: /tmp/{prefix}{INPUTS_SIDE}.json",
            "name: ${{ inputs.artifact_prefix }}",
        ],
    )


def compliant_needs() -> tuple[list[str], list[str]]:
    return (
        [f"needs: {CAPTURE_JOB}"],
        [f"- {CAPTURE_JOB}", f"- {COMPARE_JOB}"],
    )


def compliant_shard_stack() -> str:
    """#1195 分片 + merge + capture/flaky 完整合规底本（step 头缩进与真身一致：6 空格）。

    capture、shard 拓扑、flaky 三组判据共用同一份自持底本，真身结构演进时反例仍能独立运行。
    """
    return "\n".join(
        [
            "  workflow_call:",
            "    inputs:",
            f"      {TRACE_INPUT}:",
            "        required: false",
            "        type: string",
            f"        default: {TRACE_DEFAULT}",
            "  e2e:",
            "    strategy:",
            "      fail-fast: false",
            "      matrix:",
            "        shard: [1, 2]",
            f"      - name: {SWAP_STEP}",
            f"        if: inputs.mode == 'capture' && inputs.side == '{SIDES[0]}'",
            "        env:",
            f"          PR_BASE_SHA: {BASE_SHA}",
            f"          PR_HEAD_SHA: {HEAD_SHA}",
            "        run: |",
            "          rm -rf frontend/e2e",
            f"          {FORK_ASSIGN}",
            '          if [ "$FORK_SHA" != "$PR_BASE_SHA" ]; then',
            '            echo "::notice::PR 分支落后 base，baseline e2e 按分叉点检出（#827）"',
            "          fi",
            f"          {FORK_CHECKOUT}",
            f"      - name: {MAIN_RUN_STEP}",
            "        if: inputs.mode == 'main'",
            "        working-directory: frontend",
            "        env:",
            f"          {BLOB_OUTPUT_ENV}: {BLOB_OUTPUT_VALUE}",
            "        run: |",
            "          npx playwright test --retries=${{ inputs.retries }} \\",
            f"            --shard=${{{{ matrix.shard }}}}/2 {SHARD_REPORTER}",
            f"      - name: {CAPTURE_RUN_STEP}",
            "        if: inputs.mode == 'capture'",
            "        working-directory: frontend",
            "        env:",
            f"          {BLOB_OUTPUT_ENV}: {BLOB_OUTPUT_VALUE}",
            "        run: |",
            "          rc=0",
            "          npx playwright test --retries=${{ inputs.retries }} --workers=2 \\",
            f"            --trace {TRACE_EXPR} {SHARD_ARG} {SHARD_REPORTER} || rc=$?",
            '          echo "playwright rc=$rc"',
            f"      - name: {SHARD_UPLOAD_STEP}",
            "        if: always()",
            "        uses: actions/upload-artifact@v7",
            "        with:",
            f"          name: {BLOB_UPLOAD_NAME}",
            f"          path: {BLOB_OUTPUT_VALUE}",
            "          retention-days: 14",
            "          if-no-files-found: error",
            "      - name: Upload failure evidence",
            "        if: always()",
            "        continue-on-error: true",
            "        uses: actions/upload-artifact@v7",
            "        with:",
            "          name: diag-${{ inputs.artifact_prefix }}-s${{ matrix.shard }}",
            "          if-no-files-found: warn",
            f"  {MERGE_JOB}:",
            "    needs: e2e",
            "    if: always()",
            "    runs-on: ubuntu-24.04",
            "    steps:",
            f"      - name: {DOWNLOAD_BLOBS_STEP}",
            "        uses: actions/download-artifact@v8",
            "        with:",
            "          pattern: blob-${{ inputs.artifact_prefix }}-s*",
            "          path: /tmp/blobs-dl",
            f"      - name: {COUNT_STEP}",
            "        if: always()",
            "        run: |",
            "          set -euo pipefail",
            "          rm -rf /tmp/blobs && mkdir -p /tmp/blobs",
            "          mkdir -p /tmp/blobs-dl",
            "          find /tmp/blobs-dl -type f -name '*.zip' -print0 | while IFS= read -r -d '' f; do",
            '            if ( set -C; cat "$f" > "/tmp/blobs/$(basename "$f")" ) 2>/dev/null; then',
            "              :",
            "            fi",
            "          done",
            "          shopt -s nullglob",
            "          ZIPS=(/tmp/blobs/*.zip)",
            "          COUNT=${#ZIPS[@]}",
            '          if [ "$COUNT" -ne 2 ]; then',
            '            echo "::error::期望 2 个 shard blob，实际 $COUNT 个（artifact_prefix=${{ inputs.artifact_prefix }}）"',
            "            find /tmp/blobs-dl -type f -print",
            "            find /tmp/blobs -type f -print",
            "            exit 1",
            "          fi",
            f"      - name: {MERGE_CAPTURE_STEP}",
            "        if: inputs.mode == 'capture'",
            "        working-directory: frontend",
            "        env:",
            f"          PLAYWRIGHT_JSON_OUTPUT_FILE: /tmp/{RAW_JSON_PREFIX}{INPUTS_SIDE}.json",
            "        run: |",
            "          npx playwright merge-reports --reporter=json /tmp/blobs",
            f"      - name: {MERGE_MAIN_STEP}",
            "        if: inputs.mode == 'main'",
            "        working-directory: frontend",
            "        env:",
            "          PLAYWRIGHT_JSON_OUTPUT_FILE: /tmp/e2e-flaky.json",
            "        run: |",
            "          npx playwright merge-reports --reporter=html,json /tmp/blobs",
            f"      - name: {RAW_UPLOAD_STEP}",
            "        if: always() && inputs.mode == 'capture'",
            "        uses: actions/upload-artifact@v7",
            "        with:",
            "          name: ${{ inputs.artifact_prefix }}",
            f"          path: /tmp/{RAW_JSON_PREFIX}{INPUTS_SIDE}.json",
            "          if-no-files-found: error",
            "      - name: Upload Playwright report",
            "        if: always() && inputs.mode == 'main'",
            "        continue-on-error: true",
            "        uses: actions/upload-artifact@v7",
            "        with:",
            "          name: ${{ inputs.artifact_prefix }}",
            "          path: frontend/playwright-report/",
            f"      - name: {MERGED_JSON_UPLOAD_STEP}",
            "        if: always() && inputs.mode == 'main'",
            "        continue-on-error: true",
            "        uses: actions/upload-artifact@v7",
            "        with:",
            f"          name: {MERGED_JSON_UPLOAD_NAME}",
            "          path: /tmp/e2e-flaky.json",
            "          retention-days: 3",
            "          if-no-files-found: warn",
            f"      - name: {FLAKY_STEP}",
            "        if: always() && inputs.mode == 'main'",
            "        env:",
            f"          {E2E_OUTCOME_ENV}: {E2E_NEEDS_RESULT}",
            "        run: |",
            '          ARGS=""',
            f'          if [ "${E2E_OUTCOME_ENV}" = "success" ]; then',
            '            ARGS="--require-input"',
            "          fi",
            '          python3 scripts/e2e_flaky_summary.py --input /tmp/e2e-flaky.json $ARGS'
            ' >> "$GITHUB_STEP_SUMMARY"',
        ]
    )


def compliant_capture_stack() -> str:
    """capture / flaky 反例底本（#1195 起统一复用完整分片底本）。"""
    return compliant_shard_stack()


def compliant_flaky_stack() -> str:
    """flaky 汇总接线的合规骨架（#1195 起 outcome 取 `needs.e2e.result`）。"""
    return compliant_shard_stack()


# ============================================================================
# 真身
# ============================================================================


@pytest.fixture(scope="module")
def ci_text() -> str:
    return CI_YML.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def stack_text() -> str:
    return STACK_YML.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def capture_block(ci_text) -> str:
    return job_block(ci_text, job=CAPTURE_JOB, source=f"ci.yml:{CAPTURE_JOB}")


@pytest.fixture(scope="module")
def compare_block(ci_text) -> str:
    return job_block(ci_text, job=COMPARE_JOB, source=f"ci.yml:{COMPARE_JOB}")


@pytest.fixture(scope="module")
def ci_ok_block(ci_text) -> str:
    return job_block(ci_text, job="ci-ok", source="ci.yml:ci-ok")


@pytest.fixture(scope="module")
def judge_body(ci_text) -> str:
    return step_run_block(ci_text, step=DIFF_STEP, source="ci.yml:e2e-compare")


@pytest.fixture(scope="module")
def prefix(capture_block) -> str:
    return artifact_prefix(code_lines(capture_block))


class TestJudgeBody:
    """判定体：#490 的第一条——它过去在任何用例里都没有对应断言。"""

    def test_compliant_template_is_compliant(self):
        """底本自身必须过判据，否则下面的反例组全在跟影子较劲。"""
        assert judge_body_problems(COMPLIANT_JUDGE_BODY) == []

    def test_real_judge_body_is_compliant(self, judge_body):
        problems = judge_body_problems(judge_body)
        assert not problems, "ci.yml 的 Diff morphology 判定体不再满足：" + "；".join(problems)

    def test_exempt_derives_from_the_label(self, compare_block):
        problems = exempt_problems(code_lines(compare_block))
        assert not problems, "；".join(problems)

    def test_compare_is_wired_into_the_gate(self, compare_block, ci_ok_block):
        problems = needs_problems(code_lines(compare_block), code_lines(ci_ok_block))
        assert not problems, "；".join(problems)

    def test_capture_stays_morph_gated(self, capture_block):
        """"只改 e2e 形态输入才跑两轮全量 E2E"——去掉这个条件等于每次 PR 白跑两轮。"""
        assert (
            "if: needs.changes.outputs.e2e_morph == 'true'"
            in code_lines(capture_block)
        ), f"{CAPTURE_JOB} 不再由 e2e_morph 触发，形态采集会变成常跑开销"


class TestArtifactNaming:
    def test_naming_sites_are_single_sourced(self, prefix, compare_block, stack_text):
        # #1195 后 JSON 落盘 env 与 raw 上传 path 移到 merge job：全文件查，但仍逐处钉精确字符串。
        problems = naming_problems(
            prefix, code_lines(compare_block), code_lines(stack_text)
        )
        assert not problems, "；".join(problems)

    def test_prefix_is_the_registered_literal(self, prefix):
        """前缀改名必须显式登记（连同下一条例外的引用点清单）。"""
        assert prefix == "e2e-raw-", (
            f"caller 声明的 artifact 前缀是 {prefix!r}，与本守门登记的 literal 不一致"
            "——改名请同步 PREFIX_LITERAL_SITES 与本条"
        )

    def test_every_prefix_literal_is_registered(self, prefix):
        """workflow 里该前缀的字面量位点数 == 登记清单。

        job 块只覆盖到下一个同级键，故 workflow 级文本（input description、其他 job）
        里的引用在判定面之外——没有这条，新增一处没登记的引用点就是守门的盲区，
        而「守门看不见的位置」比「守门判失败」更坏。
        """
        seen = {}
        for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
            count = sum(
                1 for line in path.read_text(encoding="utf-8").splitlines()
                if prefix in line
            )
            if count:
                seen[str(path.relative_to(REPO_ROOT))] = count
        assert seen == PREFIX_LITERAL_SITES, (
            f"实际引用点 {seen} ≠ 登记清单 {PREFIX_LITERAL_SITES}——"
            "新增/删除引用点时同步本清单（前缀六处同源由 TestArtifactNaming 另一条守）"
        )


class TestCaptureStructure:
    def test_real_capture_branch_is_pinned(self, stack_text):
        problems = capture_problems(
            stack_text,
            code_lines(stack_text),
            "e2e-stack.yml",
        )
        assert not problems, "e2e-stack.yml 的 capture 分支不再满足：" + "；".join(problems)

    def test_compliant_capture_template_is_compliant(self):
        text = compliant_capture_stack()
        assert capture_problems(text, code_lines(text), "合成 capture") == []


class TestShardTopology:
    """#1195：2 shard × 2 workers + merge 合并回 canonical 单 JSON 的结构不变量（SPEC §5）。"""

    def test_compliant_shard_template_is_compliant(self):
        assert stack_structure_problems(compliant_shard_stack()) == []

    def test_real_shard_topology_is_pinned(self, stack_text):
        problems = stack_structure_problems(stack_text)
        assert not problems, "e2e-stack.yml 的分片/合并拓扑不满足：" + "；".join(problems)

    def test_shard_count_matrix_arg_and_artifact_suffix_agree(self, stack_text):
        """matrix 恰 2 片、`--shard` 分母、计数条件与 blob 名后缀同源（真身显式核对）。"""
        e2e = code_lines(job_block(stack_text, job="e2e", source="e2e-stack.yml:e2e"))
        merge = code_lines(job_block(stack_text, job=MERGE_JOB, source="e2e-stack.yml:merge"))
        assert "shard: [1, 2]" in e2e
        for step in (MAIN_RUN_STEP, CAPTURE_RUN_STEP):
            run = " ".join(code_lines(step_run_block(stack_text, step=step, source="e2e-stack.yml")))
            m = re.search(r"--shard=\$\{\{ matrix\.shard \}\}/(\d+)", run)
            assert m and m.group(1) == "2", f"{step} 的 --shard 分母应为 2：{run}"
        assert f"name: {BLOB_UPLOAD_NAME}" in e2e
        assert 'if [ "$COUNT" -ne 2 ]; then' in merge

    def test_blob_artifact_is_not_consumed_by_compare(self, ci_text):
        """Q3① 方案 A：compare 下载仍只认 canonical e2e-raw-*，blob/diag 不被下游按名消费。"""
        compare = code_lines(job_block(ci_text, job=COMPARE_JOB, source=f"ci.yml:{COMPARE_JOB}"))
        assert "pattern: e2e-raw-*" in compare
        assert not any("blob-" in line or "diag-" in line for line in compare)


class TestFlakyWiring:
    """#570（两档语义）+ #1195（outcome 源迁移到 `needs.e2e.result`）的接线守门。

    分片后主运行步分散在两个 runner，flaky 步必须在 merge job 以聚合结果
    `${{ needs.e2e.result }}` 为判据；若断源或改回旧的 step id，条件恒假会让
    `--require-input` 静默失效（#570 的同类假绿灯）。
    """

    def test_real_flaky_wiring_is_pinned(self, stack_text):
        problems = flaky_wiring_problems(stack_text, source="e2e-stack.yml")
        assert not problems, "e2e-stack.yml 的 flaky 汇总接线不再满足：" + "；".join(problems)


# ============================================================================
# 反例：守门本身必须会红（全部走合成文本，真身结构漂移时这组仍要能跑）
# ============================================================================


class TestGuardIsDiscriminating:
    """每条注入一个违规形态，判据必须认出——否则上面那些断言只是不会红的空跑。"""

    def test_dropped_exit_one_is_caught(self):
        assert judge_body_problems(COMPLIANT_JUDGE_BODY.replace("\nexit 1\n", "\n"))

    def test_exit_one_before_the_error_annotation_is_caught(self):
        """"先红着退出、再打注解"看似等价，实际是让 ::error:: 永远进不了日志。"""
        mutated = COMPLIANT_JUDGE_BODY.replace(
            "fi\nexit 1\n",
            "exit 1\nfi\n",
        )
        assert mutated != COMPLIANT_JUDGE_BODY
        assert judge_body_problems(mutated)

    def test_exempt_without_exit_is_caught(self):
        mutated = COMPLIANT_JUDGE_BODY.replace('  echo "::warning::形态列有差异，经标签放行"\n  exit 0\n',
                                               '  echo "::warning::形态列有差异，经标签放行"\n')
        assert mutated != COMPLIANT_JUDGE_BODY
        assert judge_body_problems(mutated)

    def test_bare_diff_instead_of_the_script_is_caught(self):
        """判定本体必须是对比脚本：退回整份 TSV 的 diff 就是 #957 要消灭的形态。"""
        mutated = COMPLIANT_JUDGE_BODY.replace(
            "python3 scripts/e2e_morph_compare.py --base /tmp/base.tsv"
            ' --candidate /tmp/cand.tsv --summary "$GITHUB_STEP_SUMMARY" || rc=$?',
            "diff /tmp/base.tsv /tmp/cand.tsv > /tmp/morph.diff || rc=$?",
        )
        assert mutated != COMPLIANT_JUDGE_BODY
        problems = judge_body_problems(mutated)
        assert any("对比脚本" in p for p in problems), problems

    def test_missing_summary_input_is_caught(self):
        """结果列差异只披露——Summary 是它的唯一可见通道，丢了就等于静默。"""
        mutated = COMPLIANT_JUDGE_BODY.replace(' --summary "$GITHUB_STEP_SUMMARY"', "")
        assert mutated != COMPLIANT_JUDGE_BODY
        problems = judge_body_problems(mutated)
        assert any("Step Summary" in p for p in problems), problems

    def test_swallowed_rc_is_caught(self):
        mutated = COMPLIANT_JUDGE_BODY.replace("|| rc=$?", "|| true")
        assert mutated != COMPLIANT_JUDGE_BODY
        problems = judge_body_problems(mutated)
        assert any("吞掉" in p for p in problems), problems

    def test_exempt_not_limited_to_rc_one_is_caught(self):
        """豁免只该放行形态差异（rc=1）；输入无效（rc=2）被一起放行就是静默假绿。"""
        mutated = COMPLIANT_JUDGE_BODY.replace(
            'if [ "$rc" -eq 1 ] && [ "$EXEMPT" = "true" ]; then',
            'if [ "$EXEMPT" = "true" ]; then',
        )
        assert mutated != COMPLIANT_JUDGE_BODY
        problems = judge_body_problems(mutated)
        assert any("豁免分支没有限定" in p for p in problems), problems

    def test_missing_rc_fatal_branch_is_caught(self):
        mutated = COMPLIANT_JUDGE_BODY.replace(
            'if [ "$rc" -ne 1 ]; then\n'
            '  echo "::error::形态对比脚本异常退出"\n'
            "else\n"
            '  echo "::error::E2E 形态非预期变化"\n'
            "fi\n",
            'echo "::error::E2E 形态非预期变化"\n',
        )
        assert mutated != COMPLIANT_JUDGE_BODY
        problems = judge_body_problems(mutated)
        assert any("rc≠1" in p for p in problems), problems

    def test_diff_step_cannot_be_continue_on_error(self, ci_text):
        """step 级 continue-on-error 会让判定体的 exit 1 完全失效。"""
        body = code_lines(step_body(ci_text, step=DIFF_STEP, source="ci.yml:e2e-compare"))
        assert not any("continue-on-error: true" in line for line in body), (
            f"{DIFF_STEP} 不允许 continue-on-error——判定体的 exit 1 会被 job 结果吞掉"
        )

    def test_hardcoded_exempt_is_caught(self):
        assert exempt_problems(["EXEMPT: true"])
        assert exempt_problems(code_lines(COMPLIANT_JUDGE_BODY))
        assert not exempt_problems(
            [f"EXEMPT: ${{{{ contains(github.event.pull_request.labels.*.name, "
             f"'{MORPH_LABEL}') }}}}", "run: |"]
        )

    def test_compare_removed_from_ci_ok_is_caught(self):
        compare, ci_ok = compliant_needs()
        assert not needs_problems(compare, ci_ok)
        assert needs_problems(compare, [x for x in ci_ok if x != f"- {COMPARE_JOB}"])
        assert needs_problems([], ci_ok)

    def test_single_sited_prefix_rename_is_caught(self):
        """只改 caller 前缀（其余五处仍是旧名）必须被逐处点名。

        刻意不借用真身的前缀（不 request prefix）：这组反例要在 workflow 结构漂移时
        照样能跑，而且「改名后的新前缀」与「真身当前前缀」撞车时，断言会变成空跑。
        """
        old, new = "e2e-raw-", "e2e-shape-"
        compare, stack = compliant_naming(old)
        assert not naming_problems(old, compare, stack)
        problems = naming_problems(new, compare, stack)
        assert len(problems) == 5, f"改名后只报出 {len(problems)} 处，期望 5 处（caller 自身不算）"
        assert all(new in p for p in problems), "报错必须给出该改成的样子，否则又要人肉比对"

    def test_capture_workers_lost_is_caught(self):
        mutated = compliant_capture_stack().replace(" --workers=2", "")
        assert capture_problems(mutated, code_lines(mutated), "合成 capture")

    def test_capture_trace_lost_is_caught(self):
        """#958：删掉 trace 开关不会让任何用例变红，只会让下次抖动红没有证据可查。"""
        mutated = compliant_capture_stack().replace(f" --trace {TRACE_EXPR}", "")
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("trace" in p for p in problems), problems

    def test_capture_trace_hardcoded_is_caught(self):
        """#1190：写死取值会绕开 inputs.trace 单点——默认值再被改也看不出差异，A/B 无从下手。"""
        mutated = compliant_capture_stack().replace(
            f"--trace {TRACE_EXPR}", f"--trace {TRACE_DEFAULT}"
        )
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("trace" in p for p in problems), problems

    def test_capture_trace_default_weakened_is_caught(self):
        """#958：默认值换成别的档等于静默丢失败证据（on-first-retry + retries=0 无 trace）。"""
        mutated = compliant_capture_stack().replace(
            f"default: {TRACE_DEFAULT}", "default: off"
        )
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("trace" in p for p in problems), problems

    def test_capture_trace_declaration_missing_is_caught(self):
        """#1190：整段删掉 `workflow_call.inputs.trace` 等于 capture 没有取值来源，
        步骤里的 `${{ inputs.trace }}` 会在运行期展开成空值——不红就会静默退化成
        「trace 参数是空串」，正是 #958 要防的那类无声失效。"""
        mutated = compliant_capture_stack().replace(
            f"      {TRACE_INPUT}:\n"
            "        required: false\n"
            "        type: string\n"
            f"        default: {TRACE_DEFAULT}\n",
            "",
        )
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("inputs" in p for p in problems), problems

    def test_baseline_sha_regression_is_caught(self):
        """#827：对照基线改回 base.sha 必须被点名，否则落后分支的假回归会复活。"""
        mutated = compliant_capture_stack().replace(
            FORK_CHECKOUT, 'git checkout "$PR_BASE_SHA" -- frontend/e2e'
        )
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("分叉点" in p for p in problems), problems

    def test_unquoted_fork_sha_is_caught(self):
        mutated = compliant_capture_stack().replace(FORK_CHECKOUT, "git checkout $FORK_SHA -- frontend/e2e")
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("引号" in p for p in problems), problems

    def test_missing_head_env_is_caught(self):
        mutated = compliant_capture_stack().replace(f"          PR_HEAD_SHA: {HEAD_SHA}\n", "")
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("PR_HEAD_SHA" in p for p in problems), problems

    def test_fork_assign_reverted_to_base_sha_is_caught(self):
        """#827：分叉点赋值改回直取 base.sha（checkout 行不动）必须被点名——这是最自然的回退形态。"""
        mutated = compliant_capture_stack().replace(FORK_ASSIGN, 'FORK_SHA="$PR_BASE_SHA"')
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("分叉点" in p for p in problems), problems

    def test_missing_base_env_is_caught(self):
        mutated = compliant_capture_stack().replace(f"          PR_BASE_SHA: {BASE_SHA}\n", "")
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any("PR_BASE_SHA" in p for p in problems), problems

    def test_swap_condition_degraded_to_mode_is_caught(self):
        mutated = compliant_capture_stack().replace(
            f"        if: inputs.mode == 'capture' && inputs.side == '{SIDES[0]}'",
            "        if: inputs.mode == 'capture'",
        )
        assert capture_problems(mutated, code_lines(mutated), "合成 capture")

    def test_missing_rm_rf_is_caught(self):
        mutated = compliant_capture_stack().replace("          rm -rf frontend/e2e\n", "")
        assert capture_problems(mutated, code_lines(mutated), "合成 capture")

    def test_if_no_files_found_moved_to_a_diagnostic_is_caught(self):
        """#1195 演进：必需数据步丢 error 且诊断品偷挂 error → 必须同时点名两边。"""
        raw_path_block = (
            f"          path: /tmp/{RAW_JSON_PREFIX}{INPUTS_SIDE}.json\n"
            "          if-no-files-found: error\n"
        )
        base = compliant_capture_stack()
        assert raw_path_block in base
        mutated = base.replace(
            raw_path_block,
            f"          path: /tmp/{RAW_JSON_PREFIX}{INPUTS_SIDE}.json\n",
        ).replace(
            "      - name: Upload failure evidence\n        if: always()\n        continue-on-error: true\n",
            "      - name: Upload failure evidence\n        if: always()\n        continue-on-error: true\n"
            "        if-no-files-found: error\n",
        )
        assert mutated != base
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any(RAW_UPLOAD_STEP in p for p in problems), problems
        assert any("Upload failure evidence" in p and "if-no-files-found" in p for p in problems), problems

    def test_compliant_capture_template_is_compliant(self):
        text = compliant_capture_stack()
        assert capture_problems(text, code_lines(text), "合成 capture") == []

    # ---- flaky 汇总的 outcome 接线（#570 两档语义 + #1195 `needs.e2e.result`）----

    def test_compliant_flaky_template_is_compliant(self):
        text = compliant_flaky_stack()
        assert flaky_wiring_problems(text, source="合成 flaky") == []

    def test_outcome_reverted_to_nonexistent_step_id_is_caught(self):
        """SPEC §5：outcome 改回不存在的 step id（#1195 已移除 id: e2e_main）→ 条件恒假静默绿。"""
        base = compliant_flaky_stack()
        for ghost in ("steps.e2e_main.outcome", "steps.does_not_exist.outcome"):
            mutated = base.replace(
                f"{E2E_OUTCOME_ENV}: {E2E_NEEDS_RESULT}",
                f"{E2E_OUTCOME_ENV}: ${{{{ {ghost} }}}}",
            )
            assert mutated != base
            problems = flaky_wiring_problems(mutated, source="合成 flaky")
            assert len(problems) == 1 and E2E_OUTCOME_ENV in problems[0], problems

    def test_outcome_hardcoded_success_is_caught(self):
        """写死 success 让 `--require-input` 恒生效（E2E 已红还叠加噪声）或绕开聚合结果。"""
        base = compliant_flaky_stack()
        mutated = base.replace(
            f"{E2E_OUTCOME_ENV}: {E2E_NEEDS_RESULT}",
            f'{E2E_OUTCOME_ENV}: "success"',
        )
        assert mutated != base
        assert flaky_wiring_problems(mutated, source="合成 flaky")

    def test_merge_needs_or_always_lost_is_caught(self):
        """merge 丢了 needs: e2e / if: always() → needs.e2e.result 无有效聚合来源。"""
        base = compliant_flaky_stack()
        mutated_needs = base.replace(f"  {MERGE_JOB}:\n    needs: e2e\n", f"  {MERGE_JOB}:\n")
        assert mutated_needs != base
        assert flaky_wiring_problems(mutated_needs, source="合成 flaky")
        mutated_if = base.replace(
            f"  {MERGE_JOB}:\n    needs: e2e\n    if: always()\n",
            f"  {MERGE_JOB}:\n    needs: e2e\n",
        )
        assert mutated_if != base
        assert flaky_wiring_problems(mutated_if, source="合成 flaky")

    def test_dropped_outcome_condition_is_caught(self):
        """没有以 outcome 为判据的分支 → 两档口径整体不成立"""
        mutated = compliant_flaky_stack().replace(
            '          if [ "$E2E_OUTCOME" = "success" ]; then\n', ""
        )
        assert mutated != compliant_flaky_stack()
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert any(E2E_OUTCOME_ENV in p for p in problems), problems

    def test_dropped_args_default_is_caught(self):
        """少了 `ARGS=` 默认值初始化：bash -e 下条件为假会让该步 rc=1"""
        mutated = compliant_flaky_stack().replace('          ARGS=""\n', "")
        assert mutated != compliant_flaky_stack()
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert any("ARGS=" in p for p in problems), problems

    def test_require_input_hoisted_above_the_branch_is_caught(self):
        """挪到条件之前 = 恒生效（E2E 红了还判红），两档口径同样不成立"""
        mutated = compliant_flaky_stack().replace(
            '          ARGS=""\n', '          ARGS="--require-input"\n'
        ).replace('            ARGS="--require-input"\n', "")
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert any("--require-input" in p for p in problems), problems

    def test_require_input_after_the_branch_is_caught(self):
        """挪到 `fi` 之后也是「不在 success 分支内」——只判「出现在条件行之后」会漏掉"""
        mutated = compliant_flaky_stack().replace(
            '            ARGS="--require-input"\n          fi\n',
            '          fi\n          ARGS="--require-input"\n',
        )
        assert mutated != compliant_flaky_stack()
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert any("--require-input" in p for p in problems), problems

    def test_dropped_args_from_the_call_is_caught(self):
        """汇总调用不带 `$ARGS`：条件算出来的参数没有生效路径"""
        mutated = compliant_flaky_stack().replace(" $ARGS", "")
        assert mutated != compliant_flaky_stack()
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert any("$ARGS" in p for p in problems), problems

    # ---- #1195 分片与 merge 拓扑变异（SPEC §5 点名清单）----

    def test_count_step_deleted_is_caught(self):
        base = compliant_shard_stack()
        mutated = remove_step_block(base, COUNT_STEP)
        assert mutated != base and f"- name: {COUNT_STEP}" not in mutated
        problems = shard_topology_problems(mutated)
        assert any(COUNT_STEP in p for p in problems), problems
        assert stack_structure_problems(mutated)

    def test_count_condition_relaxed_to_eq1_or_ge1_is_caught(self):
        base = compliant_shard_stack()
        for bad in ('if [ "$COUNT" -eq 1 ]; then', 'if [ "$COUNT" -ge 1 ]; then',
                    'if [ "$COUNT" -ne 1 ]; then'):
            mutated = base.replace('if [ "$COUNT" -ne 2 ]; then', bad)
            assert mutated != base
            problems = shard_topology_problems(mutated)
            assert any("判红条件" in p for p in problems), (bad, problems)

    def test_blob_upload_step_missing_is_caught(self):
        base = compliant_shard_stack()
        mutated = remove_step_block(base, SHARD_UPLOAD_STEP)
        assert mutated != base and SHARD_UPLOAD_STEP not in mutated
        problems = shard_topology_problems(mutated)
        assert any(SHARD_UPLOAD_STEP in p for p in problems), problems

    def test_blob_artifact_suffix_dropped_is_caught(self):
        """blob artifact 名丢 `-s${{ matrix.shard }}` 后缀 → 两片同名上传硬冲突/覆盖。"""
        base = compliant_shard_stack()
        mutated = base.replace(f"name: {BLOB_UPLOAD_NAME}", "name: blob-${{ inputs.artifact_prefix }}")
        assert mutated != base
        assert shard_topology_problems(mutated)

    def test_merge_tolerating_zero_or_single_shard_is_caught(self):
        """merge 容忍 0 片/1 片：删 exit 1、exit 0、或条件放宽成 `-lt 1`（1 片静默合并）。"""
        base = compliant_shard_stack()
        m1 = base.replace("            exit 1\n", "")
        assert m1 != base
        assert shard_topology_problems(m1)
        m2 = base.replace("            exit 1\n", "            exit 0\n")
        assert m2 != base
        assert shard_topology_problems(m2)
        m3 = base.replace('if [ "$COUNT" -ne 2 ]; then', 'if [ "$COUNT" -lt 1 ]; then')
        assert m3 != base
        assert shard_topology_problems(m3)

    def test_download_pattern_relaxed_to_wildcard_is_caught(self):
        base = compliant_shard_stack()
        for bad in ("pattern: *", "pattern: blob-*"):
            mutated = base.replace("pattern: blob-${{ inputs.artifact_prefix }}-s*", bad)
            assert mutated != base
            problems = shard_topology_problems(mutated)
            assert any("pattern" in p for p in problems), (bad, problems)

    def test_merge_input_points_to_unflattened_dir_is_caught(self):
        """merge 直接吃 /tmp/blobs-dl（多子目录未摊平）或去掉摊平 cp → 0 顶层 zip。"""
        base = compliant_shard_stack()
        mutated = base.replace("merge-reports --reporter=json /tmp/blobs",
                               "merge-reports --reporter=json /tmp/blobs-dl")
        assert mutated != base
        assert any("摊平目录" in p for p in shard_topology_problems(mutated))
        m2 = base.replace('            if ( set -C; cat "$f" > "/tmp/blobs/$(basename "$f")" ) 2>/dev/null; then\n', "")
        assert m2 != base
        assert any("摊平" in p for p in shard_topology_problems(m2))

    def test_merge_command_reporter_or_json_wiring_broken_is_caught(self):
        base = compliant_shard_stack()
        m1 = base.replace("merge-reports --reporter=html,json /tmp/blobs",
                          "merge-reports --reporter=json /tmp/blobs")
        assert m1 != base and any("html,json" in p for p in shard_topology_problems(m1))
        m2 = base.replace(
            f"          PLAYWRIGHT_JSON_OUTPUT_FILE: /tmp/{RAW_JSON_PREFIX}{INPUTS_SIDE}.json\n", ""
        )
        assert m2 != base and shard_topology_problems(m2)
        m3 = base.replace("merge-reports --reporter=json /tmp/blobs",
                          "merge-reports --reporter=json /tmp/blobs || true")
        assert m3 != base and any("吞码" in p for p in shard_topology_problems(m3))

    def test_matrix_not_two_shards_is_caught(self):
        base = compliant_shard_stack()
        for bad in ("        shard: [1]", "        shard: [1, 2, 3]"):
            mutated = base.replace("        shard: [1, 2]", bad)
            assert mutated != base
            assert any("shard" in p for p in shard_topology_problems(mutated))

    def test_shard_run_step_regressions_are_caught(self):
        """运行步丢 --shard / 丢 list,blob / 重新直写 JSON env 都必须被点名。"""
        base = compliant_shard_stack()
        m1 = base.replace(f" {SHARD_ARG}", "")
        assert m1 != base and any(SHARD_ARG in p for p in shard_topology_problems(m1))
        m2 = base.replace(f" {SHARD_REPORTER}", "")
        assert m2 != base and any(SHARD_REPORTER in p for p in shard_topology_problems(m2))
        m3 = base.replace(
            f"          {BLOB_OUTPUT_ENV}: {BLOB_OUTPUT_VALUE}\n",
            f"          {BLOB_OUTPUT_ENV}: {BLOB_OUTPUT_VALUE}\n"
            "          PLAYWRIGHT_JSON_OUTPUT_FILE: /tmp/e2e-flaky.json\n",
            1,
        )
        assert m3 != base and any("PLAYWRIGHT_JSON_OUTPUT_FILE" in p for p in shard_topology_problems(m3))

    def test_diagnostic_upload_given_if_no_files_error_is_caught(self):
        """SPEC §5：分别给两个诊断品步骤加 if-no-files-found: error，都必须判红并点名该步。"""
        base = compliant_shard_stack()
        for step in DIAGNOSTIC_UPLOAD_STEPS:
            anchor = next(
                block for block in base.split("      - name: ")
                if block.startswith(step + "\n")
            )
            target = "      - name: " + anchor
            mutated_block = target.replace("        continue-on-error: true\n",
                                           "        continue-on-error: true\n        if-no-files-found: error\n", 1)
            assert mutated_block != target
            mutated = base.replace(target, mutated_block, 1)
            assert mutated != base
            problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
            assert any(step in p and "if-no-files-found" in p for p in problems), (step, problems)

    def test_diag_artifact_name_shard_suffix_dropped_is_caught(self, stack_text):
        """L2 需修 3：diag 名丢 `-s<i>` 后缀 → 两片同名上传失败被 continue-on-error 静默吞掉，必须判红。"""
        base = compliant_shard_stack()
        mutated = base.replace(f"name: {DIAG_UPLOAD_NAME}", "name: diag-${{ inputs.artifact_prefix }}")
        assert mutated != base
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any(DIAG_UPLOAD_STEP in p and "diag-" in p for p in problems), problems
        # 同时对真身 workflow 注入同源变异，防合成底本与真身漂移。
        real_mutated = stack_text.replace(f"name: {DIAG_UPLOAD_NAME}", "name: diag-${{ inputs.artifact_prefix }}")
        assert real_mutated != stack_text
        assert stack_structure_problems(real_mutated)

    def test_merged_json_upload_wiring_mutations_are_caught(self):
        """L2 Suggestion 采纳后，merged-json 产物名/路径/短保留不得被改坏。"""
        base = compliant_shard_stack()
        for old, new in ((f"name: {MERGED_JSON_UPLOAD_NAME}", "name: ${{ inputs.artifact_prefix }}"),
                         ("path: /tmp/e2e-flaky.json", "path: /tmp/wrong.json"),
                         ("retention-days: 3", "retention-days: 90")):
            # 仅在 Upload merged JSON 步范围内替换，避免误伤同名步骤外的行
            start = base.index(f"      - name: {MERGED_JSON_UPLOAD_STEP}\n")
            end = base.index("      - name:", start + 10)
            segment = base[start:end]
            assert old in segment
            mutated = base[:start] + segment.replace(old, new, 1) + base[end:]
            assert mutated != base
            problems = shard_topology_problems(mutated)
            assert any(MERGED_JSON_UPLOAD_STEP in p for p in problems), (old, problems)

    def test_non_portable_gnu_flags_in_flatten_are_caught(self):
        """L2 新 Nit：摊平步回退到 xargs -r / cp --update=none / -maxdepth 等 GNU 专属写法必须判红。"""
        base = compliant_shard_stack()
        loop_line = (
            '          find /tmp/blobs-dl -type f -name \'*.zip\' -print0 | while IFS= read -r -d \'\' f; do\n'
            '            if ( set -C; cat "$f" > "/tmp/blobs/$(basename "$f")" ) 2>/dev/null; then\n'
            "              :\n            fi\n          done\n"
        )
        assert loop_line in base
        for gnu_repl in (
            "          find /tmp/blobs-dl -type f -name '*.zip' -print0 | xargs -0 -r -I{} cp --update=none {} /tmp/blobs/\n",
            "          find /tmp/blobs-dl -type f -name '*.zip' -print0 | xargs -0 -I{} cp -n {} /tmp/blobs/\n",
        ):
            problems = shard_topology_problems(base.replace(loop_line, gnu_repl))
            assert any("跨平台" in p or "摊平" in p for p in problems), (gnu_repl, problems)
        maxd = base.replace("COUNT=${#ZIPS[@]}", "COUNT=$(find /tmp/blobs -maxdepth 1 -type f -name '*.zip' | wc -l)")
        assert maxd != base
        assert any("-maxdepth" in p or "nullglob" in p for p in shard_topology_problems(maxd))

    def test_required_upload_given_continue_on_error_is_caught(self):
        base = compliant_shard_stack()
        mutated = base.replace(
            "      - name: Upload shard blob\n        if: always()\n",
            "      - name: Upload shard blob\n        if: always()\n        continue-on-error: true\n",
        )
        assert mutated != base
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any(SHARD_UPLOAD_STEP in p and "continue-on-error" in p for p in problems), problems


class TestShardCountRuntime:
    """#1195 SPEC §5/§7 缺片 fail-closed 的本机 bash 实跑：不仅文本结构在，脚本行为也须正确。

    被测脚本只用 bash 3.2 / POSIX 通用 userland（find -print0 / read -d '' / set -C / nullglob），
    Linux（GNU）与 macOS（BSD，/bin/bash 3.2）本地均直接执行，不做平台 skip。
    """

    def script(self, tmp_path, stack_text, mutate=None) -> Path:
        run_block = step_run_block(stack_text, step=COUNT_STEP, source="e2e-stack.yml")
        text = run_block.replace("/tmp/", str(tmp_path) + "/").replace(
            "${{ inputs.artifact_prefix }}", "e2e-raw-baseline"
        )
        if mutate:
            text = mutate(text)
        path = tmp_path / "flatten.sh"
        path.write_text(text, encoding="utf-8")
        return path

    def run_flatten(self, tmp_path, stack_text, shards_present, dl_dir_exists=True, mutate=None):
        dl = tmp_path / "blobs-dl"
        if dl_dir_exists:
            for s in shards_present:
                # 复刻 download-artifact@v8：每个 artifact 落在独立子目录
                sub = dl / f"blob-e2e-raw-baseline-s{s}"
                sub.mkdir(parents=True, exist_ok=True)
                (sub / f"blob-e2e-raw-baseline-s{s}.zip").write_bytes(f"shard-{s}".encode())
        result = subprocess.run(
            ["bash", "--posix", "-e", str(self.script(tmp_path, stack_text, mutate))],
            capture_output=True, text=True,
        )
        flat = tmp_path / "blobs"
        files = sorted(p.name for p in flat.glob("*.zip")) if flat.exists() else []
        return result, files

    def test_two_nested_zips_flatten_and_pass(self, tmp_path, stack_text):
        result, files = self.run_flatten(tmp_path, stack_text, [1, 2])
        assert result.returncode == 0, result.stdout + result.stderr
        assert files == ["blob-e2e-raw-baseline-s1.zip", "blob-e2e-raw-baseline-s2.zip"]

    def test_one_missing_shard_fails_with_error_and_listing(self, tmp_path, stack_text):
        result, _ = self.run_flatten(tmp_path, stack_text, [2])
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert "::error::" in out and "实际 1 个" in out
        assert "blob-e2e-raw-baseline-s2.zip" in out  # find 列出实际文件

    def test_zero_zips_and_missing_dl_dir_fail_with_error(self, tmp_path, stack_text):
        result, _ = self.run_flatten(tmp_path, stack_text, [], dl_dir_exists=False)
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert "::error::" in out and "实际 0 个" in out

    def test_three_zips_fail_closed(self, tmp_path, stack_text):
        result, _ = self.run_flatten(tmp_path, stack_text, [1, 2, 3])
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert "::error::" in out and "实际 3 个" in out

    def test_mutated_count_threshold_would_pass_missing_shard(self, tmp_path, stack_text):
        """反向证明上面缺片反例的判别力：把 -ne 2 放宽成 -ne 1 后，1 片时脚本 rc=0 放行。"""
        result, files = self.run_flatten(
            tmp_path, stack_text, [2],
            mutate=lambda s: s.replace('if [ "$COUNT" -ne 2 ]; then', 'if [ "$COUNT" -ne 1 ]; then'),
        )
        assert result.returncode == 0
        assert len(files) == 1

    def test_same_basename_never_overwritten_and_fails_closed(self, tmp_path, stack_text):
        """两个不同子目录有同名 zip 时不得覆盖合并：摊平后仍只 1 个同名文件、内容完整，COUNT=1 判红。"""
        dl = tmp_path / "blobs-dl"
        for d, content in (("a", b"first-zip"), ("b", b"second-zip")):
            sub = dl / d
            sub.mkdir(parents=True)
            (sub / "same-name.zip").write_bytes(content)
        result = subprocess.run(
            ["bash", "--posix", "-e", str(self.script(tmp_path, stack_text))],
            capture_output=True, text=True,
        )
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert "::error::" in out and "实际 1 个" in out and "same-name.zip" in out
        content = (tmp_path / "blobs" / "same-name.zip").read_bytes()
        assert content in (b"first-zip", b"second-zip")

    def test_script_syntax_valid_in_posix_mode(self, tmp_path, stack_text):
        """bash --posix -n 语法校验通过，确认不依赖 bash 4+ 特性（macOS 自带 /bin/bash 3.2）。"""
        script = self.script(tmp_path, stack_text)
        p = subprocess.run(["bash", "--posix", "-n", str(script)], capture_output=True, text=True)
        assert p.returncode == 0, p.stderr


class TestJudgeBodyRuntime:
    """判定体实跑（#957）：把 ci.yml 的 run 块当脚本执行，钉住 rc 分档与豁免语义。

    文本守门只证明「结构在」，证明不了「rc=2 会不会被标签一并放行」这类语义。
    路径按 tmp_path 替换（`/tmp/` 只是真身的落点，语义与路径无关），仍用 `bash -e`
    复刻 Actions 的默认 shell。
    """

    ROWS = {
        "same": [("demo", "chromium", "用例A", "expected", "passed", "")],
        "result": [("demo", "chromium", "用例A", "unexpected", "failed", "")],
        "shape": [("demo", "chromium", "用例A", "expected", "passed", ""),
                  ("demo", "chromium", "新增用例", "expected", "passed", "")],
    }

    def script(self, tmp_path, judge_body) -> Path:
        text = judge_body.replace("/tmp/", str(tmp_path) + "/")
        path = tmp_path / "judge.sh"
        path.write_text(text, encoding="utf-8")
        return path

    def tsv(self, tmp_path, name, rows) -> None:
        (tmp_path / name).write_text(
            "".join("\t".join(row) + "\n" for row in rows), encoding="utf-8"
        )

    def run_judge(self, tmp_path, judge_body, base="same", cand="same", exempt="false"):
        self.tsv(tmp_path, "base.tsv", self.ROWS[base])
        self.tsv(tmp_path, "cand.tsv", self.ROWS[cand])
        summary = tmp_path / "summary.md"
        result = subprocess.run(
            ["bash", "-e", str(self.script(tmp_path, judge_body))],
            cwd=REPO_ROOT,
            env={**os.environ, "EXEMPT": exempt, "GITHUB_STEP_SUMMARY": str(summary)},
            capture_output=True,
            text=True,
        )
        return result, summary.read_text(encoding="utf-8") if summary.exists() else ""

    def test_green_path_passes(self, judge_body, tmp_path):
        result, summary = self.run_judge(tmp_path, judge_body)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "形态列差异：0 处" in summary

    def test_result_only_fluctuation_passes(self, judge_body, tmp_path):
        result, summary = self.run_judge(tmp_path, judge_body, cand="result")
        assert result.returncode == 0, "结果列差异不得阻断（#957）"
        assert "结果列差异：1 处" in summary

    def test_shape_change_fails(self, judge_body, tmp_path):
        result, _ = self.run_judge(tmp_path, judge_body, cand="shape")
        assert result.returncode == 1
        assert "::error::" in result.stdout + result.stderr

    def test_shape_change_passes_with_label(self, judge_body, tmp_path):
        result, _ = self.run_judge(tmp_path, judge_body, cand="shape", exempt="true")
        assert result.returncode == 0
        assert "::warning::" in result.stdout + result.stderr, "豁免应降级为 warning 而不是静默"

    def test_broken_input_is_not_exemptable(self, judge_body, tmp_path):
        """rc=2 是输入/脚本错误：标签豁免只该放行形态差异，不能连它一起放过。"""
        self.tsv(tmp_path, "base.tsv", self.ROWS["same"])
        (tmp_path / "cand.tsv").write_text("", encoding="utf-8")
        result = subprocess.run(
            ["bash", "-e", str(self.script(tmp_path, judge_body))],
            cwd=REPO_ROOT,
            env={**os.environ, "EXEMPT": "true",
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md")},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "rc=2" in result.stdout + result.stderr

    def test_corrupt_encoding_is_not_exemptable(self, judge_body, tmp_path):
        """坏编码不是形态差异：UnicodeDecodeError 若不归到 rc=2，会被标签当成形态差异放行。"""
        self.tsv(tmp_path, "base.tsv", self.ROWS["same"])
        (tmp_path / "cand.tsv").write_bytes(
            b"demo\tchromium\t\xff\xfe\tunexpected\tfailed\t\n"
        )
        result = subprocess.run(
            ["bash", "-e", str(self.script(tmp_path, judge_body))],
            cwd=REPO_ROOT,
            env={**os.environ, "EXEMPT": "true",
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md")},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "rc=2" in result.stdout + result.stderr


class TestBaselineForkPointReplay:
    """#827：合成 git 回放——落后分支下 baseline 必须取分叉点，而不是 base.sha。"""

    def test_baseline_follows_fork_point_not_base_sha(self, tmp_path):
        repo = tmp_path

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=repo, check=True, capture_output=True, text=True
            ).stdout.strip()

        git("init", "-q", "-b", "main")
        git("config", "user.email", "ci@example.com")
        git("config", "user.name", "ci")
        (repo / "frontend" / "e2e").mkdir(parents=True)
        (repo / "frontend" / "e2e" / "old.spec.ts").write_text("old\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "fork point")
        fork = git("rev-parse", "HEAD")

        # base 在分叉后新增用例（模拟 main 合入 #765 的新 spec 块）
        (repo / "frontend" / "e2e" / "new.spec.ts").write_text("new\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "base adds case")
        base = git("rev-parse", "HEAD")

        # PR 分支自分叉点起，只改 src，不碰 e2e
        git("checkout", "-q", "-b", "pr", fork)
        (repo / "src.txt").write_text("src\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "pr src only")
        head = git("rev-parse", "HEAD")

        def e2e_names(sha: str) -> list[str]:
            git("reset", "-q", "--hard", head)
            shutil.rmtree(repo / "frontend" / "e2e")
            git("checkout", sha, "--", "frontend/e2e")
            return sorted(x.name for x in (repo / "frontend" / "e2e").iterdir())

        assert git("merge-base", base, head) == fork
        assert e2e_names(fork) == e2e_names(head)
        assert e2e_names(base) != e2e_names(head)
