---
rule_id: rule-cash-transit
authority: docs/reference/business-constraints.md#rule-cash-transit
load_when: backend/app/services/snapshot_service.py, backend/app/services/reinvest_receivable.py, backend/app/services/share_change_event_service.py, backend/tests/integration/test_share_events_reinvest_receivable.py, backend/tests/integration/test_cash_flows_balance.py
invariants_test: backend/tests/integration/test_share_events_reinvest_receivable.py::TestReceivableDerivation, backend/tests/integration/test_share_events_reinvest_receivable.py::TestSnapshotFlow, backend/tests/integration/test_share_events_reinvest_receivable.py::TestNonPositiveDivCashOnReadSide, backend/tests/integration/test_cash_flows_balance.py::TestInTransitAndOverride
---

# 规则单元：事件现金与在途（rule-cash-transit）

> 本切片持有 `rule-cash-transit` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-cash-transit)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

- **事件现金生效**（#522）：只计 confirmed 平台级事件的 `cash_change`（不重复计基金级父记录），按有效现金日入 CASH。快照独立消费 `(前快照日, D]` 内的事件现金，不得复用按 `ex_date` 选出的份额事件窗口；可用现金增量的上下界及全量现金审计同取有效现金日。`as_of_date=None` 仍不设上限，无快照基线仍为 0，各笔流水只计一次。
- **买卖在途资金**（#93，#493 单腿确认口径）：买入在途为 CASH sell 已 confirmed 且现金日 ≤ D、基金买入腿尚未在 D 生效（pending 或确认日 C > D）；卖出在途为基金 sell 已 confirmed 且 C ≤ D、CASH buy 尚未生效（pending 或到账日 A > D）。两腿均 confirmed 的跨期窗口与跨天现金转移规则保留；配对方向显式限定、cancelled 腿一律排除，金额按现金腿平台归属。两类在途每日独立计算、不继承前日，cash_amount 恒正，计入市值但不计入可用现金。
- **分红在途与再投资应收**（#522/#743/#765）：平台级现金分红在 `ex_date <= D < cash_pay_date` 时归入 `IN_TRANSIT_DIVIDEND`；与买卖在途同口径每日绝对计算、不继承前日。计入市值与在途合计，不入 CASH、不计可用现金；到账日退出，窗口只消费一次。NULL 到账日（回退 `ex_date`）无在途区间、由 pending 闸门自除息日阻断（见[份额变动事件](../reference/business-constraints.md#rule-event)）；**例外**：#766 同日 `dividend_pending`（`ex_date == entitlement_date`、无 `cash_pay_date`）自除息日起按 `ex_date <= D` 无上界窗口派生，除息日快照由闸门特判放行，确认后退出。计算不依赖 D 日仍持有基金，除息后清仓不丢待到账分红。**pending 与 confirmed 都计**：confirmed 用落库 `cash_change`，pending 按「权益登记日基数 × `div_cash`」现算；两者同源，确认时点不改变已生成快照数值，重建与级联回退幂等。pending 现金分红影响已生成快照，改/取消/删除守卫见[份额变动事件](../reference/business-constraints.md#rule-event)；闸门判键按 `cash_effective_date`，除息日到账前放行快照、由本条派生在途补足市值。该方向自 #743 起同时承载「现金分红在途 + 再投资应收」，同一 `(平台, dividend)` 累加、**不新增虚拟产品**：设 `share_confirm_date` 的 `reinvest_dividend` 在 `ex_date <= D < share_confirm_date` 时把应收金额（与确认折算份额同一口径）并入。应收为**派生值、不落库**，每日现算；计市值/在途、不进 CASH、不计可用现金；份额确认日起窗口关闭、不产生现金到账。份额 <= 0 计 0、金额 **<= 0** 跳过（#771；0 与负值同判据；负值只可能来自存量脏行——派生应收与读侧收益加回两端必须同判据，只少一端会在窗口内凭空造收益，且读侧不得因脏行抛错阻断快照）。
- **收益日期与现金日期分开**（#522）：基金分红收益仍按 `ex_date` 加回，现金日收益/累计收益的现金流基数按有效现金日纳入；到账只是在途转 CASH，不再确认分红收益，基金与现金不得双计。周末/节假日到账由下一交易日快照的 `(前快照日, D]` 窗口消费，现金收益基数同窗口，不能只取 D 当日。**pending 窗口读侧加回**（#837）：confirmed 现金腿确认后接管；pending 期（含同日 `dividend_pending` 与带 `cash_pay_date` 的 pending `cash_dividend`）按同一金额成对加回产品维度日/持有/累计收益——`+R@ex_date` 恒产出，带 `cash_pay_date` 再产出 `−R@到账日`（同日 pending 只 `+R`）；只取 pending，确认后由 confirmed 现金腿/再投资应收同额接管，确认前后同一快照日读数不跳变；只进产品维度、不进现金腿。金额 <= 0 跳过（与在途侧两端同消失）。
