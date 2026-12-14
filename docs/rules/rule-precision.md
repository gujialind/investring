---
rule_id: rule-precision
authority: docs/reference/business-constraints.md#rule-precision
load_when: backend/app/utils/quantize.py, backend/app/services/snapshot_service.py, backend/app/services/market_data_service.py, backend/tests/unit/test_quantize.py, backend/tests/integration/test_snapshot_position_precision.py, backend/tests/integration/test_snapshot_holding_precision.py
invariants_test: backend/tests/unit/test_quantize.py::TestQuantizeNav, backend/tests/unit/test_quantize.py::TestFinancialQuantizationGuard, backend/tests/integration/test_snapshot_position_precision.py::test_total_value_is_the_sum_of_quantized_position_rows, backend/tests/integration/test_snapshot_holding_precision.py::test_market_value_boundary_is_half_up
---

# 规则单元：量化产生点清单（rule-precision）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-precision)。

份额与金额 2 位、净值/市值/成本价 4 位，三者均 ROUND_HALF_UP、负数按绝对值远离零对称，量化误差计入基金财产（#87 份额、#94 金额的历史依据；#428 起显式承诺 HALF_UP，此前 4 位口径曾走 Decimal 缺省 HALF_EVEN）。**量化只发生在下列产生点**，读取/累加路径不量化；可用量闸门先量化再精确比较、无容差。每个精度各有唯一 helper；不得绕过 helper 自行量化或另写 `0.01/0.0001` 标度，直接 `.quantize()` 不得依赖缺省 HALF_EVEN（#428 曾因此静默漂移）；零值、`AMOUNT_MISMATCH` 等业务容差及其他非量化字面量不在禁令内。实现与守门见 [quantize.py](../../backend/app/utils/quantize.py) 与 [test_quantize.py](../../backend/tests/unit/test_quantize.py)（`TestFinancialQuantizationGuard` 拦截登记的六个核心财务模块中绕过 helper 的直接量化，读侧豁免以实现侧台账为准）；范围与例外见[后端精度入口](../../backend/AGENTS.md#13-核心服务)。

* **份额产生点**（`quantize_shares`）：申购确认 `amount/nav`、调仓买入 `amount/price`、卖出与赎回的用户输入、份额事件的变动计算。

* **金额产生点**（`quantize_amount`）：卖出与赎回确认 `shares×nav`、买入金额与手续费的用户输入、申赎金额、现金分红 `cash_change`、`forced_adjustment` 用户填写、`manual_market_value` 写入、现金转移金额、trade PUT 直改。

* **净值/估值产生点**（`quantize_nav`，#428/#673/#696）：快照 `total_value` / `unit_price` / `unit_price_change_pct` / `in_transit_total`；产品持仓 `cost_price`（无本金额事件摊薄，#673，见[分红规则](rule-event-dividend.md)）与买入加权平均 `cost_price`、`market_value = 份额 × 净值`（#691）；投资人持仓 `cost_per_share` / `market_value` / `total_cost` / `profit`（#696，`total_cost` 由落库 `cost_per_share` 派生、`profit` 为两收口值之差）；场外传入价与 T 日净值两边归一到 4 位后精确比较（`PRICE_NAV_MISMATCH`，无容差）。

* **行情日涨跌产生点**（`quantize_nav`，#692）：`price_record.pct_change` 是**百分数**（1.2195 即 1.2195%），与快照 `unit_price_change_pct` 同 helper 同标度但**语义不同**（后者是组合净值日变动），两列不得互拷。收口覆盖场内 `pct_chg`、akshare 场外「日增长率」、港互认 `NAVCHGRT` 与 tushare `CN_OTC` 的累计净值就地推导（基准取更早最近一条累计净值非空行，刻意不引交易日历）。缺值、坏值与平盘 `0.0` 必须可区分：无基准或基准非正保持 NULL，**不伪造 `0.00%`**；平盘落 `0.0000`。净负涨跌是真实下跌，单价/累计净值判正与 `pct_change` 只判可用性**各用各的判据**（#701，口径正文见[快照](../reference/business-constraints.md#rule-snapshot)）。`market_data_service` 暂不在 `TestFinancialQuantizationGuard` 清单内（维护者决定）。

* **列标度不是收口点**（#691）：写入路径须自行量化到列标度，不得交给数据库方言——MySQL 按 `DECIMAL` 标度 half-away 舍入、SQLite 不强制，同一份数据两侧可差末位；生产落值与 `quantize_nav` 同口径是巧合不是保证，换驱动或列类型即静默漂移。`market_value` 逐行收口使 `total_value` = Σ 行市值（而非未收口乘积求和后一次舍入），与读侧按行聚合同口径（修复前生产两者已对不上）。#696 已把投资人持仓三列纳入：`total_cost` 由落库收口值 `cost_per_share` 派生（行内 `total_cost == quantize_nav(份额 × cost_per_share)`；使用未收口中间量会使行内 `total_cost` 与落库 `cost_per_share` 的差异随份额放大，故以落库收口值派生），`profit` 取两收口值之差、恒精确 4 位。后果：MySQL 上窗口含申购且加权平均商非恰好 ≤4 位的行在重算时**合法换值**（`market_value` / `cost_per_share` 不变），对账口径见 #696『生产落值不变（实测后收窄）』验收项。

* 估值口径（`market_value` / `total_value` / `unit_price` / `cost_per_share`）保持 4 位、不进现金账本；DB 字段精度收紧留作后续迁移。
