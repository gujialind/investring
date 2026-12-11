---
rule_id: rule-event-detect
authority: docs/reference/business-constraints.md#rule-event-detect
load_when: backend/app/services/tushare_client.py, backend/app/services/akshare_client.py, backend/app/services/task_runner.py, backend/tests/unit/test_detect_dividends.py
invariants_test: backend/tests/unit/test_detect_dividends.py::TestDetectorDivCashStates, backend/tests/unit/test_detect_dividends.py::TestAkshareSource, backend/tests/unit/test_detect_dividends.py::TestConfigDrivenDetection, backend/tests/integration/test_share_events_div_cash.py::TestAutoConfirmSkipsBackfillNeededEvents, backend/tests/integration/test_share_events_div_cash.py::TestSchedulingPathSurfacesSkipInTaskWarnings
---

# 规则单元：场外分红检测（rule-event-detect）

> 本切片持有 `rule-event-detect` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event-detect)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* **分红检测的口径边界**（#771；#881 tushare/akshare 双源，仅 CN_OTC）：检测器直造 ORM、不经服务层，须**在检测口自守**——`div_cash` 缺失或 `<= 0` 的公告**不建事件**，按「产品 + 除息日」去重记跳过项并写入任务执行记录（不改 status/计数，公告有效但金额不可用不是同步失败）。金额不可用时建待补录 pending 被否决：pending 正是病灶本身（闸门放行、auto_confirm 反复重试），事后补录又受 `SNAPSHOT_DEPENDENCY` 冻结；代价是这类公告只能靠任务日志留痕与按公告手工录入。幂等：金额修复后重跑可补建。**存量脏行**在 auto_confirm 跳过（`auto_confirm_skipped`、`INVALID_PARAM`、补录指引），事件保持 pending、零写入，并经任务 warnings 通道落终态（能定位组合与事件）；跳过条件严格等于 #764 拒绝条件（不含 NULL），且不复用 `auto_confirm_failed`——「等人工补录」不是失败。**非有限值（NaN/Inf）按缺失处理**：pandas 缺失值是 `float('nan')`，会让 `Decimal` 比较抛异常并触发 rollback、连带撤销该产品本轮已建事件，故取数层把非有限 `div_cash` 归一为 None；`dividend_div_cash_invalid` 另以 `is_finite` 判非法且自身不抛异常。0/负值**不归一**（上游坏值），仍分别由检测口留痕、服务层拒绝；非正金额在读侧两端缺席（见[现金账本](../reference/business-constraints.md#rule-cash)）；净值列刻意不归一（写侧已有 isfinite 判据并能点名坏值）。
* **自动分红逐笔选择方式**（#775）：无 explicit 方式配置（含仅 default）时检测器只建 `dividend_pending`/pending，不猜现金或再投；有 explicit 配置时按配置建带类型事件（#887）。非同日 pending 无份额/现金/应收贡献、从除息日起阻断快照；同日 pending 由 #766 支持。自动确认对待定只记 `auto_confirm_skipped` 与选择指引、不计失败；目标日快照因此无法生成时仍如实失败，不把暂停说成成功。金额缺失/非正继续不建事件。待定可经 API 人工登记（不另造拒绝，沿用全局创建契约）；前端表单与 CLI 不提供待定入口，其「人工新建仍只有原六种」指各自入口而非 API 能力。
