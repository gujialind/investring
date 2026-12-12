---
rule_id: rule-ledger-portfolio
authority: docs/reference/business-constraints.md#rule-ledger-portfolio
load_when: backend/app/services/ledger_profit_service.py, backend/app/services/ledger_service.py, backend/app/routers/portfolios.py, backend/tests/integration/test_ledger_profit.py, backend/tests/integration/test_ledger_performance.py
invariants_test: backend/tests/integration/test_ledger_profit.py::TestLedgerProfit, backend/tests/integration/test_ledger_cash_isolation.py::TestCashIsolation, backend/tests/integration/test_ledger_performance.py::TestPerformanceKoujingA
---

# 规则单元：台账型组合（rule-ledger-portfolio）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-ledger-portfolio)。

台账型（`kind='ledger'`）组合用独立台账表记平台市值与本金进出，与净值化双层账本完全隔离（#905 PR2）。

- **两表**：`ledger_entry`（平台市值台账，每平台每日一行绝对市值，唯一键 `(portfolio_code, platform_code, value_date)`，`asset_kind ∈ {cash, non_cash}` 展示分类）；`ledger_flow`（本金进出流水，`direction ∈ {inflow, outflow}`，`amount>0`，同平台同日可多笔，无唯一约束）。两表可 update/delete（D5），每次写入经 `record_audit` 留痕（old/new），无 ORM 禁改 hook。
- **隔离（D1）**：`ledger_entry`/`ledger_flow` **不被** `calculate_available_cash`、`compute_cash_balance`、快照在途、`cash_flow_service` 消费——台账现金类记录不进可用现金/在途口径（守门 `test_ledger_cash_isolation`）。
- **写侧闸门**：仅 `kind='ledger'` 且 `active` 可写（draft 拒 `PORTFOLIO_NOT_ACTIVE` 并提示先激活，S3）；净值型调台账端点拒 `PORTFOLIO_KIND_NOT_ALLOWED`。市值 ≥0、金额闸门同 `manual_market_value`（`INVALID_AMOUNT`）；`value_date`/`flow_date` 允许任意自然日（D3，不校交易日）。
- **收益（D2）**：`ledger_profit_service.compute_ledger_totals`——当前市值 = Σ_platform（`value_date ≤ D` 最近一条市值，step-forward）；净入金 = Σ inflow − Σ outflow（`flow_date ≤ D`）；累计收益 = 当前市值 − 净入金。draft → None；active 无记录 → 0。净入金为负允许录入 + 告警（S4，不硬拒不静默）。读侧分流：`_derive_portfolio_totals`/`get_cash_flow` 台账型走台账口径，净值型逐字不变。
- **绩效（P1=口径A）**：`compute_ledger_performance` 只给 `mwr`（XIRR，复用 `performance_service._xirr`，inflow 负流/outflow 正流 + 期末市值正流，`when=flow_date`）与区间收益 `return_1m/3m/6m/ytd/1y/3y`（Modified Dietz：`R=(EMV−BMV−CF)/(BMV+Σw_i·CF_i)`，`w_i=(T−t_i)/T`，BMV/EMV step-forward）；`twr`、波动率、回撤、nav 类恒 None（台账无净值序列，不硬算），不新增 `data_sparse` 字段，披露沿用 `annualization_reliable`（holding_days<90→False）。区间起点无记录（BMV=0）或不足窗口 → None。窗口锚点与产品级、净值型同名窗口同源（#1078）：`1m/3m` = 30/90 自然日、`6m/1y/3y` = 日历月/年、`ytd` = 当年 1 月 1 日；锚点改用 30/90 自然日后（#1078 决策 B，此前台账型用 `relativedelta(months=1/3)`），首条记录落在两锚点之间的组合会在「有值」与「历史不足」之间变化，属口径修正而非回归。
- **列表与仪表盘聚合（R8，#905 PR3）**：`list_portfolios` 按 `kind` 分流——净值型 `total_value`/`total_profit` 与详情 `_derive_portfolio_totals` 同源（列表走 `_nav_list_aggregates` + `_nav_totals`，详情走 `_nav_totals_from_latest` → `_nav_totals`），`cumulative_return`/`investor_count` 沿用快照口径逐字不变；台账型走 `ledger_profit_service.compute_ledger_totals_batch`（固定 3 查询批量覆盖本页全部台账组合，非逐组合 N+1，与 `compute_ledger_totals` 同源），`cumulative_return=None`/`investor_count=0`。`list_portfolios` 的平均收益率仍只在净值型集合计算（台账无净值序列、收益率语义不同，不纳入平均以免无定义量，UI 标「不含台账型」）。缺失值显式定义：nav 无快照→None；台账 draft→None、active/closed 无记录→0（同详情）。`GET /api/dashboard/summary` 只读汇总 active 组合（draft/closed 除外）：总资产/总收益跨口径合并且 None 按 0；逐行 nav/ledger MWR 与既有绩效口径同源，台账 `cumulative_return=None`。聚合 XIRR 将全部 active 组合的外部现金流与各组合自身期末市值（nav 最新快照；ledger `business_today` step-forward）按日期并集后单次求解，不取逐组合平均、不用 CAGR；仅当所有有外部流的组合均有可用正期末值时并入期末值并求解，否则整体返回 `insufficient_flows` 且不求解，无外部流的空组合不阻塞；无解→`no_solution`，跨度<90→`short_history` 并保留诊断值。前端台账视图见 `frontend/src/components/shared/LedgerContent.tsx`（绩效口径A 渲染 `LedgerPerformance.tsx`，写入口按 isAdmin 隐藏 S8）；CLI `ir ledger` 命令组与 REST 同口径。
