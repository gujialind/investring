---
rule_id: rule-event-dates
authority: docs/reference/business-constraints.md#rule-event-dates
load_when: backend/app/services/share_change_event_service.py, backend/tests/integration/test_share_events_same_day_pending.py, backend/tests/integration/test_share_events_cash_same_day.py, backend/tests/integration/test_share_events_cash_pay_date.py, backend/tests/integration/test_share_events_hk_calendar.py
invariants_test: backend/tests/integration/test_share_events_same_day_pending.py::TestSameDayPendingGate, backend/tests/integration/test_share_events_cash_same_day.py::TestSameDayCashInput, backend/tests/integration/test_share_events_cash_pay_date.py::test_create_date_before_ex_rejected_without_writes, backend/tests/integration/test_share_events_hk_calendar.py::TestHkEventDateValidation
---

# 规则单元：事件日期与同日形态（rule-event-dates）

> 本切片持有 `rule-event-dates` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event-dates)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* 日期约束：默认 `ex_date > entitlement_date` 且均为**产品市场日历**的交易日（HK_MUTUAL→HKEX，其余→SSE，经 `exchange_for_market` 单点映射，#784；半开形态见[交易日规则](rule-trading-day.md#trading-day-dual-calendar)）；再投资设 `share_confirm_date` 或现金分红时放宽为 `>=`；`ex_date` 须晚于最新快照日。平台级未全覆盖该 market 下有持仓平台默认阻断（`PLATFORM_NOT_COVERED`），`force_cover=true` 降为 warning。
* **同日登记/除息**（#743 再投资、#765 现金分红）：场外分红普遍「权益登记日 = 除息日」，两类分红各用**一个严格晚于除息日的适用日期**承载到账，允许 `entitlement_date == ex_date`：
  - **红利再投资**用可空 `share_confirm_date`（份额到账日）：仅 `reinvest_dividend` 可设，他类型非空 `INVALID_PARAM`。确认日必须是产品市场日历交易日（否则 `INVALID_SHARE_CONFIRM_DATE`——它同时是快照份额应用日与 auto_confirm 判键），且 `share_confirm_date > ex_date`（否则 `INVALID_DATE_ORDER`）。份额生效日单点是模型属性 `share_effective_date`（设了确认日取之，其余取 `ex_date`），份额窗口、pending 闸门与自动确认都按它判（见[快照规则](../reference/business-constraints.md#rule-snapshot)）。
  - **现金分红**用 `cash_pay_date`：同日形态必须严格晚于除息日，缺失 `INVALID_PARAM`、等于除息日 `INVALID_DATE_ORDER`；现金按 `cash_effective_date` 生效，除息日到账前放行快照、由[现金账本](../reference/business-constraints.md#rule-cash)派生在途补足市值。非同日现金分红行为与 #765 前逐字一致。
  - 两类同日形态下 `ex_date < entitlement_date` 仍报 `INVALID_DATE_ORDER`，文案按放宽后的 `>=` 要求。**同日 `dividend_pending` 由 #766 支持**：①pending 闸门放行除息日快照、从 D+1 起阻断（留出确认窗口）；②除息日起临时派生现金在途对冲净值缺口，确认切换类型后退出。确认带 selection 时 `allow_snapshot_overlap` 放行「除息日晚于最新快照日」并保留交易日与日期序校验，同时跳过应收快照守卫；**改/取消/删除不豁免**：同日 pending 的派生在途一旦进入快照即冻结，报 `SNAPSHOT_DEPENDENCY`；豁免细则见[错误码总表](../reference/business-constraints.md#错误码总表)该码 ④；确认前（快照未生成）改 `div_cash` 不受影响。更新显式 NULL 清空适用日期后同日形态不再合法，按合并后终值校验；设了适用日期的其他 pending 事件守卫不变。
* **本批明确不含**（#743/#765 follow-up）：检测器自 #771 起跳过 `div_cash` 缺失/非正公告（留痕而非建事件，akshare 缺发放日等由取数层归一走同一留痕口）；#766 起检测器支持同日公告建 `dividend_pending`，非同日行为不变；同日人工录入口径见「同日登记/除息」条。
* **现金分红到账日**（#522，#765 同日强制）：`cash_pay_date` 只允许 `cash_dividend` 设置非空，他类型非空 `INVALID_PARAM`；须 `cash_pay_date >= ex_date`（早于报 `INVALID_DATE_ORDER`），**允许非交易日**、不滚动或改写用户录入日。**同日形态必填且严格晚于除息日**（缺失 `INVALID_PARAM`、等于 `INVALID_DATE_ORDER`），否则确认与快照生成互相等待。非同日省略/NULL 保持旧行为（按除息日到账）；更新省略不改、显式 NULL 清空（同日形态清空会被合并后终值校验拒绝），按合并后终值校验（仅改除息日也须检查保留的到账日）。`confirmed` 事件仍禁止修改，回退仍保护 `ex_date` 及之后快照、不因尚未到账放宽；份额变化仍按 `ex_date`，现金与在途消费见[现金账本](../reference/business-constraints.md#rule-cash)。
* **历史兼容与降级边界**（#522）：存量 `cash_pay_date` 保持 NULL，不自动修复历史快照。降级前只要存在任一非 NULL `cash_pay_date`（含同日到账、任何状态）或任一指向分红在途产品的外键引用即必须拒绝；不得为删种子删除、清零或改写账本行（金额为 0 也不能删除）。仅在新字段与产品均未使用时删除分红在途种子与日期列。
