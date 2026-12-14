---
rule_id: rule-event-dividend
authority: docs/reference/business-constraints.md#rule-event-dividend
load_when: backend/app/services/share_change_event_service.py, backend/app/services/snapshot_service.py, backend/app/constants/share_change_events.py, backend/tests/integration/test_share_events_reinvest_nav.py, backend/tests/integration/test_share_events_div_cash.py, backend/tests/integration/test_share_events_cost_price.py
invariants_test: backend/tests/integration/test_share_events_div_cash.py::TestComputeEventFieldsRejectsNonPositiveDivCash, backend/tests/integration/test_share_events_reinvest_nav.py::TestReinvestNavResolution, backend/tests/integration/test_share_events_cost_price.py::test_reinvest_dividend_dilutes_cost_price_preserving_basis, backend/tests/integration/test_share_events_cost_price.py::test_capital_free_shares_after_same_window_full_sell_get_zero_basis
---

# 规则单元：分红计算与免成本份额（rule-event-dividend）

> 本切片持有 `rule-event-dividend` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event-dividend)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* **分红再投资**是唯一「金额 → 份额」的事件（#425）：先 `quantize_amount(基数份额 × div_cash)` 到分，再除以再投资净值、份额量化到 2 位；先折份额后量化金额可能跨舍入边界差 0.01 份。#425 的实测例：`5377.61 × 0.0119 / 1.0899` 先量化金额得 **58.71**（与基金公司台账一致），跳过该步直接折份额得 **58.72**；金额量化损失 `< 0.005` 元可在跨四舍五入边界时放大为份额差。现金分红同样先做金额量化；拆分/合并/送股仅「份额 × 比例」，不涉及金额→份额。
* **再投资净值解析**（#744）：再投资只发生在场外登记份额（CN_OTC / HK_MUTUAL），场内录入 `reinvest_dividend` 报 `INVALID_PARAM`。`reinvest_nav` 可留空（显式 0/负数拒绝）；预览与确认恒取**除息日**当日净值，不取登记日、不向前回退、不得回退 1.0；缺失报 `MISSING_NAV`，手填值只做一致性校验（`quantize_nav` 归一后不等报 `PRICE_NAV_MISMATCH`），不覆盖数据源值。确认把解析净值回写并记审计，回退不清空；确认可显式 `sync_nav` 回填重试一次，自动确认不同步、缺净值保持 pending。
* **每份分红金额必须为正**（#764）：`div_cash` 是两类分红的唯一金额输入，非正值会折出负向份额/现金、反转成本摊薄与收益方向。`cash_dividend` 与 `reinvest_dividend` 同口径拒绝 `div_cash <= 0`（`INVALID_PARAM`，`details.field = "div_cash"`；非有限值一并判非法且自身不抛异常），创建/更新/确认/预览与计算单点 `compute_event_fields` 同码同消息，拒绝即零写入。**省略（NULL）刻意放行**：允许「先建事件、金额待补」；NULL 折出「0 现金 / 0 份额」空事件且确认能成功，本条挡的是字面非正值、不是空事件后果——不得据此加结果侧门禁。非分红类型不校验（前端对所有类型提交 0，拒绝会误伤拆合/送股/强制调整）。
* **无本金额事件必须摊薄产品持仓成本价**（#673）：再投资/拆分/合并/送股没有外部资金进出，`portfolio_position.cost_price` 按成本基数守恒摊薄或浓缩：`新成本价 = 旧份额 × 旧成本价 / 新份额`（4 位），使「份额 × 成本价」只反映外部投入本金；否则 `holding_profit` 系统性低估。现金分红加回与本摊薄是同一复权口径的两种形态，不得互相串味或重复计入。适用类型以 `CAPITAL_FREE_SHARE_EVENT_TYPES` 为准，刻意不与 `STRUCTURAL_SHARE_TYPES` 合并（后者是现金型产品拒份额变动的判据）；`forced_adjustment` 无单一本金口径、现金分红份额不变，均排除。买入加权平均与摊薄在未舍入代数上等价、固定按「先买入、后事件」执行；两段各自 4 位收口后换序不逐位复现，逐位对账比成本基数而非成本价。残差按列标度固有量化误差判定，不按固定分值；存量快照不回算，修正走 `recalculate_snapshots` 逐日重建、无迁移。**基数为 0 合法、不得折成 NULL**：0 折 NULL 会让该行退出持有收益聚合；写库与读回按 `is not None` 判定。
