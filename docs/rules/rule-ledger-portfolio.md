---
rule_id: rule-ledger-portfolio
authority: docs/reference/business-constraints.md#rule-ledger-portfolio
load_when: backend/app/services/ledger_profit_service.py, backend/app/services/ledger_service.py, backend/app/routers/portfolios.py
invariants_test: backend/tests/integration/test_ledger_profit.py::TestLedgerProfit, backend/tests/integration/test_ledger_cash_isolation.py::TestCashIsolation, backend/tests/integration/test_ledger_performance.py::TestPerformanceKoujingA
---

# 规则单元：台账型组合（rule-ledger-portfolio）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-ledger-portfolio)。本文件持有台账型组合的写侧配对、收益锚点、绩效与跨入口聚合规则，不持有接口字段清单。

台账型（`kind='ledger'`）组合用独立台账表记平台市值与本金进出，与净值化双层账本完全隔离（#905）；收益与更新口径按 #1086 SPEC v2（2026-12-19 确认）。

- **两表与隔离（D1/D5）**：`ledger_entry` 每平台每日一条绝对市值，`ledger_flow` 同平台同日可多笔本金进出。两表可 update/delete，每次写入经 `record_audit` 留痕；字段与唯一键由模型持有。台账记录不被净值化现金、在途或快照口径消费，现金分类只作展示，不进入可用现金。
- **写侧闸门**：仅 `kind='ledger'` 且 `active` 可写；draft 拒 `PORTFOLIO_NOT_ACTIVE`，净值型调台账端点拒 `PORTFOLIO_KIND_NOT_ALLOWED`。市值 ≥0、金额闸门同 `manual_market_value`（`INVALID_AMOUNT`）；日期允许任意自然日，不校交易日。
- **流水配市值**：新增流水或日期真正变更时，必须有同组合同平台同日市值（同批提交或已存在），否则 `LEDGER_FLOW_REQUIRES_VALUATION`。市值是含当日全部流水后的余额；多笔同日流水合并计算。历史缺配对流水未改期的金额、方向、备注编辑仍允许纠错，读侧继续披露断链。单条端点保留；批量更新共用一个日期，单事务，任一校验失败整体回滚。同平台同日重复市值仍拒绝，不隐式覆盖或预填。允许删除市值，不以流水依赖阻塞纠错。
- **收益与截止日（D2/D3）**：默认 `D` 为组合最后估值日；显式截止日仅作上限，`D` 为不晚于上限的最后估值日，响应披露实际日期。当前市值 = 各平台 ≤D 最近一条市值之和（step-forward）；净入金 = ≤D 流入 − 流出；累计收益 = 当前市值 − 净入金。晚于 D 的流水不计入本次台账收益汇总或 MWR；流水列表与既有 `cash-flow` 全历史本金摘要仍保留全部记录。draft → None；active/closed 无估值 → 市值/收益 0、截至日期 None。净入金为负允许录入并告警，不硬拒或静默。批量汇总每组合各自取 D，不逐组合重查库。
- **累计原子链式 TWR**：按全部平台估值日去重升序，以组合首估值日为基准。每段 `(start,end]` 用平台 step-forward 的 BMV/EMV 与段内净现金流计算 Modified Dietz：`R=(EMV−BMV−CF)/(BMV+Σw_i·CF_i)`，`w_i=(T−t_i)/T`。累计收益为各段 `(1+R)` 的几何连乘减 1，以百分数最终量化，不提前量化链段。少于两个估值日 → None + `insufficient_history`；任一段 BMV 或分母 ≤0 → 整体 None + `invalid_base`；任一段流水缺同平台同日估值 → 整体 None + `missing_valuation`，不返回部分链或假零。首估值日及之前流水视为期初投入，不产生段；无流水的稀疏估值可桥接，不要求逐日估值。历史不补录。
- **平台行「较上次」**：上一条取严格早于当前日的同平台市值，按该平台单段 Modified Dietz 计算。现金类 → None + `not_applicable`；首条 → None + `first_record`；BMV/分母异常 → None + `invalid_base`；段内流水缺同平台同日估值 → None + `missing_valuation`。删除配对估值后，相关行与累计 TWR 降级；无流水段仍可桥接。
- **绩效范围**：提供 MWR（XIRR，年化）与累计 TWR（`twr_chained`），披露截至日期与 TWR 不可算原因；台账六窗 `return_1m/3m/6m/ytd/1y/3y` 恒 None。`twr`、`annualized_twr`、波动率、回撤及 nav 类恒 None，无净值序列，不复活逐日重估口径 B。MWR 的投入为负流、取回为正流，终值为 D 日市值；无外部流、非正期末值或无解 → None。年化可靠性沿用持有期不足 90 天提示。净值型既有字段数值与算法不变。
- **列表与仪表盘聚合（R8）**：列表、详情和仪表盘复用台账汇总；台账 `cumulative_return=None`、`investor_count=0`，平均收益率只算净值型。仪表盘只读 active，总资产/收益跨口径合并，None 按 0。逐行 MWR 与绩效同源；聚合 XIRR 将外部流与各组合各自末估值日终值并集后单次求解，不平均或用 CAGR。所有有外部流组合均须有正期末值，无外部流的空组合不阻塞；缺终值 → `insufficient_flows`，无解 → `no_solution`，跨度不足 90 天 → `short_history`。CLI 与 REST 同口径。
