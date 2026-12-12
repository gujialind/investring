---
rule_id: rule-precision
authority: docs/reference/business-constraints.md#rule-precision
load_when: backend/app/utils/quantize.py, backend/app/services/snapshot_service.py, backend/app/services/market_data_service.py, backend/tests/unit/test_quantize.py, backend/tests/integration/test_snapshot_position_precision.py, backend/tests/integration/test_snapshot_holding_precision.py
invariants_test: backend/tests/unit/test_quantize.py::TestQuantizeNav, backend/tests/unit/test_quantize.py::TestFinancialQuantizationGuard, backend/tests/integration/test_snapshot_position_precision.py::test_total_value_is_the_sum_of_quantized_position_rows, backend/tests/integration/test_snapshot_holding_precision.py::test_market_value_boundary_is_half_up
---

# 规则单元：量化产生点清单（rule-precision）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-precision)。

份额与金额统一 2 位小数、净值/市值/成本价 4 位小数、**三者均 ROUND\_HALF\_UP**、负数按绝对值对称（远离零进位，符合场外基金惯例），量化误差计入基金财产。**量化只发生在下列产生点**，读取/累加路径不量化；可用量闸门先量化再精确比较、无容差。每个精度各有唯一 helper，调用点不得写 `Decimal("0.01"/"0.0001")` 字面量——`quantize` 不传 `rounding=` 会走 Decimal 缺省的 HALF\_EVEN（#428 的教训：4 位口径曾静默漂移 7 处）。实现见 [quantize.py](../../backend/app/utils/quantize.py)，代表测试见 [test_quantize.py](../../backend/tests/unit/test_quantize.py)，其中 `TestFinancialQuantizationGuard` 检查财务范围内绕过统一 helper 的直接量化，边界数值测试另行验证舍入结果；范围与例外见[后端精度入口](../../backend/AGENTS.md#13-核心服务)。

* **份额产生点**（`quantize_shares`）：申购确认 `amount/nav`、调仓买入 `amount/price`、卖出与赎回的用户输入、份额事件的变动计算。

* **金额产生点**（`quantize_amount`）：卖出与赎回确认 `shares×nav`、买入金额与手续费的用户输入、申赎金额、现金分红 `cash_change`、`forced_adjustment` 用户填写、`manual_market_value` 写入、现金转移金额、trade PUT 直改。

* **净值/估值产生点**（`quantize_nav`，#428）：`_generate_portfolio_value_snapshot` 构造快照行的 `total_value` / `unit_price` / `unit_price_change_pct` / `in_transit_total`；`_generate_investor_holding` 的 `cost_per_share` 与 `market_value` / `total_cost` / `profit` 三列（#696，`total_cost` 由落库收口值 `cost_per_share` 派生、`profit` 为两收口值之差，见下）；`_generate_portfolio_position` 的产品持仓 `cost_price` 无本金额事件摊薄（#673，见[份额变动事件](../reference/business-constraints.md#rule-event)）与**买入路径的加权平均 `cost_price`**、持仓 `market_value = 份额 × 净值`（#691）；以及**确认对账比较**——场外传入价与 T 日净值两侧归一到 4 位后精确比较（`PRICE_NAV_MISMATCH`，无容差）。

* **行情日涨跌产生点**（`quantize_nav`，#692）：`price_record.pct_change` 是**百分数**（1.2195 即 1.2195%），列标度 `Numeric(8,4)`，与快照的 `unit_price_change_pct` 同 helper 同标度但**语义不同**（后者是组合净值日变动），两列不得互相拷贝。产生点都在 `market_data_service`：`_normalize_raw` 收口上游透传值（场内 `pct_chg`、akshare 场外「日增长率」、港互认 `NAVCHGRT`），`_derive_otc_pct_change` 收口 tushare 场外（`market="CN_OTC"`）的就地推导 `(accum_d / accum_prev − 1) × 100`——上游 `fund_nav` 不给涨跌幅字段，基准取该产品更早的最近一条累计净值非空行（刻意不引交易日历）。存量由迁移 0020 回填，SQL 侧 `ROUND(…, 4)` 在 MySQL 上是 half-away-from-zero、与 `quantize_nav` 同模式，落值一致属**实测性质而非 MySQL 的文档保证**（`×100` 的声明标度只 8 位，服务端在 `ROUND` 时保留了更高内部精度；docker `mysql:8.4` 上 20 万组 4 位净值对 0 例分叉，最贴边界穿越对亦同值——证据与复测前提见迁移 0020 头注释，不可当逐位对账凭据），SQLite 的 `ROUND` 走二进制 float，末位可差一个单位，只影响本地/CI 的展示列。缺值、坏值与平盘 `0.0` 三者必须可区分：无基准或基准非正时保持 NULL，**不伪造 `0.00%`**；平盘日落 `0.0000`，折成 NULL 前端读作「无数据」。净负涨跌是真实下跌，与「净值为负是坏值」是两件事——**单价与涨跌各用各的写入判据**（#701）：`unit_price`/`accumulated_nav` 走判正的判据，`pct_change` 只判可用性，两类输入不共用一个「必须为正」；口径正文见[快照](../reference/business-constraints.md#rule-snapshot)。`market_data_service` 暂不在 `TestFinancialQuantizationGuard` 的模块清单内，该文件的直接量化不由守卫拦截（维护者决定，纳入与否另议）。

* **列标度不是收口点**（#691）：写入路径须自行量化到列标度，不得把收口交给数据库方言。MySQL 在 INSERT 时按 `DECIMAL` 标度 half-away-from-zero 舍入，SQLite 不强制列标度——SQLAlchemy 把值存成二进制 float、读回时按列标度收口，而十进制半数存不进双精度，偏哪边逐值而定，同一份代码 + 同一份数据两侧可差一个末位（实测等份额两笔买入的 60 组构造 27 组分叉、2 位份额 × 4 位净值的 12 万组 2.5% 分叉）。生产（MySQL）落值恰好等于 `quantize_nav` 口径，来自驱动以 `repr()` 送字面量、服务端因此看到精确半数——是巧合不是保证，换驱动或列类型即静默漂移。`market_value` 逐行收口后 `total_value` 成为「Σ 行市值」而非「未收口乘积求和后一次舍入」，与读侧按行聚合（`holding_aggregation_service`、`/api/positions` 的持有收益）同口径；实测修复前**生产上这两者就已对不上**（`0.50×1.0001` 与 `200.10×1.0825` 两持仓：行市值之和 217.1084，组合市值 217.1083）。本条曾登记「尚未覆盖的同类写入点」——`_generate_investor_holding` 的 `market_value` / `total_cost` / `profit` 三列（`Numeric(15,4)`、按 `float()` 直写），#696 已收口覆盖：生产同形绑定路径实测（temp SQLite vs 本地 docker `mysql:8.4.11`，同 CI 镜像）`market_value` 2×4 形态 12 万组 1586 组分叉（1.32%，与 #691 的 2.5% 同量级、配比区间不同）、`total_cost` 现状形态（1~3 笔申购窗未收口商 × 2 位份额，商最长 28 位）0.63%、`profit` 差值形态 0.53%；其中 206+180 组 MySQL 落值 ≠ `quantize_nav(精确真值)` 是长小数经 `float()` 往返被 `repr()` 塌缩成较短半数字面量的**驱动侧失真**（服务端对其输入仍按 half-away 正确舍入——「巧合不是保证」正是指这类依赖），口径 A 收口后该形态消失、≤6 位取值域 12 万组实测 0 例不符。收口口径定为 `total_cost` 由落库收口值 `cost_per_share` 派生（行内自洽 `total_cost == quantize_nav(份额 × cost_per_share)`，模型注释即此语义；用未收口中间量则行内不一致随份额相对无界），`profit` 取两收口值之差、恒精确 4 位无需再量化（2 万组实测 0 分叉）。后果：MySQL 上窗口含申购且加权平均商非恰好 ≤4 位的行在重算时**合法换值**（`market_value` / `cost_per_share` 仍逐行不变），对账口径见 issue #696 收窄后的验收第 7 条。

* 估值口径（`market_value` / `total_value` / `unit_price` / `cost_per_share`）保持 4 位、不进现金账本；DB 字段精度收紧留作后续迁移。
