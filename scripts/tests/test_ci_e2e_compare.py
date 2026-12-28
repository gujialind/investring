# ============================================================================
# E2E 形态对比链路守门：判定体、豁免来源、needs、artifact 命名耦合（issue #490）
# 与 flaky 汇总的 outcome 接线（issue #570）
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
#: flaky 汇总的接线（#570）：主运行步的 step id 是 `--require-input` 两档口径的唯一来源。
MAIN_RUN_STEP = "Run Playwright tests (main)"
FLAKY_STEP = "Summarize flaky tests"
E2E_OUTCOME_ENV = "E2E_OUTCOME"
#: trace 取值的单点（#1190 Phase 0）：capture 步必须引用 `inputs.trace`，而默认值必须
#: 保持 #958 的取证口径——config 缺省 `on-first-retry` 在 `--retries=0` 下永不产 trace。
#: 取值写死在步骤里、或默认值被改成别的档，都不会让任何用例变红，只会静默丢失败证据。
TRACE_INPUT = "trace"
TRACE_EXPR = "${{ inputs.trace }}"
TRACE_DEFAULT = "retain-on-failure"
#: 诊断品上传步：缺文件**不该**染红 job（#414），故它们带 continue-on-error 且不带
#: `if-no-files-found: error`。登记在案，新增诊断品步骤时加一行。
DIAGNOSTIC_UPLOAD_STEPS = ("Upload Playwright report", "Upload failure evidence")

#: 前缀字面量在 workflow 里的登记清单（**含该前缀的行数**，不是行号也不是出现次数：
#: 行号会随无关改动漂移，而一行可能提到两次，如 `--input .../e2e-raw-x/e2e-raw-x.json`）。
#: 数字对不上即红：要么是新加的引用点没登记，要么是有人改名没同步本守门。
#: e2e-stack.yml 的第 3 处是 input 的 description 文本——它算引用点，因为那是使用者
#: 在 `uses:` 界面里看到的前缀契约，说错就是文档在骗人。
PREFIX_LITERAL_SITES = {
    ".github/workflows/ci.yml": 4,
    ".github/workflows/e2e-stack.yml": 3,
}


def _lines_with(text_lines: list[str], directive: str) -> bool:
    """某条 YAML 键是否存在（忽略行尾注释：code_lines 不剥行内注释，理由见其文档）。"""
    return any(line.startswith(directive) for line in text_lines)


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
    """capture 分支与 baseline 换目录步里「改了就静默失真」的结构约束。

    `--trace` 取值（#958/#1190）与 `--workers=2` 同属采集口径：trace 的取值必须由
    `inputs.trace` 单点提供、默认值保持 `retain-on-failure`——配置缺省 `on-first-retry`
    在 `--retries=0` 下永不产出 trace，删掉显式开关或写死取值都不会让任何用例变红，
    只会让下一次 mobile 抖动红退回到「没有 trace 可查」（#958 立项时的证据缺口）。
    """
    problems = []
    run_text = step_run_block(stack_text, step=CAPTURE_RUN_STEP, source=source)
    joined = " ".join(code_lines(run_text))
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
    swap = code_lines(step_run_block(stack_text, step=SWAP_STEP, source=source))
    if f"if: inputs.mode == 'capture' && inputs.side == '{SIDES[0]}'" not in code_lines(
        step_body(stack_text, step=SWAP_STEP, source=source)
    ):
        problems.append(
            f"`{SWAP_STEP}` 的条件不再同时看 mode 与 side——baseline 会被换到不该换的侧"
        )
    if "rm -rf frontend/e2e" not in swap:
        problems.append("swap 步丢了 `rm -rf frontend/e2e`——head 独有 spec 残留成并集")
    body = code_lines(step_body(stack_text, step=SWAP_STEP, source=source))
    if not _lines_with(body, f"PR_BASE_SHA: {BASE_SHA}"):
        problems.append("swap 步丢了 `PR_BASE_SHA` env——分叉点必须由 base.sha 参与计算（#827）")
    if not _lines_with(body, f"PR_HEAD_SHA: {HEAD_SHA}"):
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
    raw = code_lines(step_body(stack_text, step=RAW_UPLOAD_STEP, source=source))
    if not _lines_with(raw, "if-no-files-found: error"):
        problems.append(
            f"`{RAW_UPLOAD_STEP}` 丢了 `if-no-files-found: error`——"
            "raw JSON 是 normalizer 的必需输入，缺失必须响亮失败"
        )
    moved = sum(1 for line in stack_lines if line.startswith("if-no-files-found: error"))
    if moved != 1:
        problems.append(
            f"`if-no-files-found: error` 全 job 有 {moved} 行（期望只在 {RAW_UPLOAD_STEP}）"
            "——诊断品缺文件不该染红 job（#414）"
        )
    for step in DIAGNOSTIC_UPLOAD_STEPS:
        body = code_lines(step_body(stack_text, step=step, source=source))
        if not _lines_with(body, "continue-on-error: true"):
            problems.append(f"诊断品步骤 `{step}` 丢了 continue-on-error: true（#414）")
    return problems


def flaky_wiring_problems(stack_text: str, *, source: str) -> list[str]:
    """flaky 汇总 `--require-input` 的接线（#570）→ 问题清单（空 = 合规）。

    PR #568 引入的两档口径（E2E 成功 ⇒ 缺 JSON 判红，否则只发 warning）以
    `steps.<主运行步 id>.outcome` 为唯一判据；而**这条接线自己过去零守门**：把主运行步的
    `id: e2e_main` 改名，GitHub 把 `steps.e2e_main.outcome` 解析成空串 ⇒ 条件恒假 ⇒
    `--require-input` 静默失效，flaky 可见性退回 #491 修复前，且不会有任何一步变红。

    与 `exempt_problems` 同款立场：**钉来源，不钉结果**——断言 outcome 取自**主运行步当前
    的 step id**，一致改名（id 与引用同步）判绿，只改一处判红。
    """
    main_step = code_lines(step_body(stack_text, step=MAIN_RUN_STEP, source=source))
    step_id = next((line.split(":", 1)[1].strip() for line in main_step if line.startswith("id:")), None)
    if not step_id:
        return [
            f"`{MAIN_RUN_STEP}` 没有 `id:`——`{FLAKY_STEP}` 的 outcome 没有来源，"
            "`--require-input` 的两档口径无从接线（#570）"
        ]
    problems: list[str] = []
    flaky_step = code_lines(step_body(stack_text, step=FLAKY_STEP, source=source))
    expected_env = f"{E2E_OUTCOME_ENV}: ${{{{ steps.{step_id}.outcome }}}}"
    if expected_env not in flaky_step:
        problems.append(
            f"`{FLAKY_STEP}` 的 {E2E_OUTCOME_ENV} 不再是 `{expected_env}`——"
            "主运行步 id 改名没同步时 GitHub 会把表达式解析成空串：条件恒假，"
            "`--require-input` 静默失效，该红的时候只发 warning（#570）"
        )
    run = code_lines(step_run_block(stack_text, step=FLAKY_STEP, source=source))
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


def compliant_capture_stack() -> str:
    """capture 分支的合规骨架（step 头缩进与真身一致：6 空格）。

    带上 `workflow_call.inputs.trace` 的前导，因为 `capture_problems` 同时判「步骤引用
    inputs.trace」与「默认值保持 retain-on-failure」两件事（#1190）。
    """
    return "\n".join(
        [
            "  workflow_call:",
            "    inputs:",
            f"      {TRACE_INPUT}:",
            "        required: false",
            "        type: string",
            f"        default: {TRACE_DEFAULT}",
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
            f"      - name: {CAPTURE_RUN_STEP}",
            "        run: |",
            "          rc=0",
            "          npx playwright test --retries=${{ inputs.retries }} --workers=2"
            f" --trace {TRACE_EXPR} --reporter=list,json || rc=$?",
            f"      - name: {RAW_UPLOAD_STEP}",
            "        uses: actions/upload-artifact@v7",
            "        with:",
            "          name: ${{ inputs.artifact_prefix }}",
            f"          path: /tmp/e2e-placeholder{INPUTS_SIDE}.json",
            "          if-no-files-found: error",
            "      - name: Upload failure evidence",
            "        continue-on-error: true",
            "        uses: actions/upload-artifact@v7",
            "      - name: Upload Playwright report",
            "        continue-on-error: true",
            "        uses: actions/upload-artifact@v7",
        ]
    )


def compliant_flaky_stack(step_id: str = "e2e_main") -> str:
    """flaky 汇总接线的合规骨架（step 头缩进与真身一致：6 空格）。

    `step_id` 可参数化是为了让「一致改名判绿 / 只改一处判红」这对反例跑在同一份底本上：
    判据钉的是**来源**（outcome 取自主运行步当前的 id），不是某个具体名字。
    """
    return "\n".join(
        [
            f"      - name: {MAIN_RUN_STEP}",
            f"        id: {step_id}",
            "        if: inputs.mode == 'main'",
            "        run: npx playwright test --retries=${{ inputs.retries }}",
            f"      - name: {FLAKY_STEP}",
            "        if: always() && inputs.mode == 'main'",
            "        env:",
            f"          {E2E_OUTCOME_ENV}: ${{{{ steps.{step_id}.outcome }}}}",
            "        run: |",
            '          ARGS=""',
            f'          if [ "${E2E_OUTCOME_ENV}" = "success" ]; then',
            '            ARGS="--require-input"',
            "          fi",
            '          python3 scripts/e2e_flaky_summary.py --input /tmp/e2e-flaky.json $ARGS'
            ' >> "$GITHUB_STEP_SUMMARY"',
        ]
    )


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
        problems = naming_problems(
            prefix, code_lines(compare_block), code_lines(job_block(
                stack_text, job="e2e", source="e2e-stack.yml:e2e"
            ))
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
            code_lines(job_block(stack_text, job="e2e", source="e2e-stack.yml:e2e")),
            "e2e-stack.yml:e2e",
        )
        assert not problems, "e2e-stack.yml 的 capture 分支不再满足：" + "；".join(problems)


class TestFlakyWiring:
    """#570：flaky 汇总的 outcome 接线。

    判据函数先于用例存在过一版（PR #615 审查 Blocker 1）：`flaky_wiring_problems` 全仓
    零调用方，真身绿例与合成反例都没有——把 `id: e2e_main` 改名而不同步引用，全套测试
    照绿、`--require-input` 两档口径静默失效，正是 #570 立项要防的形态。守门没被调用
    就等于不存在，还会在台账上留下「已守住」的虚假信心。
    """

    def test_real_flaky_wiring_is_pinned(self, stack_text):
        problems = flaky_wiring_problems(stack_text, source="e2e-stack.yml:e2e")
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
        mutated = compliant_capture_stack().replace(
            "          path: /tmp/e2e-placeholder" + INPUTS_SIDE + ".json\n"
            "          if-no-files-found: error\n",
            "          path: /tmp/e2e-placeholder" + INPUTS_SIDE + ".json\n",
        ).replace(
            "      - name: Upload failure evidence\n        continue-on-error: true\n",
            "      - name: Upload failure evidence\n        continue-on-error: true\n"
            "        if-no-files-found: error\n",
        )
        assert mutated != compliant_capture_stack()
        problems = capture_problems(mutated, code_lines(mutated), "合成 capture")
        assert any(RAW_UPLOAD_STEP in p for p in problems), problems

    def test_compliant_capture_template_is_compliant(self):
        text = compliant_capture_stack()
        assert capture_problems(text, code_lines(text), "合成 capture") == []

    # ---- flaky 汇总的 outcome 接线（#570）----

    def test_compliant_flaky_template_is_compliant(self):
        text = compliant_flaky_stack()
        assert flaky_wiring_problems(text, source="合成 flaky") == []

    def test_single_sited_step_id_rename_is_caught(self):
        """只改主运行步 id、不同步 outcome 引用 → 必须点名（#570 的失效形态本体）"""
        text = compliant_flaky_stack()
        mutated = text.replace("        id: e2e_main\n", "        id: e2e_run_renamed\n")
        assert mutated != text
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert len(problems) == 1, problems
        assert E2E_OUTCOME_ENV in problems[0], problems

    def test_consistent_step_id_rename_is_green(self):
        """id 与引用一起改名判绿：钉来源不钉名字，否则守门会逼人保留旧 id"""
        assert flaky_wiring_problems(compliant_flaky_stack("e2e_run"), source="合成 flaky") == []

    def test_missing_step_id_is_caught(self):
        mutated = compliant_flaky_stack().replace("        id: e2e_main\n", "")
        problems = flaky_wiring_problems(mutated, source="合成 flaky")
        assert problems and "id:" in problems[0], problems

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
