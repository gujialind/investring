---
rule_id: rule-event-dividend
authority: docs/reference/business-constraints.md#rule-event-dividend
load_when: backend/app/services/share_change_event_service.py, backend/app/services/snapshot_service.py, backend/app/constants/share_change_events.py, backend/tests/integration/test_share_events_reinvest_nav.py, backend/tests/integration/test_share_events_div_cash.py, backend/tests/integration/test_share_events_cost_price.py
invariants_test: backend/tests/integration/test_share_events_div_cash.py::TestComputeEventFieldsRejectsNonPositiveDivCash, backend/tests/integration/test_share_events_reinvest_nav.py::TestReinvestNavResolution, backend/tests/integration/test_share_events_cost_price.py::test_reinvest_dividend_dilutes_cost_price_preserving_basis, backend/tests/integration/test_share_events_cost_price.py::test_capital_free_shares_after_same_window_full_sell_get_zero_basis
---

# 规则单元：分红计算与免成本份额（rule-event-dividend）

> 本切片持有 `rule-event-dividend` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event-dividend)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* **分红再投资**是唯一“金额 → 份额”的事件（#425）：先 `quantize_amount(基数份额 × div_cash)` 确定到分的红利金额，再除以再投资净值并量化份额到 2 位，与现金分红及基金公司台账同口径；跳过中间金额量化可能跨舍入边界差 0.01 份。拆分/合并/送股仅为“份额 × 比例”。

* **再投资净值解析**（#744）：红利再投资只发生在场外登记份额（`market` 为 CN_OTC / HK_MUTUAL）；场内份额只能现金分红，录入 `reinvest_dividend` 报 `INVALID_PARAM`。`reinvest_nav` 可留空（录入时净值常未发布），显式 0/负数拒绝。预览与确认共用 `resolve_reinvest_nav`，恒取 `price_record` 中**除息日**（`ex_date`）当日净值——不取权益登记日净值、不向前回退、更不得回退 1.0；缺失报 `MISSING_NAV`，手填值只作一致性校验（`quantize_nav` 归一后不等报 `PRICE_NAV_MISMATCH`）、不覆盖数据源值。确认把解析净值回写 `reinvest_nav` 并记入审计，回退（含级联）不清空。确认可显式 `sync_nav` 在缺净值时回填重试一次；生成后自动确认不同步，缺净值时事件保持 pending、由用户手动确认。

* **每份分红金额必须为正**（#764）：`div_cash` 是两类分红事件的唯一金额输入（现金分红 `cash_change = 基数份额 × div_cash`、再投资按它折份额），显式 `0` 会落一条「0 份额 / 0 现金」的空事件污染列表与统计，负数会折出负向份额（再投资）或负向现金（现金分红），成本摊薄与收益方向随之反转（现场：`div_cash = -0.0039` 的再投资事件曾创建成功并算出 `shares_change = -3.86`）。故 `cash_dividend` 与 `reinvest_dividend` 同口径拒绝 `div_cash <= 0`（`INVALID_PARAM`，`details.field = "div_cash"`；同一判据还把非有限值 NaN/Inf 一并判非法且自身不抛异常，见下一条），判据单点 `share_change_event_service.dividend_div_cash_invalid`，创建 / 更新（合并后值）/ 确认与预览共用的 preamble / **计算单点 `compute_event_fields`**（#771 追加，兜住绕过 preamble 的调用与存量脏行）四处同码同消息，拒绝即零写入（事件保持原状态、无审计、无子记录）。**省略（NULL）刻意放行**：该列可空，人工录入允许「先建事件、金额待补」，在确认侧拒绝缺失值会把一条待补录的正常记录变成确认失败；缺失与非法是两件事，不得合并处理（检测口的缺失形态已由 #771/#881 在检测阶段挡掉（tushare/akshare），不再靠这条放行）。放行的**后果边界**要一并读：两条折算路径都写 `div_cash or 0`（现金分红在 `compute_event_fields`、再投资在 `reinvest_dividend_amount`），故 NULL 折出的正是同一条「0 现金 / 0 份额」空事件且**确认能成功**；同理 `div_cash = 0.0001` 配小基数份额，量化到分后仍是 `0.00`。即本条门禁挡的是**字面非正值**，不是「空事件」这个后果——不得据此认为「不会再出现 0 值分红事件」，也不得反过来在此加结果侧门禁（那会把待人工补录的行变成确认失败，正是上面放行要避免的）。守门：`test_share_events_div_cash.py::TestNullDivCashYieldsEmptyEvent`、`::TestComputeEventFieldsRejectsNonPositiveDivCash`。非分红类型不校验：前端历史上对所有类型都提交 `div_cash: 0`（同 `reinvest_nav`），拒绝会误伤拆分/合并/送股/强制调整的正常录入。

* **无本金额事件必须摊薄产品持仓成本价**（#673）：再投资/拆分/合并/送股改变份额时**没有外部资金进出**，`portfolio_position.cost_price` 按成本基数守恒摊薄或浓缩——`新成本价 = 旧份额 × 旧成本价 / 新份额`（`quantize_nav` 到 4 位），使 `份额 × 成本价` 只反映外部投入的本金。否则免成本份额被按原成本价计入，`holding_profit` 系统性低估（2:1 拆分下 1000 份 @1.0 会凭空产生 −1000 的假亏损）。这与读侧的「现金分红加回」是同一复权口径的两种形态：现金分红靠市值不涨 + 加回 `cash_change`，再投资靠市值涨 + 基数不涨，两者不得互相串味或重复计入。
  - 适用类型清单以 `constants/share_change_events.py::CAPITAL_FREE_SHARE_EVENT_TYPES` 为准，**刻意不与** `share_change_event_service.py::STRUCTURAL_SHARE_TYPES` 合并（两者集合当前相同、语义无关，后者是现金型产品拒绝份额变动的判据）。`forced_adjustment` 排除：`shares_change` 由用户直填，可能是数据纠错也可能是外部转入，无单一客观本金口径；现金分红份额不变，天然无影响。
  - 买入路径的加权平均是**基数可加**、本摊薄是**基数守恒**，因此两序在**未舍入的代数意义**上等价（终值 = `Σ成本基数 / Σ份额`），实现固定按「先买入、后事件」执行。两段各自在产生点收口到 4 位后，**换序不再逐位复现**：先收口的成本价会被份额比放大误差，上界约为 `5e-5 × 旧份额 / 新份额`（实测 3120 组配比，#691 后两序最大差 `0.0043`，出现在 1001 份缩到 11 份的重度合并；#691 前最大差不足一个末位，因为买入段当时不收口、只有摊薄段收口）。该差异只在估值/展示口径，不进现金账本、不改变守恒的经济实质；需要逐位对账时**比对成本基数而非成本价**（误差上界见下一条）。
  - 成本价按列标度 4 位落库，由它反推的成本基数带 `份额 × 5e-5` 的固有量化误差，故 `holding_profit` 与 `cumulative_profit` 的残差**按该上界判定、不按固定分值判定**（走全历史净流量、完全不读成本价的 `cumulative_profit` 是精确侧）。存量历史快照不回算，修正走 `recalculate_snapshots` 逐日重建（该函数自动向后扩展到最新快照日），无迁移。
  - **基数为 0 是合法状态，不得折叠成 NULL**：权益登记日之后清仓、白得份额仍在同一生成窗口到账时（红利再投份额按登记日持仓派发，与之后是否卖出无关），摊薄结果是 `cost_price = 0`、持有收益等于市值。写库与次日读回一律按 `is not None` 判定——0 折成 NULL 会让该行退出持有收益聚合（读侧对 NULL 成本价一律置未知），真实收益从界面上消失。
