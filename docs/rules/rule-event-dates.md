---
rule_id: rule-event-dates
authority: docs/reference/business-constraints.md#rule-event-dates
load_when: backend/app/services/share_change_event_service.py, backend/tests/integration/test_share_events_same_day_pending.py, backend/tests/integration/test_share_events_cash_same_day.py, backend/tests/integration/test_share_events_cash_pay_date.py, backend/tests/integration/test_share_events_hk_calendar.py
invariants_test: backend/tests/integration/test_share_events_same_day_pending.py::TestSameDayPendingGate, backend/tests/integration/test_share_events_cash_same_day.py::TestSameDayCashInput, backend/tests/integration/test_share_events_cash_pay_date.py::test_create_date_before_ex_rejected_without_writes, backend/tests/integration/test_share_events_hk_calendar.py::TestHkEventDateValidation
---

# 规则单元：事件日期与同日形态（rule-event-dates）

> 本切片持有 `rule-event-dates` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event-dates)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* 日期约束：默认 `ex_date > entitlement_date` 且均为**产品市场日历**的交易日（HK_MUTUAL→HKEX，其余→SSE，经 `exchange_for_market` 单点映射，#784；半开形态口径见[交易日规则](rule-trading-day.md#trading-day-dual-calendar)）（`reinvest_dividend` 设了 `share_confirm_date`、或 `cash_dividend` 时放宽为 `>=`，见下条）；`ex_date` 须晚于最新快照日。平台级未全覆盖该 market 下有持仓平台默认阻断（`PLATFORM_NOT_COVERED`），`force_cover=true` 降为 warning。

* **同日登记/除息**（#743 再投资，#765 现金分红）：场外分红普遍「权益登记日 = 除息日」，两类分红事件各自用**一个严格晚于除息日的适用日期**承载到账，从而允许 `entitlement_date == ex_date`：
  - **红利再投资**（#743）用可空 `share_confirm_date`（份额到账日）：只允许 `event_type="reinvest_dividend"` 设非空值，其他类型（含现金分红、强制调整）非空报 `INVALID_PARAM`。确认日**必须是产品市场日历的交易日**（HK_MUTUAL→HKEX，其余→SSE，#784；否则 `INVALID_SHARE_CONFIRM_DATE`——它同时是快照的份额应用日与 auto_confirm 判键，落在非交易日会让份额永远等不到那张快照；区别于允许非交易日的 `cash_pay_date`；落 SSE 休市/HKEX 开市日时 auto_confirm 不命中、由 pending 闸门经人工确认消化，见[交易日规则](rule-trading-day.md#trading-day-dual-calendar)半开形态口径），且须满足 `share_confirm_date > ex_date`（否则 `INVALID_DATE_ORDER`）。份额生效日的**单点**是模型属性 `share_effective_date`（reinvest 且设了确认日取 `share_confirm_date`，其余一律 `ex_date`），份额窗口、pending 闸门与自动确认都按它判（见[快照规则](../reference/business-constraints.md#rule-snapshot)）。
  - **现金分红**（#765）用 `cash_pay_date`（现金到账日，见下条）：同日形态**必须携带严格晚于除息日的到账日**，缺失报 `INVALID_PARAM`、等于除息日报 `INVALID_DATE_ORDER`——现金分红不动份额，现金按 `cash_effective_date`（= `cash_pay_date`）生效，pending 闸门与自动确认对它改按 `cash_effective_date` 判（见[快照规则](../reference/business-constraints.md#rule-snapshot)），除息日到账前放行快照、由[现金账本](../reference/business-constraints.md#rule-cash)的派生在途补足市值。非同日现金分红行为与 #765 前逐字一致（不带到账日仍按除息日到账、无在途区间、闸门自除息日阻断）。
  - 两类同日形态下 `ex_date < entitlement_date` 仍报 `INVALID_DATE_ORDER`，文案按放宽后的要求（`ex_date >= entitlement_date`）区别于未设适用日期时的严格 `>` 文案。**`dividend_pending` 同日由 #766 支持**：方式未定本无适用日期可作闸门/派生键，#765 收窄时判定「闸门阻断 D 日快照 ↔ 确认需 D 日基数快照」结构性死锁；#766 通过两点破解——①pending 闸门对同日 `dividend_pending` 放行除息日快照、从 D+1 起阻断（留出一个确认窗口）；②除息日起临时派生现金在途对冲净值缺口（金额与现金/再投同源，确认切换类型后退出）。确认路径：同日 `dividend_pending` 带 selection 确认时，`_validate_event_dates` 对「除息日须晚于最新快照日」放行（`allow_snapshot_overlap`，确认基数快照正是闸门放行的那张；交易日与日期序校验保留），并跳过 `_require_receivable_not_snapshotted`——确认即消化派生在途，写库金额与派生同源、不改变已生成快照；选现金须携带严格晚于除息日的 `cash_pay_date`，选再投须携带严格晚于除息日的 `share_confirm_date`（交易日）。**改/取消/删除不豁免**：同日 pending 的派生在途一旦进入快照（`ex_date <=` 最新快照日）即冻结，报 `SNAPSHOT_DEPENDENCY`（守卫覆盖范围与豁免细则见[错误码总表](../reference/business-constraints.md#错误码总表)该码第 ④ 项）；确认前（快照未生成）改 `div_cash` 不受影响。设了适用日期的其他 pending 事件守卫口径不变。更新显式 NULL 清空对应适用日期（清除型字段），清空后同日形态不再合法，创建与更新按合并后终值同口径校验。

* **本批明确不含**（#743/#765 follow-up，保持现状）：分红检测器（tushare/akshare，#881）自 #771 起跳过 `div_cash` 缺失/非正的公告（留痕而非建事件；akshare 缺发放日/金额解析失败/非现金形态的行由取数层归一 `div_cash=None` 走同一留痕口，缺权益登记日的行由日期门静默跳过、无留痕）；#766 起检测器支持同日公告（`ex_date == record_date`）建 `dividend_pending`，非同日行为不变。同日登记/除息的场外分红人工录入口径：现金分红同日见上条，再投资同日见 #743。

* **现金分红到账日**（#522，#765 同日强制）：可空 `cash_pay_date` 只允许 `event_type="cash_dividend"` 设非空值，其他类型（含再投资、强制调整）非空报 `INVALID_PARAM`。到账日须满足 `cash_pay_date >= ex_date`，早于除息日报 `INVALID_DATE_ORDER`；**允许非交易日**，不滚动或改写用户录入日。**同日登记/除息（`entitlement_date == ex_date`）时到账日必填且须严格晚于除息日**（#765）：缺失报 `INVALID_PARAM`（`details.field="cash_pay_date"`）、等于除息日报 `INVALID_DATE_ORDER`——否则确认（需除息日快照做基数）与快照生成（pending 闸门按 `cash_effective_date` 放行）互相等待。非同日创建省略/NULL 保持旧行为，即按除息日到账；更新省略不改、显式 NULL 清空（同日形态清空到账日会被合并后终值校验拒绝），按合并后终值校验（仅改除息日也须检查保留的到账日）。`confirmed` 事件仍禁止修改，回退仍保护 `ex_date` 及之后快照，不因尚未到账放宽。份额变化仍按 `ex_date` 应用，现金与在途消费见[现金账本](../reference/business-constraints.md#rule-cash)。

* **历史兼容与降级边界**（#522）：存量 `cash_pay_date` 保持 NULL，不自动修复历史快照。降级前只要存在任一非 NULL `cash_pay_date`（含同日到账、任何状态），或任一指向分红在途产品的外键引用，即必须拒绝；不得为删种子删除、清零或改写账本行（即使金额为 0 也不能删除）。仅在新字段与产品均未使用时删除分红在途种子与日期列。
