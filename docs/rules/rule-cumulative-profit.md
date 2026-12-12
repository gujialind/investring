---
rule_id: rule-cumulative-profit
authority: docs/reference/business-constraints.md#rule-cumulative-profit
load_when: backend/app/services/cumulative_profit_service.py, backend/app/routers/positions.py, backend/app/routers/investors.py, backend/tests/integration/test_cumulative_profits.py
invariants_test: backend/tests/integration/test_cumulative_profits.py::TestInvestorGranularity, backend/tests/integration/test_cumulative_profits.py::TestPendingCashDividendFlows
---

# 规则单元：累计收益（rule-cumulative-profit）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-cumulative-profit)。

独立读侧计算（#598，`cumulative_profit_service.compute_cumulative_profits`），与持仓列表旧 `profit_loss` 并存、不替换；经 #595 组合详情页聚合端点（`GET /positions/portfolio/{code}/holdings/by-product|by-platform`）与 #694 投资人列表端点（`GET /api/portfolios/{code}/investors` 的 `cumulative_profit` 字段，同 #672 降级/404 语义）接入；两端点降级/404 语义一致但**缺省日期来源不同**——投资人端点缺省取 `investor_holding` 最新快照日（非聚合端点的 `portfolio_position` max）。**服务函数**只接受显式快照日（该日无组合市值快照报 `NOT_FOUND`；confirmed 交易缺 `actual_amount`、confirmed 申赎缺 `amount` 报 `INVALID_AMOUNT`——属存量数据不完整，见[错误码总表](../reference/business-constraints.md#错误码总表)），固定批量查询、只读不 commit。**聚合端点**的 `snapshot_date` 为可选查询参数（#672，偏离 #598 原措辞、已回填）：不传 = 最新**持仓**快照日（`portfolio_position` max，与 `get_latest_snapshot_date` 的市值快照日不是同一个日期），该日无组合市值快照时响应字段降级为 None（前端按可空占位渲染）；显式传入则严格校验、不降级，该日无持仓快照或无组合市值快照均报 `NOT_FOUND`（消息含组合代码与日期）。

- **基金（平台-产品键）**＝ D 日市值 ＋ confirmed 基金卖出腿实际到手（`actual_amount`）－ confirmed 基金买入腿含费支出 ＋ confirmed 平台/子记录事件现金净额（按 `ex_date` 应计）。强制调整的份额增减由市值体现，**不虚构本金投入抵消**；再投资/拆分/合并不另计外部投入、不重复分红。**再投资应收保证窗口内收益连续（#743）**：基金市值在除息日因净值除权下跌 R、在份额确认日因份额到账回升 R，`ex_date <= D < share_confirm_date` 时把应收金额加回基金键收益（CASH 侧不动——再投资无现金腿）；持仓读侧的成对流水（`+R`@除息日、`−R`@份额确认日）只并入事件收益行、**不进事件现金流**，计入现金流会凭空抬高 CASH 累计收益。**pending 现金分红同口径（#837）**：pending 期把 R 按成对流水加回基金键（`+R@ex_date`、`−R@cash_pay_date`），本服务的 `profit_flows` 无日期维度，**必须按 leg 日期 ≤ D 逐条过滤**——未来的 `−R@pay` 不得提前抵消 `+R`；confirmed 后由事件现金腿同额接管、不双计，CASH 侧不动。
- **CASH**＝ D 日现金 － confirmed CASH 腿净流入 － 基金事件**已到账**现金（有效现金日 ≤ D，#522）；CASH 自身强制现金调整与手动更新差额留在现金损益、不伪装成本金；转移与买卖回款不再赚一次收益，基金与 CASH 不双计。在途（含分红在途）不产生独立收益。
- **归属与边界**：收益归基金腿所在平台，不随现金到账平台搬迁；交易按 `confirm_date ≤ D`、pending/cancelled 与未来流水不入历史结果。历史键取「流水键 ∪ D 日持仓键」：清仓产品市值为零但保留累计收益，平台合计含该平台清仓历史，绝不回查旧快照复活持仓行；结果不受列表分页/筛选截断。
- **三粒度严格相加**：平台-产品 →（产品, market）与平台两级汇总直接加总基础键的四位数值，不在汇总层另行舍入；量化只走统一入口（见[数值口径](../reference/business-constraints.md#rule-precision)）。
- **投资人（第四粒度，#694 方案 A）**＝ D 日 `investor_holding.market_value`（清仓者当日无行、市值为零）＋ Σconfirmed 赎回 `amount` − Σconfirmed 申购 `amount`（`confirm_date ≤ D`，pending/cancelled 不入历史结果）；键集合 = 当日持仓键 ∪ confirmed 流水键，清仓投资人不因份额归零而消失。**归属边界**：分红/强制调整的现金腿不归属到投资人（`share_change_event` 无 `investor_code` 列），手动更新差额留在现金损益。**与三粒度的相加关系（#694 实测定案，修正 issue 原推断）**：自洽业务闭环（含显式在途分红）下逐时点闭合——分红经组合净值隐含进投资人市值（`market_value = shares × unit_price`），产品侧由基金腿显式应计，两侧各含一次；不闭合只出现在两类降级形态，差额显式命名为「未归属到投资人的产品级收益」，属口径设计而非缺陷：① 有效现金日缺省回退 `ex_date` 而现金未到账（CASH 腿预扣、差额 = 分红腿，显式到账日后闭合）；② 历史 NULL 市值行投资人侧按 0 计。受控场景由 `test_cumulative_profits.py::TestInvestorGranularity` 钉住。
