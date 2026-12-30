# 业务规则、约束与边界

> 本文件是完整领域规则的唯一正文；[根指南](../../AGENTS.md) 只提供导航和摘要。错误码的「码名 ↔ 触发条件 ↔ HTTP 状态 ↔ 抛出位置」穷尽清单见[错误码总表](error-codes.md)，由 `backend/tests/unit/test_error_codes_doc_sync.py` 守门。本文件持有业务意图、边界和理由；与源码的分工及冲突处理见[文档规范](documentation.md#doc-ownership)。

<a id="rule-ledger"></a>
## 双层账本

完整规则正文见 [规则单元 rule-ledger](../rules/rule-ledger.md)；本节只保留导航与摘要。摘要：投资人份额与资产层持仓分账，由每日组合净值唯一连接；仅申赎同时改两层，净值只在快照生成时定义。

<a id="rule-investor"></a>
## 投资人与份额

完整规则正文见 [规则单元 rule-investor](../rules/rule-investor.md)；本节只保留导航与摘要。摘要：份额记在 `investor_holding`、不分平台，只因申赎变化；可用份额实时计算，成本价与「持仓收益」口径见切片。

<a id="rule-product"></a>
## 产品与市场

完整规则正文（产品主键与场内/场外表、数据源切换与批量换源、机器码/显示码、虚拟产品、五维分类与批量分类、列表行情与收益、持仓按产品业绩、停用语义）已切片到 [规则单元 rule-product](../rules/rule-product.md)；本节只保留导航与不可省略的摘要，**条件、理由、例外与决策来源随正文迁往切片；本批按源码/文档分工压缩实现事实，未改变业务判定**（#1061 Phase 2）。锚点 `rule-product` 保持在本文件，既有链接无需改写。

- `product` 主键 `(code, market)`；场内/场外分支由 market 驱动，`nav_lag_days` 独立、`confirm_days` 按 market + `is_qdii` 推导。
- 净值型产品可切换 tushare/akshare，换源前连通检测；港互认只 akshare；历史净值保留、快照不自动重算。
- `product.code` 为机器键，`display_code` 只读派生；虚拟产品不可交易/停用；五维分类正交，快照无分类列。
- 批量换源整批 fail-fast + 逐产品 checkpoint；批量分类整批事务，任一失败整批不改。
- 停用只挡新增调仓，存量交易/事件/快照/读路径不受影响。

<a id="rule-cash"></a>
## 平台与现金账本

完整规则正文（分账与 CASH 腿、现金更新 #976、事件现金与在途 #522/#743/#765/#837、现金流水读侧 #725/#948）已切片为 4 个规则单元；本节只保留导航与不可省略的摘要，条件、理由、例外与决策来源随正文迁往切片。

- 现金按平台分账，变动必须显式记录，不从申赎/调仓隐式反推；CASH 腿仅由申赎、调仓配对、跨平台转移生成。
- 现金分红按有效现金日（`cash_pay_date`，NULL 回退 `ex_date`）入 CASH；手动更新为绝对覆盖、按 (组合, 平台, 日期) 唯一，更新日已进快照即冻结。
- 完整正文：[现金账本核心](../rules/rule-cash.md)、[现金更新 #976](../rules/rule-cash-override.md)、[事件现金与在途](../rules/rule-cash-transit.md)、[现金流水读侧](../rules/rule-cash-flow.md)。

<a id="rule-cash-override"></a>
<a id="rule-cash-transit"></a>
<a id="rule-cash-flow"></a>

<a id="rule-snapshot"></a>
## 快照

完整规则正文（前提、生成前/后到期补确认、连续原则、增量累加、严格取价、缺价唯一形态、删除必级联、重算单一事务、零快照守卫、并发有界重试）已切片到 [规则单元 rule-snapshot](../rules/rule-snapshot.md)；本节只保留导航与不可省略的摘要，**条件、理由、例外与决策来源逐条随正文迁往切片，未删减**（#1061 Phase 2 快照域试点）。锚点 `rule-snapshot` 保持在本文件，既有链接无需改写。

- 三表只增不改（ORM before_update/before_delete 兜底，内部删除走 bulk delete），每日汇总、保留完整历史，生成顺序固定：`portfolio_position` → `portfolio_value_snapshot` → `investor_holding`。
- **严格交易日连续**：从最新快照日的下一交易日起连续生成，失败即停、不能跳日；**严格取价**：只由产品 `nav_lag_days` 决定取价日，缺指定日行情必须报 `MISSING_NAV`、不得回退——唯一例外是**已确认的产品级非披露日例外**（#1198）：名义日无净值且该 `(产品, 市场, 名义日)` 例外已确认时，沿用之前最近一个已入库净值（陈旧度上限 3 个交易日），真实净值优先、非例外日仍严格失败，详见[规则单元](../rules/rule-snapshot.md)。
- **重算为单一事务**：对外完整成功或无变化；允许的单笔自动确认失败（`auto_confirm_failed`）与需要整体回滚的失败必须区分。
- 实现入口 [snapshot_service.py](../../backend/app/services/snapshot_service.py)；代表测试 [test_snapshot_service.py](../../backend/tests/unit/test_snapshot_service.py)。

## 可用量口径

冻结份额/现金必须**实时计算**，不能仅读快照 `frozen_shares` / `frozen_amount`。

* **基金可用份额**（#277）= 最新快照份额 − SUM(pending 卖出) − SUM(快照未覆盖的 confirmed 卖出) + SUM(快照未覆盖的 confirmed 事件**负向** `shares_change`，`ex_date > 最新快照日` [≤ T])。
  - 事件增量**只计平台级行**（`platform_code IS NOT NULL`）——基金级父记录持汇总值，父子同计会双算。
  - **正向变动不计入**：入快照前保守低估，防事件被撤销后已放行的卖出成为事实超卖。
* **投资人可用份额** = 最新快照份额 − SUM(pending 赎回) − SUM(快照未覆盖的 confirmed 赎回)。份额变动事件不并入——组合份额仅因申赎变化，事件作用于基金/平台维度、不改投资人份额账本。
* **可用现金**的业务时点见[现金账本](#rule-cash)，标量、同口径批量入口及不可混用的边界见[后端核心服务](../../backend/AGENTS.md#13-核心服务)（`calculate_available_cash` / `calculate_available_cash_batch` / `compute_cash_balance`）。
* **自身扣款加回**（#493，`validate_buy_cash_with_addback` 内）：校验买入支出时把**自身组内 CASH sell 腿**（pending/confirmed，买入扣款腿创建即 confirmed）的金额加回一次——它已在本时点的余额口径中被扣掉（快照基线或快照后增量），不加回会把合法确认误拒。**查询时点之后**的扣款（`trade_date > as_of`）尚未被计提，**不加回**；cancelled 腿不计入；扣款平台取自身腿的实际平台（跨平台买入不因日期前移而丢失）。
* 卖出/赎回输入份额**先量化到 2 位再与可用份额精确比较**（无容差），超出报 `INSUFFICIENT_SHARES`；买入/转移金额同理先量化再与可用现金精确比较，不足报 `INSUFFICIENT_CASH`。`skip_available_check` 仅限 auto\_confirm 路径。

<a id="rule-cumulative-profit"></a>
## 累计收益（全历史净流量口径）

完整规则正文见 [规则单元 rule-cumulative-profit](../rules/rule-cumulative-profit.md)；摘要：独立读侧（#598），与旧 `profit_loss` 并存。

<a id="rule-subscription"></a>
## 申购赎回

完整规则正文见 [规则单元 rule-subscription](../rules/rule-subscription.md)；摘要：申购按金额、赎回按份额，申请日净值计价、T+1 确认。

<a id="rule-trade"></a>
## 调仓交易

完整规则正文已切片为 3 个规则单元；本节只保留导航摘要，条件、理由、例外与决策来源见切片。

- 调仓是组合内部资产互换，基金腿恒有等额 CASH 腿；买入创建即扣款、卖出确认时建到账腿，跨天转移两腿非对称，cancelled 整组回退。
- 完整正文：[调仓核心](../rules/rule-trade.md)、[配对现金腿与生命周期](../rules/rule-trade-leg.md)、[交易列表读侧](../rules/rule-trade-read.md)。

<a id="rule-trade-leg"></a>
<a id="rule-trade-read"></a>

<a id="rule-event"></a>
## 份额变动事件

分红、拆合、送股、强制调整等外部事实只改变产品份额和现金，不改变组合份额或投资人份额。

通用事件模型（录入防重、分级与确认时才计算、输入校验、market 补全、持仓防线）正文已切片到 [规则单元 rule-event](../rules/rule-event.md)（#1061 Phase 2）。锚点 `rule-event` 保持在本文件，既有链接无需改写。

- 同组合/产品/市场/事件族/除息日/平台已有 pending/confirmed 父事件且未传 `allow_duplicate` → `DUPLICATE_SHARE_EVENT`；分红三类归一同一事件族，`cancelled` 不阻塞。
- 基金级事件确认时按平台拆子记录、平台级每个持仓平台各一条，均以 `event.market` 为边界；自动计算型事件 pending 时三项变动量为 NULL，不得当 0 展示。
- `forced_adjustment` 至少一项变动非空（`EMPTY_ADJUSTMENT`）；现金型产品拒份额变动；`market` 省略按产品唯一市场补全；确认/生成缺持仓行 → `POSITION_NOT_FOUND`。

<a id="rule-event-dividend"></a>
### 分红计算与免成本份额

再投资金额/份额折算、除息日净值解析（#744）、`div_cash` 正数门禁（#764）与无本金额事件成本摊薄（#673）正文已切片到 [规则单元 rule-event-dividend](../rules/rule-event-dividend.md)（#1061 Phase 2）。

- 再投资是唯一「金额 → 份额」事件：金额先量化到分、再折份额到 2 位；拆分/合并/送股仅「份额 × 比例」。
- 再投资净值恒取除息日、不向前回退，缺失 `MISSING_NAV`；两类分红拒绝 `div_cash <= 0`，NULL 刻意放行（允许先建事件后补金额）。
- 无本金额事件按成本基数守恒摊薄成本价（4 位），基数为 0 合法、不得折成 NULL。

<a id="rule-event-detect"></a>
### 分红自动检测

场外分红双源检测（#881）与场内扩展（#1066）的检测口自守、金额不可用跳过与待定事件口径（#771/#775）正文已切片到 [规则单元 rule-event-detect](../rules/rule-event-detect.md)（#1061 Phase 2）。

- 检测器不经服务层，须在检测口自守：`div_cash` 缺失/非正不建事件、按「产品 + 市场 + 除息日」去重留痕；非有限值在取数层归一为缺失。
- 场外无 explicit 方式配置时只建 `dividend_pending`、不猜现金/再投；explicit 配置按方式建带类型事件。场内（CN_EXCHANGE）仅 tushare 源，直接用带 `.SH`/`.SZ` 后缀的产品机器码取数，强制现金（不读配置）；akshare 场内与缺后缀代码按产品级跳过留痕、不建事件；源级取数异常记 `dividends_fetch_failed` 落任务日志、不建事件、不改任务状态。
- 存量脏行在 auto_confirm 跳过（`auto_confirm_skipped`）、保持 pending、零写入；等待补录不是失败。

<a id="rule-event-method"></a>
### 分红方式配置层

`dividend_method_config` 的生效区间、来源分级（default/explicit）、写入边界与检测器消费口径（#887）正文已切片到 [规则单元 rule-event-method](../rules/rule-event-method.md)（#1061 Phase 2）。

- 键为组合/产品/市场/平台 + `effective_from`，append-only；解析键是权益登记日，不是除息日或执行日。
- `default` 只作确认弹窗预选、检测器视同无配置；`explicit` 才供检测器自动建带类型事件；写侧市场恒 CN_OTC。
- 历史 explicit 行不可改不可删；今日/未来行可替换/删除；确认、快照闸门、重放一律不读配置。

<a id="rule-event-dates"></a>
### 事件日期与同日形态

日期约束、同日登记/除息（#743/#765/#766）、现金分红到账日（#522/#765）与历史兼容边界正文已切片到 [规则单元 rule-event-dates](../rules/rule-event-dates.md)（#1061 Phase 2）。

- 默认 `ex_date > entitlement_date` 且均为产品市场日历交易日；`ex_date` 须晚于最新快照日；平台级未全覆盖默认阻断 `PLATFORM_NOT_COVERED`。
- 同日形态：再投用 `share_confirm_date`（交易日、`> ex_date`），现金用 `cash_pay_date`（`>= ex_date`、允许非交易日；同日必填且严格晚于除息日）；同日 `dividend_pending` 由 #766 放行除息日快照并从 D+1 阻断。
- 同日形态的派生在途一旦进入快照即 `SNAPSHOT_DEPENDENCY`；历史 `cash_pay_date` 保持 NULL、不自动修复历史快照。

<a id="rule-portfolio"></a>
## 组合管理

完整规则见 [rule-portfolio](../rules/rule-portfolio.md)；本节仅保留导航摘要。

- 生命周期：创建为 draft，首次申购确认置 active；active 可 close 为 closed，closed 可 reactivate；close 仅对 active 开放（#820）。空壳（draft/closed 且依赖计数 0）可物理删除；active 拒绝，不软删不级联。
- `started_at`/`kind` 是跨服务边界（生效事实与类型闸门），细则进切片。

<a id="rule-ledger-portfolio"></a>
## 台账型组合（平台市值台账）

完整规则正文见 [规则单元 rule-ledger-portfolio](../rules/rule-ledger-portfolio.md)；摘要：独立台账表，与净值化账本隔离，收益 = 截至最后估值日的市值 − 净入金；绩效为 MWR 年化与累计原子链式 TWR，流水须配同平台同日市值，缺配对时收益链降级（#1086）。

<a id="rule-lifecycle"></a>
## 生命周期通用错误码

完整规则正文见 [规则单元 rule-lifecycle](../rules/rule-lifecycle.md)；摘要：交易/申赎/事件共用三态，confirmed 不可直接改删。

<a id="rule-auth"></a>
## 认证与代理凭证

完整规则正文见 [规则单元 rule-auth](../rules/rule-auth.md)。

## 错误码总表

后端错误码的「码名 ↔ 触发条件 ↔ HTTP 状态 ↔ 稳定符号锚点」穷尽清单已迁至 [错误码总表](error-codes.md)，由 `backend/tests/unit/test_error_codes_doc_sync.py` 继续守门。本节保留旧标题与链接锚点；业务规则的条件、理由和例外仍在本文件及对应规则切片，不在此复制码表。

<a id="rule-precision"></a>
## 量化产生点清单

完整规则正文已切片到 [规则单元 rule-precision](../rules/rule-precision.md)；本节只保留导航摘要，条件、理由、例外与决策来源随正文迁往切片。

- 份额与金额 2 位、净值/市值/成本价 4 位，统一 ROUND_HALF_UP、负数对称；量化只发生在产生点，读取/累加不量化，可用量闸门先量化再精确比较。
- 每个精度各有唯一 helper；不得绕过 helper 自行量化或另写 `0.01/0.0001` 标度，`.quantize()` 不得依赖缺省 HALF_EVEN；零值、`AMOUNT_MISMATCH` 等业务容差及其他非量化字面量不在此列。列标度不是收口点，写入路径须自行量化。

<a id="rule-trading-day"></a>
## 交易日

完整规则正文（交易日原则与现金分红例外、双市场日历、业务日定义、日历不足禁止回退、`days=0`、探测版 helper、日历不足兼容矩阵）已切片到 [规则单元 rule-trading-day](../rules/rule-trading-day.md)；本节只保留导航与不可省略的摘要，**条件、理由、例外与决策来源逐条随正文迁往切片，未删减**（#1061 Phase 2）。锚点 `rule-trading-day` 保持在本文件，既有链接无需改写。

- 交易操作原则上仅允许交易日，以 `trading_calendar.is_open` 为准；唯一新增例外为现金分红 `cash_pay_date`（#522，允许非交易日）。
- 份额变动事件日期按产品市场日历（HK_MUTUAL→HKEX，其余→SSE）；组合快照日序列与确认基数快照仍为 SSE。
- 日历不足一律抛错（`CALENDAR_NOT_SYNCED`），禁止回退或以自然日伪造；`days=0` 是 T+0 合法路径。
- 实现入口 [trading_utils.py](../../backend/app/services/trading_utils.py)；代表测试 [test_trading_day.py](../../backend/tests/integration/test_trading_day.py)。

## 易错陷阱

1. 更新可用现金走 `POST /positions/portfolio/{code}/cash-position` 写 `manual_market_value`（按日期绝对替换），**不直接改 `portfolio_position`**；**更新日 ≤ 最新快照日时直接 422 `SNAPSHOT_DEPENDENCY`**（新建/修改/撤销同一闸门），须先删除该日及之后的快照，不再有「写入后需重算」的形态；晚于最新快照日仅表示待生效，仍不保证必然生效（无当日 CASH 行 / 快照不连续等），见[现金账本](#rule-cash)（#645/#976）。
2. LOF 拆分为两条记录（场内/场外分别处理）。
3. 组合份额仅因申购赎回变化；分红再投资只影响成分基金份额。
4. 投资人不支持强制物理删除——份额需为 0 才能删。
5. 幂等性缓存（`idempotency_cache`）24 小时过期，批量调仓用 `Idempotency-Key`。
6. 分类信息只从 positions API 读侧派生（#128）：快照表无分类列，不要在写侧/快照链路重新引入 asset\_type 冗余；判断现金行用 `cash_amount IS NOT NULL`，不用产品类型字符串。产品维度标签改动走 product create/update（service 层矩阵校验），不直改 DB。
7. 传递依赖不写进 `backend/requirements.txt` 就等于没钉（#314，fastapi 的 starlette 曾长期浮动）；且 fastapi ≥0.141 改了 `app.routes` 结构，会让遍历路由的鉴权门禁（#256）静默空通过（#306）——升 fastapi/starlette 必须连带复核这道门禁是否还在真扫描。
8. 更新端点（PUT）语义是「不传 = 不动」，**显式传 null 一律 422 `INVALID_PARAM`**（通用收口 `services/null_guard.py::reject_explicit_nulls`，#573；#579 起全仓口径统一——投资人 / 产品 / 资产分类 / 申赎 / 调仓 / 份额事件六个服务与 `platforms` / `data_sources` / `portfolios` 三个路由均已接入，不再有「null = 未提供」端点）——清除型字段（申赎 `notes`、投资人 `phone`/`email`、分类 `description`、产品维度标签、平台 `platform_type`、组合 `description`/`display_config`、调仓 `notes`、份额事件可空数值/备注字段及 `cash_pay_date`）在各自调用点用 `allow` 显式声明放行，专用校验器字段（产品 `product_type` → `INVALID_PRODUCT_TYPE`、`confirm_days`/`nav_lag_days`、调仓 `cash_confirm_date` → #493 专用拒绝）保留各自错误码，故收口应排在专用校验之后（资产分类侧为「拒绝即零写入」刻意前置，会抢占 `INVALID_CLASSIFICATION` / `DIMENSION_RULE_CONFLICT`；调仓侧排在状态守卫之后、份额事件侧排在 confirmed 阻断之后，专用状态码优先）。新增更新字段时不要放行 null：可空列会落 NULL，响应模型字段不接受 None 时该行此后 GET 恒 500（不可自愈）；`dimension_rules` 这类全量替换字段的 null 更会静默清空。
