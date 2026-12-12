---
rule_id: rule-trade-leg
authority: docs/reference/business-constraints.md#rule-trade-leg
load_when: backend/app/services/trade_service.py, backend/app/services/cash_transfer_service.py, backend/app/services/position_service.py, backend/tests/integration/test_trades_in_transit_lifecycle.py, backend/tests/integration/test_cash_transfers_cancel.py, backend/tests/integration/test_trades_hk_calendar.py, backend/tests/integration/test_trade_cash_check.py
invariants_test: backend/tests/integration/test_trades_in_transit_lifecycle.py::TestBuyCreateDeductsImmediately, backend/tests/integration/test_trades_in_transit_lifecycle.py::TestSellConfirmCreatesArrivalLeg, backend/tests/integration/test_trades_in_transit_lifecycle.py::TestGroupLifecycle, backend/tests/integration/test_cash_transfers_cancel.py::TestCancelSameDayTransfer
---

# 规则单元：调仓配对现金腿与生命周期（rule-trade-leg）

> 本切片持有 `rule-trade-leg` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-trade-leg)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* **跨平台现金转移**复用 trade 表：当天完成时 sell/buy 两腿直接 confirmed、confirm_date=transfer_date；跨天时转出腿当日 confirmed，转入腿 pending 且 confirm_date=下一交易日。非对称状态保证转出当日净值不因在途虚跌；在途不计入目标平台可用现金。读侧 `cross_day` 派生（#787）按「buy 腿确认日 > 转移日」判定，与腿状态解耦——已取消的当天转移两腿 confirm_date=transfer_date，不再被误标「跨天到账」。**撤销**（#788）：走专用 `POST /{portfolio_code}/cash-transfer/{transfer_group}/cancel`（admin），两腿逻辑置 cancelled 保留行 + 审计；已取消组幂等拒绝（`TRANSFER_ALREADY_CANCELLED`），两腿状态混合保守拒绝（`INVALID_STATUS`），组级快照保护（`SNAPSHOT_DEPENDENCY`）与「买入腿 confirmed 时转入平台可用现金不足则 `INSUFFICIENT_CASH` 阻断」照旧生效。

* **调仓不参与 auto_confirm**（#493 决策 6 / #471）：自动任务、追平和重算均不确认调仓基金腿，跨天转移自动确认排除 rebal_ 组；到期 pending 调仓阻断快照，须人工确认。申赎、事件和跨天现金转移的自动确认不变。

* **跨平台现金腿**（#91，#493 起按方向分时机）：基金买可传 `cash_platform_code`（= 扣款平台，缺省同基金腿），免去前置平台间转移；基金卖**创建时不接受到账信息**，到账平台与到账日一律在 **confirm/preview** 传 `cash_platform_code` / `cash_confirm_date`（缺省 = 基金腿平台 / 本次有效确认日 C），创建期传入报 `CASH_PLATFORM_NOT_ALLOWED` / `CASH_CONFIRM_DATE_NOT_ALLOWED`。买入的扣款日固定为下单日 T（`cash_confirm_date` 只接受等于 T），确认期不允许借机改扣款平台/日期。

* **买入创建即扣款**（#493）：创建买入时配对 CASH sell 腿直接 `confirmed`、`trade_date = confirm_date = T`（基金腿仍 pending）——D 日快照不再被 pending 校验阻断，现金当日实扣并等额记在途（IN\_TRANSIT\_BUY）。确认时**核验**该腿状态/金额：不一致且扣款日**未被快照消费**时校正到一致，已被消费则 `SNAPSHOT_DEPENDENCY` 拒绝（决策 5，不静默改写历史）。

* **卖出确认时建到账腿**（#493）：创建只建基金腿（组号照常分配，`rebal_` 前缀）；确认按本次**确认后净额**新建 CASH buy 腿（`status=confirmed`、`trade_date` = 基金确认日 C、`confirm_date` = 到账日 A，缺省 A=C）。C ≤ D < A 的快照记等额在途（IN\_TRANSIT\_SELL），A 日起转 CASH。

* **配对 CASH 腿的日期闸门**（#493）：买入扣款腿两个日期同为下单日 T；卖出到账腿 `trade_date = C`、`confirm_date = A`，且 **`A >= C`**、**`A` 须为交易日**（违反分别报 `INVALID_DATE_ORDER` / `NON_TRADING_DAY`；创建期则一律不接受到账信息）。**闸门有两处实现，改日期闸门须同改两处**：确认与预览共用 `resolve_cash_leg_plan`；PUT 修正 confirmed 卖出的到账日是同口径的**第二处实现**（`_update_confirmed_sell_arrival_date`：内联校验、不经 plan，参照日期与快照守卫亦不同）。跨家族的数据不变量「任一 CASH 腿恒有 `trade_date <= confirm_date`」见[现金账本](../reference/business-constraints.md#rule-cash)。到账腿的日期形态决定读侧两口径何时重合：可用现金的流出按 `trade_date` 收口，而快照的现金增量与在途按 `confirm_date` 收口，只有 `trade_date == confirm_date` 时两者同时点（推理正文见 `position_service.py::calculate_available_cash` 的 docstring）。存量旧模型数据中可能存在不满足「买入扣款腿两日期同为 T」的残留行（基金确认日被传播进了扣款腿），盘点与处置结论见 [#493 切换 runbook](../runbooks/493-model-cutover.md) 的 #581 补盘记录。

* **整组生命周期口径**（#493）：cancelled 整组回退（含 CASH 腿）；删除基金腿级联删除 CASH 腿。unconfirm 买入组**保留 CASH 扣款腿 confirmed**（扣款既成事实，日期金额不动），卖出组删除 CASH 腿、回到未创建态，再确认沿用原组号重建。扣款生效锚定下单日 T，不向 CASH 腿传播基金 confirm_date。**组级快照保护**：组内任一腿确认日（缺省下单日）及之后已有快照 → 拒绝 update/cancel/delete/unconfirm（`SNAPSHOT_DEPENDENCY`，`details.from_date` 给出需删除的起始日）；改日期时**新值**一并纳入保护。调仓 CASH 腿只能由基金腿驱动，直接对其 confirm/unconfirm/cancel/delete 或用 PUT 改财务字段报 `CASH_TRADE_FORBIDDEN`（**notes 例外**）。

* **confirmed 卖出的到账日窄例外**（#493）：PUT 只额外开放 `cash_confirm_date`（只同步配对 CASH 腿的 `confirm_date`，不调用基金金额重算）；**不传即保持、显式 null 报 `INVALID_PARAM`、混入任何其他字段整体拒绝**（`CANNOT_MODIFY_CONFIRMED`）。pending 交易传 `cash_confirm_date` 同样 `INVALID_PARAM`。**notes-only 是非会计更新**：pending/confirmed 均可改，不重算金额、不镜像配对腿、不触发快照保护（cancelled 仍拒）。

* **可用现金时点口径**：pending 卖出不增加可用现金；买入按扣款平台校验可用现金（[现金账本](../reference/business-constraints.md#rule-cash)），确认时不足同样拒绝（卖出确认对称校验份额；`skip_available_check` 仅限 auto\_confirm 路径）。现金转移按 `transfer_date` 验资、available-cash 接口按当天时点（#493，`calculate_available_cash(as_of_date=…)`）。
