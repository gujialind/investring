---
rule_id: rule-cumulative-profit
authority: docs/reference/business-constraints.md#rule-cumulative-profit
load_when: backend/app/services/cumulative_profit_service.py, backend/app/routers/positions.py, backend/app/routers/investors.py
invariants_test: backend/tests/integration/test_cumulative_profits.py::TestInvestorGranularity, backend/tests/integration/test_cumulative_profits.py::TestPendingCashDividendFlows
---

# 规则单元：累计收益（rule-cumulative-profit）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-cumulative-profit)。

独立读侧计算（#598），与持仓列表旧 `profit_loss` 并存、不替换；经 #595 聚合端点与 #694 投资人端点（`cumulative_profit` 字段）接入，降级/404 一致但**缺省日期来源不同**：投资人端点取 `investor_holding` 最新快照日，聚合端点取 `portfolio_position` max。服务仅接受显式快照日（无组合市值快照报 `NOT_FOUND`；confirmed 交易缺 `actual_amount`、申赎缺 `amount` 报 `INVALID_AMOUNT`，属存量数据问题，见[错误码总表](../reference/business-constraints.md#错误码总表)）。聚合端点 `snapshot_date` 可选（#672）：不传 = 最新**持仓**快照日（与市值快照日不同），无组合市值快照则降级为 None；显式传入严格校验、不降级，无持仓或组合市值快照均报 `NOT_FOUND`（含组合代码与日期）。

- **基金（平台-产品键）**＝ D 日市值 ＋ confirmed 卖出腿实际到手（`actual_amount`）－ confirmed 买入腿含费支出 ＋ confirmed 平台/子记录事件现金净额（按 `ex_date` 应计）。强制调整份额由市值体现，**不虚构本金投入抵消**；再投资/拆分/合并不另计外部投入、不重复分红。**再投资应收（#743）**：`ex_date <= D < share_confirm_date` 时把除权应收 R 加回基金键（CASH 侧不动）；持仓读侧成对流水（`+R`@除息、`−R`@确认）只并入事件收益行、**不进事件现金流**。**pending 现金分红同口径（#837）**：pending 期按成对流水加回基金键，`profit_flows` 无日期维度，**必须按 leg 日期 ≤ D 过滤**，未来 `−R@pay` 不得提前抵消 `+R`；confirmed 后由现金腿同额接管、不双计。
- **CASH**＝ D 日现金 － confirmed CASH 腿净流入 － 基金事件**已到账**现金（有效现金日 ≤ D，#522）；强制现金调整与手动更新差额留在现金损益、不伪装成本金；转移与买卖回款不再赚一次收益，基金与 CASH 不双计；在途（含分红）不产生独立收益。
- **归属与边界**：收益归基金腿所在平台，不随现金到账平台搬迁；交易按 `confirm_date ≤ D`，pending/cancelled 与未来流水不入历史结果。历史键取「流水键 ∪ D 日持仓键」：清仓产品市值为零但保留累计收益，平台合计含清仓历史，绝不回查旧快照复活持仓行；结果不受分页/筛选截断。
- **三粒度严格相加**：平台-产品 →（产品, market）与平台两级汇总直接加总基础键的四位数值，不在汇总层另行舍入；量化只走统一入口（见[数值口径](../reference/business-constraints.md#rule-precision)）。
- **投资人（第四粒度，#694 方案 A）**＝ D 日 `investor_holding.market_value`（清仓者无行、市值为零）＋ Σconfirmed 赎回 `amount` − Σconfirmed 申购 `amount`（`confirm_date ≤ D`，pending/cancelled 不入历史结果）；键集合 = 当日持仓键 ∪ confirmed 流水键，清仓投资人不因份额归零而消失。**归属边界**：分红/强制调整现金腿不归属投资人（无 `investor_code`），手动更新差额留在现金损益。**与三粒度相加（#694）**：自洽闭环（含显式在途分红）闭合——分红经净值隐含进投资人市值、产品侧由基金腿显式应计，各含一次；不闭合只出现在两类降级形态，差额命名为「未归属到投资人的产品级收益」，属口径设计：① 有效现金日回退 `ex_date` 而现金未到账（CASH 腿预扣、差额 = 分红腿，到账后闭合）；② 历史 NULL 市值行按 0 计。
