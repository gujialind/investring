---
rule_id: rule-ledger-portfolio
authority: docs/reference/business-constraints.md#rule-ledger-portfolio
load_when: backend/app/services/ledger_profit_service.py, backend/app/services/ledger_service.py, backend/app/routers/portfolios.py
invariants_test: backend/tests/integration/test_ledger_profit.py::TestLedgerProfit, backend/tests/integration/test_ledger_cash_isolation.py::TestCashIsolation, backend/tests/integration/test_ledger_performance.py::TestPerformanceKoujingA
---

# 规则单元：台账型组合（rule-ledger-portfolio）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-ledger-portfolio)。

台账型（`kind='ledger'`）组合用独立台账表记平台市值与本金进出，与净值化双层账本完全隔离（#905）。

- **两表**：`ledger_entry`（平台市值台账，每平台每日一行绝对市值，唯一键 `(portfolio_code, platform_code, value_date)`，`asset_kind ∈ {cash, non_cash}` 作展示分类）；`ledger_flow`（本金进出，`direction ∈ {inflow, outflow}`，`amount>0`，同平台同日可多笔、无唯一约束）。两表可 update/delete（D5），每次写入经 `record_audit` 留痕（old/new），无 ORM 禁改 hook。
- **隔离（D1）**：`ledger_entry`/`ledger_flow` **不被** `calculate_available_cash`、`compute_cash_balance`、快照在途、`cash_flow_service` 消费——台账现金类记录不进可用现金/在途。
- **写侧闸门**：仅 `kind='ledger'` 且 `active` 可写（draft 拒 `PORTFOLIO_NOT_ACTIVE` 并提示先激活，S3）；净值型调台账端点拒 `PORTFOLIO_KIND_NOT_ALLOWED`。市值 ≥0、金额闸门同 `manual_market_value`（`INVALID_AMOUNT`）；`value_date`/`flow_date` 允许任意自然日（D3，不校交易日）。
- **收益（D2）**：当前市值 = Σ_platform（`value_date ≤ D` 最近一条市值，step-forward）；净入金 = Σ inflow − Σ outflow（`flow_date ≤ D`）；累计收益 = 当前市值 − 净入金。draft → None；active 无记录 → 0。净入金为负允许录入 + 告警（S4，不硬拒不静默）。读侧按 `kind` 分流：台账型走台账口径，净值型逐字不变。
- **绩效（P1=口径A）**：只给 `mwr`（XIRR：inflow 负流、outflow 正流，期末市值正流，`when=flow_date`）与区间收益 `return_1m/3m/6m/ytd/1y/3y`（Modified Dietz：`R=(EMV−BMV−CF)/(BMV+Σw_i·CF_i)`，`w_i=(T−t_i)/T`，BMV/EMV step-forward）；`twr`、波动率、回撤、nav 类恒 None（无净值序列，不硬算），不新增 `data_sparse`，披露沿用 `annualization_reliable`（holding_days<90→False）。区间起点无记录（BMV=0）或不足窗口 → None。窗口锚点与产品级、净值型同源（#1078）：`1m/3m`=30/90 自然日、`6m/1y/3y`=日历月/年、`ytd`=1 月 1 日；#1078 决策 B 后 1m/3m 用 30/90 自然日，锚点间首条记录可能在有值/历史不足间变化，属口径修正。
- **列表与仪表盘聚合（R8，#905）**：`list_portfolios` 按 `kind` 分流——净值型 `total_value`/`total_profit` 与详情同源，`cumulative_return`/`investor_count` 沿用快照口径；台账型 `cumulative_return=None`/`investor_count=0`。平均收益率只算净值型。缺失值：nav 无快照→None；台账 draft→None、active/closed 无记录→0。`GET /api/dashboard/summary` 只读 active，总资产/总收益跨口径合并且 None 按 0；逐行 MWR 同绩效口径。聚合 XIRR 将全部 active 组合的外部现金流与各自期末市值（nav 最新快照；ledger `business_today` step-forward）按日期并集单次求解，不取平均、不用 CAGR；仅当所有有外部流的组合均有正期末值才并入求解，否则整体 `insufficient_flows`；无外部流的空组合不阻塞；无解→`no_solution`，跨度<90→`short_history`。CLI `ir ledger` 与 REST 同口径。
