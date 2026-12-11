# 业务规则、约束与边界

> 本文件是完整领域规则的唯一正文；[根指南](../../AGENTS.md) 只提供导航和摘要。错误码的「码名 ↔ 触发条件 ↔ HTTP 状态」穷尽清单见[错误码总表](#错误码总表)，由 `backend/tests/unit/test_error_codes_doc_sync.py` 守门。源码说明实现事实，本文说明业务意图、边界和理由；冲突处理遵循[文档规范](documentation.md#doc-ownership)。

<a id="rule-ledger"></a>
## 双层账本

InvestRing 是净值化记账系统：投资人按净值申购/赎回组合份额，组合内部再配置具体产品。**两层账本各记各的，由每日组合净值唯一连接**：

```text
投资人层：investor_holding（份额 / 成本价 / 市值）
    ↕ 只由申购、赎回驱动组合份额变化
枢纽：portfolio_value_snapshot（unit_price = total_value / total_shares）
    ↕ 资产构成和市值由调仓、份额事件、手动更新可用现金驱动
资产层：portfolio_position（净值型持仓 + 现金 + 在途）
```

只动资产层的调仓、份额事件、现金更新不改组合份额，可能改净值；**申赎同时动两层**：按净值改组合份额，经配对 CASH 腿改资产层现金，但不改净值。**净值只在快照生成时定义**：没有当日快照就没有当日净值，依赖净值的操作须先有快照；快照日及之前的事实不可再改，须先删快照重算。

核心实体：组合是每日净值化记账主体（初始净值 1.0000、初始份额 0）；投资人持有组合份额，申赎是资金进出组合的唯一通道；产品是组合内部资产，价格来自外部数据源或显式流水；平台是券商/基金销售渠道，持仓与现金按平台分账而组合净值不分平台；快照将每日持仓、市值净值和投资人份额定格，作为估值与可用量基线。

行为守门见 [test_trades_in_transit_lifecycle.py](../../backend/tests/integration/test_trades_in_transit_lifecycle.py) 的 `TestConservationWithFee`（含费调仓保持组合与投资人份额不变）及 [test_subscriptions_create.py](../../backend/tests/integration/test_subscriptions_create.py) 的 `TestUnconfirmSubscriptionSnapshotProtection`（申赎确认、回退、再确认与确认日单次入账）。

<a id="rule-investor"></a>
## 投资人与份额

- 份额记在 `investor_holding`，唯一约束 `(portfolio, investor, snapshot_date)`；**投资人份额不分平台**，平台只决定现金归属，确认后与投资人不再关联。
- 份额只因申赎变化；产品/平台维度的份额事件不并入投资人账本，分红再投资只改成分基金份额。
- 市值 = 份额 × 组合净值。投资人成本价 `investor_holding.cost_per_share` 首次取组合净值，后续为 `(old×cost + new×price)/(old + new)`；产品持仓的 `portfolio_position.cost_price` 是另一套口径，见[份额变动事件](#rule-event)。
- 可用份额必须实时计算（#277），不能只读快照冻结份额，见[可用量口径](#可用量口径)。份额为 0 才能删除投资人，不支持强制物理删除。
- `investor_holding.profit` 读作「持仓收益」（当前在手份额浮动盈亏，赎回时成本价不变、总成本随份额等比缩小，已落袋盈亏不含在内），与 #598「累计收益」（全历史净流量，投资人粒度见[累计收益](#rule-cumulative-profit)）两口径并列展示、列头用词不得互换；未计算（历史 NULL）显示 `--`。

<a id="rule-product"></a>
## 产品与市场

完整规则正文（产品主键与场内/场外表、数据源切换与批量换源、机器码/显示码、虚拟产品、五维分类与批量分类、列表行情与收益、停用语义）已切片到 [规则单元 rule-product](../rules/rule-product.md)；本节只保留导航与不可省略的摘要，**条件、理由、例外与决策来源随正文迁往切片；本批按源码/文档分工压缩实现事实，未改变业务判定**（#1061 Phase 2）。锚点 `rule-product` 保持在本文件，既有链接无需改写。

- `product` 主键 `(code, market)`；场内/场外分支由 market 驱动，`nav_lag_days` 独立、`confirm_days` 按 market + `is_qdii` 推导。
- 净值型产品可切换 tushare/akshare，换源前连通检测；港互认只 akshare；历史净值保留、快照不自动重算。
- `product.code` 为机器键，`display_code` 只读派生；虚拟产品不可交易/停用；五维分类正交，快照无分类列。
- 批量换源整批 fail-fast + 逐产品 checkpoint；批量分类整批事务，任一失败整批不改。
- 停用只挡新增调仓，存量交易/事件/快照/读路径不受影响。

<a id="rule-cash"></a>
## 平台与现金账本

现金按平台分账，变动必须显式记录，不从申赎/调仓隐式反推。

| 来源 | 记录 | 关联与生效 |
| --- | --- | --- |
| 申赎/调仓/转移 | trade 的 CASH 腿 | transfer_group 关联 |
| 现金分红等事件 | share_change_event | cash_change，按有效现金日（effective 日期）生效：现金分红取 cash_pay_date，NULL 回退 ex_date；其他事件仍取 ex_date |
| 手动更新 | manual_market_value | 按 (组合, 平台, 日期) 绝对替换当日可用现金（界面表述「以该金额作为该日可用现金」），不进 trade/event；同一键一天恒一条（`uq_manual_market_value`），同日再次提交是原地 UPDATE 并记 action=update 审计、不新增记录；高于当日交易/事件，作为后续增量基线；**更新日已写入快照（`value_date <= 最新快照日`）时禁止新建/修改/撤销**（`SNAPSHOT_DEPENDENCY`），须先删除该日及之后的快照；晚于最新快照日的更新待生效，生成当日快照后生效。写入时参照值只落审计 `new_value.reference_cash`（`computed_value` 已退役，见[现金账本](#rule-cash) #976） |

下表中 T 为下单日、C 为基金确认日、A 为现金到账日。

| 操作 | CASH 腿 | transfer_group |
| --- | --- | --- |
| 申购确认 | 1 条 buy，直接 confirmed | `sub_{subscription.id}` |
| 赎回确认 | 1 条 sell，直接 confirmed | `sub_{subscription.id}` |
| 基金买入 | 创建即 CASH sell confirmed，现金日 T；基金腿 pending | `rebal_{uuid}` |
| 基金卖出 | 创建时无 CASH 腿；确认时 CASH buy confirmed，trade_date=C、confirm_date=A | `rebal_{uuid}` |
| 跨平台转移 | CASH sell + CASH buy | `{uuid}` |

- **CASH 腿日期不变量**（#493）：任一 CASH 腿恒有 `trade_date <= confirm_date`（读侧可依赖的**数据不变量**；两日期同日或正常顺序偏离均为合法形态）。该不变量由申赎确认、调仓配对腿、跨平台转移**三处独立写入方**分别成立，**并无共用闸门**——调整日期校验规则须逐一排查三处（调仓侧闸门自身还有两处实现，见[调仓](#rule-trade)）。
- **可用现金实时计算**：快照基线 + 增量；无快照则基线为 0、全量流水各计一次（#515）。流出 sell 的资金承诺锚定下单日 trade_date（pending/confirmed 均计）；流入 buy 须 confirmed 且 confirm_date ≤ T 才计。pending 卖出不增加可用现金，不足时须先卖后买两步操作（#70/#78）。自身扣款加回见[可用量口径](#可用量口径)。
- **CASH 腿来源受限**：仅申赎、基金调仓配对、跨平台转移三条路径生成，均预置 transfer_group；该列 NOT NULL，REST 禁止直接创建 CASH 交易。
- **现金更新的金额闸门、快照闸门与参照值**（#644/#645/#976）：手动更新只接受有限十进制数且 `0 <= 金额 <= 99,999,999,999.9999`（`manual_market_value.market_value` 列 Numeric(15,4) 容量：precision 是**总**位数，减 4 位小数后整数位只有 11 位；**0 合法 = 清空当日现金**，符号闸门不套用现金转移的「必须 > 0」），负值、`NaN`/`Infinity` 等非有限数或超上限拒绝 `INVALID_AMOUNT`，原值与量化后两道校验。**可接受的最大值按分为 `99,999,999,999.99`**：原值恰好等于列容量时，量化到 2 位（`quantize_amount` 的 ROUND_HALF_UP）会进位成 `100,000,000,000.00` 超界并被第二道拒绝，故按契约字面填 `99,999,999,999.9999` 是一定被拒的，两道闸门的拒绝文案分别点名「原值超容量」与「量化到分后超容量」。上限与前端 `CashMarketValueUpdateDialog` 的 MAX_CASH_AMOUNT 常量闸门同口径，改任一侧须同步另一侧；后端侧的容量本身由列类型派生的用例钉住，不靠字面量互指（前端只做体验层宽松闸门，「量化后是否超界」不由它复算）。写入/撤销都先过快照闸门（#976）：`value_date <= 最新快照日`（更新已写入快照）时拒绝 `SNAPSHOT_DEPENDENCY`（422，`details.from_date`/`snapshot_count`），要求先在快照管理删除该日及之后的快照；闸门在写前校验、校验失败零写入，写入与撤销两个入口共用 `position_service._assert_cash_override_writable` 单一实现。响应字段 `requires_snapshot_regen` 仅为兼容保留，受闸门约束后恒为 false。**未写入快照的更新只是「待生效」，不是「已生效」**：更新值由生成侧贴在该平台当日已有的 CASH 持仓行上（`snapshot_service` 只对 `cash_amount` 非 NULL 的现金行打补丁），无现金行时不会生效；更新日与最新快照日之间还必须能按[快照规则](#rule-snapshot)逐交易日连续生成，否则生成侧报 `SNAPSHOT_NOT_CONTINUOUS`；零快照且目标日前已有 confirmed 申赎或交易时报 `SNAPSHOT_REQUIRES_RECALCULATE`（见[零快照守卫](#rule-snapshot)）。**参照值（更新前）不落库**——`computed_value` 列已随迁移 0030 退役：`GET /api/positions/portfolio/{code}/cash-position/reference?platform_code=&value_date=` 现算「假设该 (组合, 平台, 日期) 的更新不存在」的可用现金，基线取严格早于 `value_date` 的最新快照日（标量 `calculate_available_cash(exclude_override_on=…)` 与批量 `calculate_available_cash_batch(exclude_override_on_key_date=True)` 同口径）；补录 ≤ D 的流水后该值会变化，属预期。响应字段 `platform_code/value_date/available/is_trading_day/baseline_snapshot_date/latest_snapshot_date/snapshot_covered/has_override/override_value/blocked_reason`；非交易日仍返回数值，`blocked_reason` 优先级 `non_trading_day > snapshot_covered`。提交时的参照值只进入审计 `new_value.reference_cash`，供更新记录详情回溯。
- **事件现金生效**（#522）：只计 confirmed 平台级事件的 `cash_change`（不重复计基金级父记录），按表中有效现金日入 CASH。快照独立消费 `(前快照日, D]` 内的事件现金，不得复用按 `ex_date` 选出的份额事件窗口；可用现金增量的上下界及全量现金审计同取有效现金日。`as_of_date=None` 仍不设上限，无快照基线仍为 0，各笔流水只计一次。
- **买卖在途资金**（#93，#493 起为单腿确认口径）：买入在途为 CASH sell 已 confirmed 且现金日 ≤ D、基金买入腿尚未在 D 生效（pending 或确认日 C > D）；卖出在途为基金 sell 已 confirmed 且 C ≤ D、CASH buy 尚未生效（pending 或到账日 A > D）。两腿均 confirmed 的跨期窗口与跨天现金转移规则保留；配对方向显式限定、cancelled 腿一律排除，金额按现金腿平台归属。两类在途每日独立计算、不继承前日，cash_amount 恒正，计入市值但不计入可用现金。
- **分红在途与再投资应收**（#522，#743 扩展，#765 统一到 pending）：平台级现金分红在 `ex_date <= D < cash_pay_date` 时按事件平台归入 `product_code="IN_TRANSIT_DIVIDEND"`；与买卖在途共用每日绝对计算口径，不从前日余额递增或继承。计入组合市值及在途合计，不入 CASH、不计可用现金；到账日不再在途，现金窗口仅消费一次。NULL 到账日（回退 `ex_date`）的 `cash_dividend` 没有在途区间、由 pending 闸门自除息日阻断（见[份额变动事件](#rule-event)）；**例外**：#766 的同日 `dividend_pending`（`ex_date == entitlement_date`、方式未定故无 `cash_pay_date`）自除息日起按 `ex_date <= D` 的无上界窗口派生在途，除息日快照由闸门特判放行，确认切换为现金/再投后退出该窗口（详见[份额变动事件](#rule-event)的 #766 条）。计算不依赖 D 日仍持有基金，除息后清仓不能丢掉待到账分红。**#765 起 pending 与 confirmed 都计**（原仅 confirmed）：confirmed 用落库 `cash_change`，pending 按「权益登记日基数份额 × `div_cash`」现算（`reinvest_receivable.list_cash_dividend_in_transit`，与再投资应收共用基数取法、同日形态优先内存 `live_positions`）——两者公式同源（确认写库的 `cash_change` 就是 `quantize_amount(基数 × div_cash)`），故 pending → confirmed 的确认时点不改变任何已生成快照的数值，快照重建与级联回退天然幂等。正因 pending 现金分红会影响已生成快照，其改/取消/删除守卫见[份额变动事件](#rule-event)；闸门判键改按 `cash_effective_date`（到账日），除息日到账前放行快照生成、由本条派生在途补足市值。该在途方向（`product_code="IN_TRANSIT_DIVIDEND"`）的含义自 #743 起由「现金分红在途」扩为「现金分红在途 + 再投资应收」，同一 `(平台, dividend)` 方向累加、**不新增虚拟产品**：设了 `share_confirm_date` 的 `reinvest_dividend` 事件在 `ex_date <= D < share_confirm_date` 时，把应收金额 `quantize_amount(基数份额 × div_cash)`（与确认折算份额所用金额同一口径）并入该方向。应收是**派生值、不落库**——每日由事件与权益登记日基数现算，pending 与 confirmed 都计（pending 事件因此会影响已生成快照，改/取消/删除守卫见[份额变动事件](#rule-event)），故快照重建与级联回退天然幂等、无需 `requires_snapshot_regen`；计市值/在途合计、不进 CASH、不计可用现金；份额确认日起份额已入账、应收窗口自然关闭，不产生现金到账。份额 <= 0 计 0、金额 **<= 0** 跳过（`0` 与负值同判据；负值只可能来自绕过服务层的存量脏行，见[份额变动事件](#rule-event)的 #771 条——派生应收与读侧收益加回**两端必须同判据**，只少一端会在窗口内凭空造出收益，且读侧只读不得为脏行抛错阻断快照）。
- **收益日期与现金日期分开**（#522）：基金分红收益仍按 `ex_date` 加回，现金日收益/累计收益的现金流基数按有效现金日纳入；到账只是分红在途转 CASH，不再确认分红收益，基金与现金不得双计。周末/节假日到账由下一交易日快照的 `(前快照日, D]` 窗口消费，现金收益基数使用同一窗口，不能只取 D 当日而制造虚假现金收益。**pending 窗口的读侧加回**（#837）：confirmed 事件现金腿只在确认后接管，pending 期（含同日 `dividend_pending` 与带 `cash_pay_date` 的 pending `cash_dividend`）由 `reinvest_receivable.aggregate_cash_dividend_flows` 把同一金额（基数 × `div_cash`，与确认写库 `cash_change` 同源）成对加回产品维度日/持有/累计收益——`+R@ex_date` 恒产出，带 `cash_pay_date` 再产出 `−R@到账日`（镜像在途窗口退出；同日 pending 无 pay 日只 `+R`）；只取 pending，确认后退出并由 confirmed 现金腿/再投资应收同额接管，确认前后同一快照日读数不跳变；只进产品维度、不进现金腿（pending 期现金未到账）。金额 <= 0 跳过（#771 同判据，与在途侧两端同消失）。
- **快照现金行**按 `cash_amount IS NOT NULL` 判定（CHECK 保证与 shares 恰有其一），不看产品类型字符串，CASH 与在途均适用。**交易 CASH 腿**则按 `product_code == "CASH"` 判定；不能将两种数据对象的判据混用。现金腿自身**无份额、无净值语义**（`shares` 恒 NULL、`price` 恒为记账单位 1、`fee` 恒 0，`amount = actual_amount` = 真正进出账户的现金）：读侧不得把它渲成「份额 @ 净值」形态（`1.0000` 会伪装成净值型产品），现金行的来源与去处按[调仓](#rule-trade)的配对腿读侧口径取。
- **现金流水读侧口径**（#725，端点 `GET /api/portfolios/{code}/cash-flows` 复数）：一行 = 某平台现金账本的一笔变动，四类来源合并——CASH 腿（申赎 / 调仓配对 / 平台间转移，转移按腿拆两行）、平台级现金事件、手动更新可用现金。基金级父事件不出行（否则与其平台级子记录双计，与可用现金同判据）；cancelled 腿排除（回退不是流水）；`platform_code IS NULL` 的 CASH 腿排除（现金按平台分账，无归属的行既算不出平台日终余额也归不进构成弹窗任一行）。**与既有 `/{code}/cash-flow`（单数，申赎汇总）并存、口径不同**，禁止混用或以「统一命名」为由改名旧端点（破坏性变更）。`flow_type` 筛选值域固定 7 类（`rebal_buy` / `rebal_sell` / `sub_buy` / `redeem` / `dividend` / `transfer` / `revalue`），现金调整（`forced_adjustment` 事件）归 `dividend` 值域、标签按 `event_type` 区分（现金分红 / 现金调整），**不为一类事件另立筛选档**。
- **流水的现金日 = 余额锚点日**（#725，#948 批量读侧）：卖出腿锚 `trade_date`、买入腿锚 `confirm_date`、事件锚有效现金日、更新锚 `value_date`——与可用现金的时点口径逐字同源，因此「平台日终余额」列**必须逐键等于标量 `calculate_available_cash(as_of=现金日, 该平台)`**。现金流水页可用同口径的 `calculate_available_cash_batch` 对去重后的 `(平台, 现金日)` 键批量计算，但批量实现不得逐键调用标量函数，且测试必须用标量结果作 oracle 逐键核对；不得另立第二套业务口径，否则详情弹窗的对账块不可能闭合。**对账式是组级而非单笔级**：前日日终 + 同日同平台**全部已生效流量** = 日终；重估日以覆盖值替换该式（覆盖是绝对值，不参与求和）。「前日 + 本笔 = 日终」只在当日该平台恰好一笔、且非重估日时成立，不得写成通用口径。前一交易日按现金日期去重后一次解析（日历覆盖不足返回空值，不让只读列表因区间贴近日历起点整体失败）。方向按**账本口径**：申购的 CASH buy 腿 = 流入（投资人注资入账）、赎回的 CASH sell 腿 = 流出；按「申购 = 扣款」的基金视角反向标注会与余额列不闭合。金额 4 位原值直出、读侧不量化（量化职责见[量化产生点清单](#量化产生点清单)），展示格式由前端承担。
- **流水的已生效 / 在途是派生两值**（`settled` / `in_transit`），不透出 raw `trade.status`：confirmed 且锚点日 ≤ 今天为已生效，否则在途（confirmed + 未来到账日在余额语义上仍是在途）。该口径**不等于**快照的 `IN_TRANSIT_*` 虚拟产品口径：后者买入侧含「现金已扣、基金腿未生效」，而那笔 CASH sell 腿在本视图里是已生效行；两套判据不得互换。更新行金额是**绝对值不是增量**：两级流入/流出都排除、也不进在途（未生效的重估是「覆盖还没被快照吸收」而不是钱在路上），由 `is_override` 标记供前端打断余额链。**更新行的 `settled` 判据与流量行不同**：取「已写入快照」（`value_date ≤ 今天` 且 `≤ 最新快照日`），未写入时行状态标「待生效」+ note「该日尚无快照，生成当日快照后生效」；`status=in_transit` 会选中它（尚未生效），但它对 `overview.in_transit` 的金额贡献恒为 0——存量卡与筛选档在更新行上刻意不同源，不得据其一推另一。**更新行操作矩阵**（#976）：响应字段 `baked` 只在更新行有值。`baked=false` 时前端给「修改」（同键 upsert：打开更新弹窗并预填平台/日期/当前值，保存后仍是一条记录）与「撤销」（`action.kind=revoke`，二次确认后硬删除 + action=delete 审计，不可恢复）；`baked=true` 时只给「详情」（只读 `CashOverrideDetailDialog`，后端下发 `action.kind=detail`）。已写入快照的更新日三个写动作都被服务端 422 拒绝，故前端不得渲染修改/撤销。副标题「当日可用现金（更新前） {pre}」由批量 `exclude_override_on_key_date=True` 现算，不是写入时快照值。
- **流入/流出的两级排除与构成对账**（#725，#948 按需读侧）：组合级不含平台间转移两腿（内部搬运，不改组合现金总额），平台级含该平台的转移腿；两级都不含手动更新行、不含在途行。按平台构成弹窗的行值 = 筛该平台时的四卡、合计 = 组合口径，故**行和与合计之差 = 区间内已生效的转移腿净额**（转出计、在途转入不计），该差必须显式命名，不得静默不平。流量卡对**筛选后全集**聚合（不是当页），存量卡（可用现金 / 在途）只随平台筛选切 scope、不随区间/类型/状态变化；「当日另有 N 笔」的 N 由后端按「解除类型筛选、保留区间/平台/状态」的同 `(平台, 现金日)` 组给出，前端不得按当页自行推断（类型筛选态下在屏行看不见被隐藏的同类行）。端点 `include_breakdown` 默认 `true` 以保持旧调用方契约；传 `false` 时字段仍存在但为 `null`，服务跳过构成专用计算。构成 `rows` 由后端按可用现金降序、同值按平台代码升序排列（#976），前端只消费不重排、合计行恒置最后。现金流水页主列表与同日钻取固定传 `false`，仅构成弹窗打开时按区间/状态/类型独立请求完整构成；写操作失效缓存必须同时覆盖列表、构成与同日查询。
- **流水的方向标签由后端给出**（#725）：`flow_type_label` 是读侧唯一的方向文案来源，前端一律消费、**不按 `flow_type` 或申赎类型自行重算方向**（设计 mockup 上的申赎方向标注是错的，不作基线）；页面视觉形态（rowSpan 合并段、金额三档、口径注记分色）见[视觉规范](../design/visual-spec.md) §8 与 §12。**端点与页面是单向消费关系**：现金流水页消费 `/cash-flows`，故撤端点前必须先撤页面（#726 端点、#727 页面），端点不可在页面仍在时单独撤。
- 市值 = Σ(场内份额 × 收盘价) + Σ(场外份额 × 净值) + Σ(现金行 cash_amount)；净值 `unit_price = total_value / total_shares`（4 位），在途合计另记 `portfolio_value_snapshot.in_transit_total`。

<a id="rule-snapshot"></a>
## 快照

完整规则正文（前提、生成前/后到期补确认、连续原则、增量累加、严格取价、缺价唯一形态、删除必级联、重算单一事务、零快照守卫、并发有界重试）已切片到 [规则单元 rule-snapshot](../rules/rule-snapshot.md)；本节只保留导航与不可省略的摘要，**条件、理由、例外与决策来源逐条随正文迁往切片，未删减**（#1061 Phase 2 快照域试点）。锚点 `rule-snapshot` 保持在本文件，既有链接无需改写。

- 三表只增不改（ORM before_update/before_delete 兜底，内部删除走 bulk delete），每日汇总、保留完整历史，生成顺序固定：`portfolio_position` → `portfolio_value_snapshot` → `investor_holding`。
- **严格交易日连续**：从最新快照日的下一交易日起连续生成，失败即停、不能跳日；**严格取价**：只由产品 `nav_lag_days` 决定取价日，缺指定日行情必须报 `MISSING_NAV`、不得回退。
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

独立读侧计算（#598，`cumulative_profit_service.compute_cumulative_profits`），与持仓列表旧 `profit_loss` 并存、不替换；经 #595 组合详情页聚合端点（`GET /positions/portfolio/{code}/holdings/by-product|by-platform`）与 #694 投资人列表端点（`GET /api/portfolios/{code}/investors` 的 `cumulative_profit` 字段，同 #672 降级/404 语义）接入；两端点降级/404 语义一致但**缺省日期来源不同**——投资人端点缺省取 `investor_holding` 最新快照日（非聚合端点的 `portfolio_position` max）。**服务函数**只接受显式快照日（该日无组合市值快照报 `NOT_FOUND`；confirmed 交易缺 `actual_amount`、confirmed 申赎缺 `amount` 报 `INVALID_AMOUNT`——属存量数据不完整，见[错误码总表](#错误码总表)），固定批量查询、只读不 commit。**聚合端点**的 `snapshot_date` 为可选查询参数（#672，偏离 #598 原措辞、已回填）：不传 = 最新**持仓**快照日（`portfolio_position` max，与 `get_latest_snapshot_date` 的市值快照日不是同一个日期），该日无组合市值快照时响应字段降级为 None（前端按可空占位渲染）；显式传入则严格校验、不降级，该日无持仓快照或无组合市值快照均报 `NOT_FOUND`（消息含组合代码与日期）。

- **基金（平台-产品键）**＝ D 日市值 ＋ confirmed 基金卖出腿实际到手（`actual_amount`）－ confirmed 基金买入腿含费支出 ＋ confirmed 平台/子记录事件现金净额（按 `ex_date` 应计）。强制调整的份额增减由市值体现，**不虚构本金投入抵消**；再投资/拆分/合并不另计外部投入、不重复分红。**再投资应收保证窗口内收益连续（#743）**：基金市值在除息日因净值除权下跌 R、在份额确认日因份额到账回升 R，`ex_date <= D < share_confirm_date` 时把应收金额加回基金键收益（CASH 侧不动——再投资无现金腿）；持仓读侧的成对流水（`+R`@除息日、`−R`@份额确认日）只并入事件收益行、**不进事件现金流**，计入现金流会凭空抬高 CASH 累计收益。**pending 现金分红同口径（#837）**：pending 期把 R 按成对流水加回基金键（`+R@ex_date`、`−R@cash_pay_date`），本服务的 `profit_flows` 无日期维度，**必须按 leg 日期 ≤ D 逐条过滤**——未来的 `−R@pay` 不得提前抵消 `+R`；confirmed 后由事件现金腿同额接管、不双计，CASH 侧不动。
- **CASH**＝ D 日现金 － confirmed CASH 腿净流入 － 基金事件**已到账**现金（有效现金日 ≤ D，#522）；CASH 自身强制现金调整与手动更新差额留在现金损益、不伪装成本金；转移与买卖回款不再赚一次收益，基金与 CASH 不双计。在途（含分红在途）不产生独立收益。
- **归属与边界**：收益归基金腿所在平台，不随现金到账平台搬迁；交易按 `confirm_date ≤ D`、pending/cancelled 与未来流水不入历史结果。历史键取「流水键 ∪ D 日持仓键」：清仓产品市值为零但保留累计收益，平台合计含该平台清仓历史，绝不回查旧快照复活持仓行；结果不受列表分页/筛选截断。
- **三粒度严格相加**：平台-产品 →（产品, market）与平台两级汇总直接加总基础键的四位数值，不在汇总层另行舍入；量化只走统一入口（见[数值口径](#rule-precision)）。
- **投资人（第四粒度，#694 方案 A）**＝ D 日 `investor_holding.market_value`（清仓者当日无行、市值为零）＋ Σconfirmed 赎回 `amount` − Σconfirmed 申购 `amount`（`confirm_date ≤ D`，pending/cancelled 不入历史结果）；键集合 = 当日持仓键 ∪ confirmed 流水键，清仓投资人不因份额归零而消失。**归属边界**：分红/强制调整的现金腿不归属到投资人（`share_change_event` 无 `investor_code` 列），手动更新差额留在现金损益。**与三粒度的相加关系（#694 实测定案，修正 issue 原推断）**：自洽业务闭环（含显式在途分红）下逐时点闭合——分红经组合净值隐含进投资人市值（`market_value = shares × unit_price`），产品侧由基金腿显式应计，两侧各含一次；不闭合只出现在两类降级形态，差额显式命名为「未归属到投资人的产品级收益」，属口径设计而非缺陷：① 有效现金日缺省回退 `ex_date` 而现金未到账（CASH 腿预扣、差额 = 分红腿，显式到账日后闭合）；② 历史 NULL 市值行投资人侧按 0 计。受控场景由 `test_cumulative_profits.py::TestInvestorGranularity` 钉住。

<a id="rule-subscription"></a>
## 申购赎回

* 申购输入**金额**（份额 = 金额 / 申请日净值）；赎回输入**份额**（金额 = 份额 × 申请日净值）。

* **定价时间线**：申请日 T 必须是交易日，且其确认日（T+1）必须晚于最新快照日——T 日快照已生成后仍允许补录 `apply_date == T` 的申赎（T 日真实下单、收盘后快照才生成的场景），按 T 日净值计价、T+1 确认生效；T 日收盘生成快照定净值，T+1 确认仍按 **T 日申请日净值**计价，不是确认日净值。创建期“确认日晚于最新快照”和确认期“申请日已有快照”是同一时间线的两端。

* **确认日恒为申请日的下一交易日（T+1）**，创建时即写入，与产品 `confirm_days` 无关（后者只作用于调仓）；pending 记录的 `confirm_date` 是预计确认日。确认生成一条 `sub_{id}` 配对 CASH 腿，平台决定现金归属，不改变投资人份额不分平台的口径。

* **首窗判定**（#179）：确认时申请日无快照**且**不存在 `confirm_date <= apply_date` 的 confirmed 申购（等价于申请日零持仓、净值结构性恒 1.0）→ 按 1.0000 计价，申购份额等于金额、无需行情，覆盖首日多平台及分笔申购；已有资金到账却无申请日快照 → `NAV_NOT_AVAILABLE`（禁止回退旧净值或当前净值）。

* **乱序补录**（#180）：确认日早于组合 `started_at` → `CONFIRM_BEFORE_STARTED`（等于放行，以支持同日多平台申购）；乱序单 auto\_confirm 记 `auto_confirm_failed`，需手动按序处理。

* **创建期日期闸门**（#495）：记账不变量是确认日必须晚于最新快照日（`DATE_BEFORE_SNAPSHOT`）——快照增量窗口按 `confirm_date` 过滤，申请日更早的申赎其确认日必然落入已冻结区间、会静默漏记；`apply_date` == 最新快照日当天放行（恒 T+1 下两者等价，取对准真实不变量的表述）。调仓、现金转移、份额事件的同源闸门不在本次放宽范围，见各自章节。

* 申赎必填 `platform_code`（现金归属平台）；申请日快照要求按上述首窗判据处理，不以“是否第一笔申购”代替。

* **录入防重（#994 Phase A）**：同组合/投资人/平台/类型/申请日，且申购金额或赎回份额（均量化到 2 位）相同的 `pending`/`confirmed` 申赎，未传 `allow_duplicate` 报 `DUPLICATE_SUBSCRIPTION`（422，`details.existing_id` 指向已有记录）；`cancelled` 不阻塞重新录入。申购只比金额、赎回只比份额，两者不互相碰撞；并发竞态留给 Phase B（#997）的 `dedupe_key` 唯一索引。校验顺序沿用既有流程、查重在可用份额校验之后，故全额/接近全额赎回的同键重试可能先报 `INSUFFICIENT_SHARES` 而非重复错误，`allow_duplicate` 也不放宽真实可用份额上限。

<a id="rule-trade"></a>
## 调仓交易

调仓是组合内部资产互换，不改组合份额、可能改净值。每条基金腿最终都有等额 CASH 腿，金额恒等基金腿 actual_amount；#493 起状态与生效日可以不同，卖出确认前只有基金腿是刻意的半成品组，不是数据缺失。

* **跨平台现金转移**复用 trade 表：当天完成时 sell/buy 两腿直接 confirmed、confirm_date=transfer_date；跨天时转出腿当日 confirmed，转入腿 pending 且 confirm_date=下一交易日。非对称状态保证转出当日净值不因在途虚跌；在途不计入目标平台可用现金。读侧 `cross_day` 派生（#787）按「buy 腿确认日 > 转移日」判定，与腿状态解耦——已取消的当天转移两腿 confirm_date=transfer_date，不再被误标「跨天到账」。**撤销**（#788）：走专用 `POST /{portfolio_code}/cash-transfer/{transfer_group}/cancel`（admin），两腿逻辑置 cancelled 保留行 + 审计；已取消组幂等拒绝（`TRANSFER_ALREADY_CANCELLED`），两腿状态混合保守拒绝（`INVALID_STATUS`），组级快照保护（`SNAPSHOT_DEPENDENCY`）与「买入腿 confirmed 时转入平台可用现金不足则 `INSUFFICIENT_CASH` 阻断」照旧生效。
* **调仓不参与 auto_confirm**（#493 决策 6 / #471）：自动任务、追平和重算均不确认调仓基金腿，跨天转移自动确认排除 rebal_ 组；到期 pending 调仓阻断快照，须人工确认。申赎、事件和跨天现金转移的自动确认不变。

* 金额：买入 `amount = actual_amount − fee`、`shares = amount/price`；卖出 `amount = actual_amount + fee`。**卖出金额为纯派生量**（#190）：有价格时 `amount = quantize(shares × price)`、`actual_amount = amount − fee`；创建时显式传入的 amount/actual\_amount（两参同义、`actual_amount` 优先）仅作一致性校验（差值超 0.01 报 `AMOUNT_MISMATCH`），落库恒用推导值——金额即 shares/price/fee 的「校验和」，用于对账；无价格（场外未传价）时创建期占位，确认按 T 日净值重算。

* **PUT 直改与创建同口径**（#182）：编辑 pending 交易时 buy 的 amount/actual\_amount 视为含费现金支出（`actual_amount` 优先），service 层联动重算净额列并镜像 CASH 腿；buy 的 `shares` 同为纯派生量（#565）：price/amount/fee 任一变动即按**终值** `(actual\_amount − fee) / price` 重算，显式传 `shares` 时以输入为准，无价格（场外未传价）占位 0 待确认按净值自愈；sell 有价格时与创建同口径（#190）：按新 shares/price/fee 重推导、显式金额仅作对账（场内超差拒绝、场外静默），无价格占位单仍输入为准；改金额/份额/日期实时校验可用量（加回自身 pending 旧值）、非交易日直接拒绝不静默滚交易日、自然键防重排除自身（无 `allow_duplicate`）；CASH 腿仅 notes 放行；校验全部通过前零写入。

* **确认的计划与写入分离**（#493）：`compute_confirm_plan`（NAV/份额/金额 + 现金腿计划）供 confirm 与 preview 共用，**纯只读**；confirm 在全部校验通过后才 setattr，配对腿校正的前置校验也在 setattr 之前（拒绝即零写入）。preview 不构腿、不改 ORM、不写审计，`sync_nav` 只属于 confirm。

* **跨平台现金腿**（#91，#493 起按方向分时机）：基金买可传 `cash_platform_code`（= 扣款平台，缺省同基金腿），免去前置平台间转移；基金卖**创建时不接受到账信息**，到账平台与到账日一律在 **confirm/preview** 传 `cash_platform_code` / `cash_confirm_date`（缺省 = 基金腿平台 / 本次有效确认日 C），创建期传入报 `CASH_PLATFORM_NOT_ALLOWED` / `CASH_CONFIRM_DATE_NOT_ALLOWED`。买入的扣款日固定为下单日 T（`cash_confirm_date` 只接受等于 T），确认期不允许借机改扣款平台/日期。

* **买入创建即扣款**（#493）：创建买入时配对 CASH sell 腿直接 `confirmed`、`trade_date = confirm_date = T`（基金腿仍 pending）——D 日快照不再被 pending 校验阻断，现金当日实扣并等额记在途（IN\_TRANSIT\_BUY）。确认时**核验**该腿状态/金额：不一致且扣款日**未被快照消费**时校正到一致，已被消费则 `SNAPSHOT_DEPENDENCY` 拒绝（决策 5，不静默改写历史）。

* **卖出确认时建到账腿**（#493）：创建只建基金腿（组号照常分配，`rebal_` 前缀）；确认按本次**确认后净额**新建 CASH buy 腿（`status=confirmed`、`trade_date` = 基金确认日 C、`confirm_date` = 到账日 A，缺省 A=C）。C ≤ D < A 的快照记等额在途（IN\_TRANSIT\_SELL），A 日起转 CASH。

* **配对 CASH 腿的日期闸门**（#493）：买入扣款腿两个日期同为下单日 T；卖出到账腿 `trade_date = C`、`confirm_date = A`，且 **`A >= C`**、**`A` 须为交易日**（违反分别报 `INVALID_DATE_ORDER` / `NON_TRADING_DAY`；创建期则一律不接受到账信息）。**闸门有两处实现，改日期闸门须同改两处**：确认与预览共用 `resolve_cash_leg_plan`；PUT 修正 confirmed 卖出的到账日是同口径的**第二处实现**（`_update_confirmed_sell_arrival_date`：内联校验、不经 plan，参照日期与快照守卫亦不同）。跨家族的数据不变量「任一 CASH 腿恒有 `trade_date <= confirm_date`」见[现金账本](#rule-cash)。到账腿的日期形态决定读侧两口径何时重合：可用现金的流出按 `trade_date` 收口，而快照的现金增量与在途按 `confirm_date` 收口，只有 `trade_date == confirm_date` 时两者同时点（推理正文见 `position_service.py::calculate_available_cash` 的 docstring）。存量旧模型数据中可能存在不满足「买入扣款腿两日期同为 T」的残留行（基金确认日被传播进了扣款腿），盘点与处置结论见 [#493 切换 runbook](../runbooks/493-model-cutover.md) 的 #581 补盘记录。

* **整组生命周期口径**（#493）：cancelled 整组回退（含 CASH 腿）；删除基金腿级联删除 CASH 腿。unconfirm 买入组**保留 CASH 扣款腿 confirmed**（扣款既成事实，日期金额不动），卖出组删除 CASH 腿、回到未创建态，再确认沿用原组号重建。扣款生效锚定下单日 T，不向 CASH 腿传播基金 confirm_date。**组级快照保护**：组内任一腿确认日（缺省下单日）及之后已有快照 → 拒绝 update/cancel/delete/unconfirm（`SNAPSHOT_DEPENDENCY`，`details.from_date` 给出需删除的起始日）；改日期时**新值**一并纳入保护。调仓 CASH 腿只能由基金腿驱动，直接对其 confirm/unconfirm/cancel/delete 或用 PUT 改财务字段报 `CASH_TRADE_FORBIDDEN`（**notes 例外**）。

* **confirmed 卖出的到账日窄例外**（#493）：PUT 只额外开放 `cash_confirm_date`（只同步配对 CASH 腿的 `confirm_date`，不调用基金金额重算）；**不传即保持、显式 null 报 `INVALID_PARAM`、混入任何其他字段整体拒绝**（`CANNOT_MODIFY_CONFIRMED`）。pending 交易传 `cash_confirm_date` 同样 `INVALID_PARAM`。**notes-only 是非会计更新**：pending/confirmed 均可改，不重算金额、不镜像配对腿、不触发快照保护（cancelled 仍拒）。

* **可用现金时点口径**：pending 卖出不增加可用现金；买入按扣款平台校验可用现金（[现金账本](#rule-cash)），确认时不足同样拒绝（卖出确认对称校验份额；`skip_available_check` 仅限 auto\_confirm 路径）。现金转移按 `transfer_date` 验资、available-cash 接口按当天时点（#493，`calculate_available_cash(as_of_date=…)`）。

* **确认取价**：`confirm_date` 创建时即按 `product.confirm_days` 设定（`confirm` 可传参覆盖，补录用）；场内用成交价（录入时必填）、场外严格用 T 日净值（含 QDII；未同步则拒绝，禁止向前查找；可传 `sync_nav`/`--sync-nav` 在 MISSING\_NAV 时自动回填净值并重试一次，#90）。场外确认可选传入价格，仅与 T 日净值做一致性校验（不一致 `PRICE_NAV_MISMATCH`），不覆盖净值。快照估值侧与此正交：按产品 `nav_lag_days` 取价（`0`=当日、`N`=前第 N 个交易日），详见[快照规则](#rule-snapshot)。**HK_MUTUAL 的下单日校验与确认间隔推算在 HKEX 日历上进行（#777）**：港股休市日基金暂停申赎且当日净值永不发布，下单直接拒 `NON_TRADING_DAY`；卖出到账日与现金腿日期仍按 SSE 校验（现金在内地平台清算），HK_MUTUAL 的确认日落入「SSE 休市、港股开市」日时，缺省到账日 = 确认日会被 SSE 校验拒绝，须显式传 SSE 交易日的到账日。

* 防重：同组合/产品/市场/平台/方向/交易日且金额（买）或份额（卖）相同的 pending/confirmed 交易，未传 `allow_duplicate` 报 `DUPLICATE_TRADE`（cancelled 不算）。

* 仅给 product\_code 且一码多市场（LOF）须显式指定 market（`MARKET_AMBIGUOUS`，`details.available_markets` 列可选项）；场内 trade 不可 cancel。

* `trade.transfer_group` NOT NULL；REST 直接创建 `product_code="CASH"` 的交易 → `CASH_TRADE_FORBIDDEN`。

* **配对腿的读侧口径**（#719）：**补信息，不补行**。交易列表给每行挂一个只读派生对象 `paired_leg` = 同 `(portfolio_code, transfer_group)` 内的**另一条腿**（方向不限：基金腿↔现金腿、跨平台转移的两条现金腿互指），界面据此在锚点行下合成配对子行。它是视图概念而非数据概念：`items` 行数、`total`、分页与排序键与不带该字段时逐字一致（排序键口径见下条），被筛选条件（产品/平台/状态/分页）挡掉的对手腿照样回填（整页一次批量查询，不随行数产生 N+1），因此「按产品筛选后看不见现金腿」不需要靠放宽筛选解决。三档恒为 `null`：`sub_` 申赎腿（对手方是 subscription 记录、不是 trade 行，界面保持指向申赎页而不补对手信息）、`transfer_group` 为空串的行（模型 NOT NULL，历史 NULL 已由迁移 `0003_trade_transfer_group_not_null` 回填为 `legacy_{id}`，正常写入路径不产生，读侧对空串仍按「凑不出恰好两腿」处理）、组内行数 ≠ 2 的异常组（**宁可不补也不猜**对手腿）。对手腿**已作为真实行出现在结果集内时以真实行为准**，同一组现金信息只出现一次。填充时机同 `product_name` / `display_code`：`GET /api/trades` 与单对象 `GET /api/trades/{id}` 产出（#789 起单对象与列表同形；单对象须携带 `portfolio_code` 做 `(id, portfolio_code)` 归属校验，跨组合与不存在的 id 同返 404，不泄露跨组合存在性），preview 恒 `null`。该字段不回写任何列，也不改变[生命周期](#rule-lifecycle)的现金腿写侧门控（直接对 `rebal_` 组 CASH 腿 confirm/unconfirm/cancel/delete 或 PUT 改财务字段仍 `CASH_TRADE_FORBIDDEN`，**notes 例外**）。与 #493 的平铺字段 `cash_platform_code` / `cash_confirm_date` 并存不互写：那两个只讲基金腿→现金腿这一个方向的平台与日期。

* **调仓列表的排序键**（2026-10-20，#734）：`组锚点日期 desc, transfer_group, id desc`，锚点 = 同 `(portfolio_code, transfer_group)` 内的 `max(trade_date)`，独占组（组内只有它自己）锚点即自身日期。卖出组两腿的 `trade_date` 天然分叉（基金腿 = 下单日 T、CASH 腿 = 基金确认日 C，见[现金账本](#rule-cash)的 CASH 腿日期表），按行自身日期分档会把同组两腿拆到不同页、界面上同一笔卖出以派生形态重复出现两次；锚点让同组共用一个日期档、**结果集内恒相邻**；#752 起分页按组边界切分，同组两腿进一步**恒同页**（见下条）。锚点取**全组** `max(trade_date)`、与筛选区间**解耦**：子查询刻意不下推 `trade_date_*`，故筛选下可见行可能不按自身 `trade_date` 单调（组内到账腿被 `trade_date_end` 挡掉时，该组仍按较晚锚点排序）；同一解耦也让产品/平台筛选与 Top-N 短列表（产品页/平台页「最近 5 条」、仪表盘取前 100 行）的**窗口成员**而非仅顺序发生变化——自身日期很旧、但所在组锚点较新的腿可能挤进窗口，顶掉一条较新的单腿行。该取舍由 `test_anchor_decoupled_from_date_filter` 钉住。
* **调仓列表的分页（按组切，不拆组）**（2026-10-22，#752）：分页单位仍是**行**（`page` / `page_size` 语义不变），但页边界不得落进组内——装满 `page_size` 行时若下一行是同组剩余腿，**整组一起带上**，下一页从该组之后开始，故页间不重叠、不漏行。两条可见后果：一页可能比 `page_size` **多出行**（上界 = `page_size + 组大小 - 1`，两腿组即 +1 行），末页可能**短于** `page_size`。该上界同样作用于 **Top-N 短列表**：产品页 / 平台页 / 平台产品页的「交易记录」卡都取 `page: 1, page_size: 5`，故最多渲染 **6 行**；调用点**刻意不截断**——截掉多出的那一行等于在界面上把同组两腿拆开，正是本条要消灭的形态（仪表盘那处 `page_size: 100` 只喂 `pendingTrades` 计数并 `slice(0, 3)`，行数上界不可见）；窗口**成员**的变化见上条 #734。`total` 保持**行数**语义（改成组数会让 `ir trade list --all` 的 `len(items) >= meta.total` 收尾条件静默少取行），组口径另以响应新增的 `total_groups` / `total_pages` 给出：总页数不再等于 `ceil(total / page_size)`，前端分页条与任何判页数的消费方一律用 `total_pages`；筛选后无匹配行（或 `page_size <= 0`）时 `total_pages` 为 **0** 而不是行口径「至少 1 页」，分页条在页数 `<= 1` 时本就不渲染，故无用户可见差异。`transfer_group` 为空串的行**各自独立成组**（singleton）——它们是「无对手腿」的退化形态（`paired_leg` 恒 null），若按 `(portfolio_code, transfer_group)` 聚成一个共享锚点的退化组，整批空组号行会被当成一块不可拆的行、页边界算术随之失真。同页契约成立后，`paired_leg`（#719）从「跨页拼一笔卖出」的必需兜底退为**筛选把对手腿挡在结果集外时**的防御层。守门：`test_trades_list.py::TestListGroupPagination` 与 `test_trade_group_paging.py`（页窗口首尾相接、恰好铺满 `[0, total)`）。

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
### 场外分红检测

场外分红双源检测（#881）的检测口自守、金额不可用跳过与待定事件口径（#771/#775）正文已切片到 [规则单元 rule-event-detect](../rules/rule-event-detect.md)（#1061 Phase 2）。

- 检测器不经服务层，须在检测口自守：`div_cash` 缺失/非正不建事件、按「产品 + 除息日」去重留痕；非有限值在取数层归一为缺失。
- 无 explicit 方式配置时只建 `dividend_pending`、不猜现金/再投；explicit 配置按方式建带类型事件。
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

* 创建为 draft，首次申购确认置 active；active 可 close 为 closed，closed 可 reactivate。**close 只对 active 开放**（#820）——draft 不经激活直接关闭会绕过生命周期，应走删除而不是 close。已关闭组合禁止申赎/调仓、允许查历史。
* **误建组合的清理**（#820，扩围口径由维护者 2026-11-05 定案）：只有「`status ∈ {draft, closed}` **且** 全部依赖表计数为 0」的空壳可由管理员物理删除（`DELETE /api/portfolios/{code}`，记审计）。两个条件缺一不可：撤销首笔确认会把 active 退回 draft 而申赎行仍在，只信 status 会删掉有历史账务的组合；closed 同理，注册后未清账的组合靠依赖计数拦下。active 一律拒绝，不提供「先 close 再删」之外的清理旁路（close 本身即正常生命周期动作）；不做软删除、不做级联删除，删除成功后同 code 可立即重建。
* **started_at** 为现存 confirmed 申购的最小 confirm_date（#180），代表到账事实、与激活轮次正交。确认时在 started_at 为空时写入（覆盖空组合 reactivate 后首购）；unconfirm 后重算最小值，close/reactivate 不修改。无 confirmed 申购且状态 active 时回退 draft，closed 不回退——关闭是用户意图，级联删快照只是数据修复。
* 组合自身无份额列，总份额只在每日 `portfolio_value_snapshot.total_shares`。
* **auto_snapshot_enabled**（#156）默认 False、opt-in，只约束自动任务，不影响手动生成/重算。**display_config**（#144/#915）保存持仓明细二级组合键的**维度子集**显式覆盖项：值为逗号分隔维度名（如 `{"ASSET_STOCK": "region,segment"}`），单值天然兼容为单元素子集；入库按固定全序 `region→style→size→segment` 归一（顺序无语义），仅存显式覆盖项，NULL=默认子集表（股票/债券 `region,segment`、商品 `segment`、现金空=平铺）。子集收窄为单维时分组结果与单维分组完全一致；组合键按 code 元组分组、按 name 以「·」拼接显示（两侧无空格），分隔符与全序是存量观感契约，变更须另立决策。读侧对历史脏值防御回退默认子集（不抛错）；**下游消费方不得沿用「value ∈ 该大类登记维度集合」的单值判据**——多值串须拆分后逐项校验（写侧 `validate_display_config` 已按子集校验）。**页面级临时切换（#915 B2）**：持仓明细「按产品」视图各大类分区头下的切换 chip 行可临时改该大类入选子集（单维快捷切换与多选直切子集为同一交互），经 URL `?sub=` 参数持久化（视图状态，与 `?view=` 先例同构），**不写回 display_config、不新增浏览器存储/个人偏好**；「默认」项 = 跟随组合配置/默认子集，取消最后一维同义（不支持强制平铺）；覆盖含规则未登记维时整条失效回退（与读侧脏值同语义）。
* **组合类型 kind**（#905）：`nav`=净值型（默认，存量回填）/ `ledger`=平台市值台账型。创建期指定、**创建后不可改**（update 白名单排除 + raw body 显式拒绝 `INVALID_PARAM`）；台账型必填 `owner_investor_code`（组合级归属投资人，非份额关系）、净值型禁填。台账型经 `POST /portfolios/{code}/activate` 手动激活（draft→active，绕开申购激活路径，`started_at` 写激活日）；其净值型专属写入口（申赎/调仓/现金转移/份额事件/快照生成/现金覆盖/分红配置）由单点闸门 `assert_nav_portfolio` 拒绝（`PORTFOLIO_KIND_NOT_ALLOWED`），且不进自动快照轮（`task_runner` 过滤 `kind=='nav'`）。台账型绩效按类型分流：PR1 维持返 empty，PR2 起提供区间收益与年化（XIRR），逐日序列指标返 None（P1=口径A）。台账市值/进出/收益的独立台账表与读侧口径见 #905 SPEC（PR2/PR3 落地）。
* 删除投资人的份额保护见[投资人与份额](#rule-investor)。

* 存在 pending 申赎或 pending trade 时关闭 → `PENDING_TRANSACTIONS_EXIST`；已关闭再关 → `PORTFOLIO_ALREADY_CLOSED`；对非 active（含 draft）关闭 → `PORTFOLIO_NOT_ACTIVE`（#820）；非 `closed` 调 reactivate → `PORTFOLIO_NOT_CLOSED`。
* 删除组合的状态闸门 → `PORTFOLIO_NOT_DELETABLE`（非 draft/closed，即 active，409）；依赖表仍有行 → `PORTFOLIO_HAS_DEPENDENT_DATA`（409，`details.dependencies` 给出表名与计数）（#820）。

* 持仓表禁止手动 CRUD（`POSITION_TABLE_PROTECTED`），现金修正走 `cash-position` 覆盖层（见下）。

<a id="rule-ledger-portfolio"></a>
## 台账型组合（平台市值台账）

台账型（`kind='ledger'`）组合用独立台账表记平台市值与本金进出，与净值化双层账本完全隔离（#905 PR2）。

- **两表**：`ledger_entry`（平台市值台账，每平台每日一行绝对市值，唯一键 `(portfolio_code, platform_code, value_date)`，`asset_kind ∈ {cash, non_cash}` 展示分类）；`ledger_flow`（本金进出流水，`direction ∈ {inflow, outflow}`，`amount>0`，同平台同日可多笔，无唯一约束）。两表可 update/delete（D5），每次写入经 `record_audit` 留痕（old/new），无 ORM 禁改 hook。
- **隔离（D1）**：`ledger_entry`/`ledger_flow` **不被** `calculate_available_cash`、`compute_cash_balance`、快照在途、`cash_flow_service` 消费——台账现金类记录不进可用现金/在途口径（守门 `test_ledger_cash_isolation`）。
- **写侧闸门**：仅 `kind='ledger'` 且 `active` 可写（draft 拒 `PORTFOLIO_NOT_ACTIVE` 并提示先激活，S3）；净值型调台账端点拒 `PORTFOLIO_KIND_NOT_ALLOWED`。市值 ≥0、金额闸门同 `manual_market_value`（`INVALID_AMOUNT`）；`value_date`/`flow_date` 允许任意自然日（D3，不校交易日）。
- **收益（D2）**：`ledger_profit_service.compute_ledger_totals`——当前市值 = Σ_platform（`value_date ≤ D` 最近一条市值，step-forward）；净入金 = Σ inflow − Σ outflow（`flow_date ≤ D`）；累计收益 = 当前市值 − 净入金。draft → None；active 无记录 → 0。净入金为负允许录入 + 告警（S4，不硬拒不静默）。读侧分流：`_derive_portfolio_totals`/`get_cash_flow` 台账型走台账口径，净值型逐字不变。
- **绩效（P1=口径A）**：`compute_ledger_performance` 只给 `mwr`（XIRR，复用 `performance_service._xirr`，inflow 负流/outflow 正流 + 期末市值正流，`when=flow_date`）与区间收益 `return_1m/3m/6m/ytd/1y/3y`（Modified Dietz：`R=(EMV−BMV−CF)/(BMV+Σw_i·CF_i)`，`w_i=(T−t_i)/T`，BMV/EMV step-forward）；`twr`、波动率、回撤、nav 类恒 None（台账无净值序列，不硬算），不新增 `data_sparse` 字段，披露沿用 `annualization_reliable`（holding_days<90→False）。区间起点无记录（BMV=0）或不足窗口 → None。窗口锚点与产品级、净值型同名窗口同源（#1078）：`1m/3m` = 30/90 自然日、`6m/1y/3y` = 日历月/年、`ytd` = 当年 1 月 1 日；锚点改用 30/90 自然日后（#1078 决策 B，此前台账型用 `relativedelta(months=1/3)`），首条记录落在两锚点之间的组合会在「有值」与「历史不足」之间变化，属口径修正而非回归。
- **列表与仪表盘聚合（R8，#905 PR3）**：`list_portfolios` 按 `kind` 分流——净值型 `total_value`/`total_profit` 与详情 `_derive_portfolio_totals` 同源（列表走 `_nav_list_aggregates` + `_nav_totals`，详情走 `_nav_totals_from_latest` → `_nav_totals`），`cumulative_return`/`investor_count` 沿用快照口径逐字不变；台账型走 `ledger_profit_service.compute_ledger_totals_batch`（固定 3 查询批量覆盖本页全部台账组合，非逐组合 N+1，与 `compute_ledger_totals` 同源），`cumulative_return=None`/`investor_count=0`。`list_portfolios` 的平均收益率仍只在净值型集合计算（台账无净值序列、收益率语义不同，不纳入平均以免无定义量，UI 标「不含台账型」）。缺失值显式定义：nav 无快照→None；台账 draft→None、active/closed 无记录→0（同详情）。`GET /api/dashboard/summary` 只读汇总 active 组合（draft/closed 除外）：总资产/总收益跨口径合并且 None 按 0；逐行 nav/ledger MWR 与既有绩效口径同源，台账 `cumulative_return=None`。聚合 XIRR 将全部 active 组合的外部现金流与各组合自身期末市值（nav 最新快照；ledger `business_today` step-forward）按日期并集后单次求解，不取逐组合平均、不用 CAGR；仅当所有有外部流的组合均有可用正期末值时并入期末值并求解，否则整体返回 `insufficient_flows` 且不求解，无外部流的空组合不阻塞；无解→`no_solution`，跨度<90→`short_history` 并保留诊断值。前端台账视图见 `frontend/src/components/shared/LedgerContent.tsx`（绩效口径A 渲染 `LedgerPerformance.tsx`，写入口按 isAdmin 隐藏 S8）；CLI `ir ledger` 命令组与 REST 同口径。

<a id="rule-lifecycle"></a>
## 生命周期通用错误码

交易、申赎、事件共用 pending / confirmed / cancelled：confirm 计算待定量并生成配对记录；unconfirm 回到 pending；cancel 仅允许 pending，confirmed 不可直接改删、须先 unconfirm。**唯一例外**（#788）：跨平台现金转移组经专用 `cancel_cash_transfer` 端点可撤销 confirmed 两腿——转错平台/金额填错/重复转移的正式撤销通道，逻辑取消（两腿置 cancelled、保留 trade 行、记审计）而非物理删除，组级快照保护与转入平台现金守卫（撤销后金额从转入平台可用现金减回，不足 `INSUFFICIENT_CASH` 阻断）照旧。

- **配对腿并非无条件同状态或同 trade_date**（#493）；调仓组级操作矩阵、日期与备注例外见[调仓规则](#rule-trade)。申赎 unconfirm 物理删除配对 CASH 腿。
- **净值稳定性**：申购、赎回、现金分红、份额拆分/合并不改变净值，调仓可能改变净值。
- **负现金两道防线**：unconfirm 不设前置现金守卫；消费点由赎回确认校验平台可用现金、快照生成拒绝负 CASH 余额（`NEGATIVE_CASH`）。

* 已 confirmed 的 trade/subscription 直接 PUT → `CANNOT_MODIFY_CONFIRMED`；直接 DELETE → `CANNOT_DELETE_CONFIRMED`（须先 unconfirm）。#493 的两个窄例外：**notes-only** 对 pending/confirmed 一律放行（非会计更新）；**confirmed 卖出**额外只开放 `cash_confirm_date`（见「调仓交易」节）。

* **三态状态门的通用拒绝码 `INVALID_STATUS`**（与上条是同一次 dispatch 的兄弟分支）：confirm 与确认预览要求 `pending`、cancel 要求 `pending`、unconfirm 要求 `confirmed`、PUT 拒绝 `cancelled`。**不对称点**：份额变动事件的 PUT 只拒 `confirmed`（`cancelled` 事件放行），与调仓/申赎不同。**确认预览的三条路径同码不同层**（#424）：申赎 preview 走子类 `InvalidStatusError`、调仓 preview 在 router 抛 `HTTPException`、事件 preview 由 service 抛同码 `BusinessError`（与事件 confirm 共用同一句常量消息）。逐站点触发条件见下文错误码总表。

* 场内 trade cancel → `CANNOT_CANCEL_EXCHANGE`。

* **快照保护**（#493 起为**组级**口径）：unconfirm/cancel/delete/update 时，**组内任一腿**的会计生效日（`confirm_date`，缺省 `trade_date`）及之后已有该组合快照 → `SNAPSHOT_DEPENDENCY`（`details.from_date` = 需删除的起始日）；申赎仍按自身确认日（事件按 `ex_date`）。#743 扩展：设了 `share_confirm_date` 的 pending 再投资事件，其派生应收一旦进入快照（`ex_date` ≤ 最新快照日），改（豁免判据为**实际变更的字段**：仅改 notes、或整对象重提交而值未变，均不影响派生应收）/取消/删除同样拒绝，处置形态与组级口径一致（先删快照）。**#765 同款守卫扩展到 pending 现金分红**：其派生在途进入快照（`ex_date` ≤ 最新快照日）后同样冻结改/取消/删除（不带到账日的现金分红没有在途区间、pending 闸门自 `ex_date` 阻断快照，守卫对其天然不可达）。confirm 侧保护**有效基金确认日 C**（C 及之后有快照即拒）；买入待校正的扣款腿则保护其扣款日。

* 要求交易日的业务日期落在非交易日 → `NON_TRADING_DAY`（事件权益登记日/除息日/再投资份额确认日使用各自专用码，#743）；现金分红 `cash_pay_date` 允许非交易日，见[交易日例外](#rule-trading-day)。

* 快照生成对 CASH `cash_amount < 0` 硬阻断 → `NEGATIVE_CASH`。

<a id="rule-auth"></a>
## 认证与代理凭证

* **人类与代理身份解耦**（#797）：密码登录使用短期 JWT（默认 7 天），持久化会话为撤销权威；到期前可滚动续期，**无 30 天绝对寿命上限**。单个 JWT 仍受自身到期时间约束，续期不能复活过期 token。CLI 本地凭证及浏览器在剩余不足 24 小时的业务请求前续期，不重发金融写入；长期未续期到期须重新登录。
* 登出仅撤销当前密码会话家族；改密撤销目标账户的全部密码会话，不误伤执行重置的其他管理员会话。撤销存数据库，无进程内缓存；重启、多实例共享同一权威。**管理员重置他人密码**（#893）：`PUT /api/auth/password` 带 `target_code`（admin 且目标≠自己）免旧密码，并联动清除目标的登录失败锁定（`login_failure_tracker` 为进程内存态，清除只影响当前实例）；审计记操作者（`action=reset_password`、`resource_type=investor`，载荷不含密码）。改自己密码（含 admin）仍需旧密码；「自己/他人」按库内规范 code 判定——排序规则大小写不敏感，请求 code 的大小写变体命中同一人即视为改自己，不得经变体绕过旧密码门（#893 L2）。投资人编辑入口不接受 password 字段。
* **代理 Key 默认永不过期**，可指定带时区的未来到期时间（含 `snapshot:ops` 时例外：到期时间必填且 ≤90 天，见下条）。只存随机秘密摘要、常量时间校验；明文只在创建时返回。管理员密码会话可创建、列出、撤销 Key，Key 不可管理凭证。Key 不受密码修改或人类登出影响；删除账户同时删除其凭证，防同 code 重建后旧身份复活。
* Key 权限 = 所属用户现有权限 ∩ 显式路由/方法白名单；`ledger:read` 允许账本查询及只读确认预览，`ledger:write` 追加账务创建/编辑/确认/回退/取消，不追加删除、快照改写、系统管理。新增路由默认拒绝，完整范围由 [api_key_scopes.py](../../backend/app/constants/api_key_scopes.py) 持有。
* **历史补录专用 scope `snapshot:ops`**（#855）：只放行「批量删除快照 + 同步重算」两个端点（由 api_key_scopes.py 的 SNAPSHOT_OPS_OPERATIONS 持有）；单日删除、`generate` / `generate-next` / `catch-up`、异步重算与 `sync-jobs` 一律拒绝，也不追加任何 GET 读权限——补录闭环须再叠加 `ledger:read` 或 `ledger:write`（读净值/余额、建并确认记录）。含该 scope 的 Key 创建时到期时间必填且 ≤90 天；`expires_at` 是其**闲置截止时间**，每次成功认证顺延至 `now + 90 天`（剩余 >89 天时跳过，即 24h 节流），`NULL` 视为需补设、优先顺延。同步重算对代理 Key 强制 `portfolio_code`（不允许一把 Key 全量重建），且所有人（含管理员会话）都须显式 `confirm=true`，否则 422 + 区间预览（不改写快照与账务数据；代理 Key 的滑动续期会顺延 `expires_at`）。**补录操作顺序**：批量删除只级联申赎与份额事件、调仓不级联，故先确认交易再重算；申赎的删除起点是 `confirm_date`（申请日下一交易日），不能从 `apply_date` 删（T 日快照是确认计价依据）。
* 永久 Key 必须通过密钥管理器安全保存及注入，按代理独立命名、最小授权，泄漏时立即撤销并新建；不在日志、文档或普通聊天中传播。环境注入的 IR_TOKEN 由外部管理，CLI 不持久化或自动续期它。密码登录不使用明文命令参数。
* **失效凭证按保留期回收**（#802）：已过期或已撤销的密码会话、已撤销或已过期的代理 Key，在失效满 90 天后由 `log_cleanup` 周期删除（与审计日志保留期对齐）。保留期内的 `revoked_at` 仍是撤销权威；活跃会话，以及到期日与撤销时间均为空的永久 Key，永不删除。手工提前删除撤销记录仍属于绕过 0025 降级保护，见[回滚手册](../runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)。
* 凭证标签/ID 属于访问日志及真实写入的审计元数据，用户身份仍为投资人代码；**preview 保持只读，不为认证新增业务审计行**，见[日志规范](logging.md#logging-audit)。

## 错误码总表

> **穷尽口径**：本表收录 `backend/app` 全部在用错误码，**无刻意省略**——它是「码名 ↔ 触发条件 ↔ HTTP 状态」的唯一事实来源（全仓无码注册表，码为抛出点的字面量）。由 `backend/tests/unit/test_error_codes_doc_sync.py` AST 扫描在用码与本表首列比对守门：**加码 / 改名 / 删码必须同一次提交更新本表**，缺项与死码名都判红。
>
> **HTTP 列**取抛出点实际状态码：`BusinessError` 默认 422、`NotFoundError` 固定 404，显式 `http_status=` 与 router 的 `HTTPException(status_code=...)` 优先。**抛出位置**为相对 `backend/app/` 的**稳定符号锚点**（`文件::函数/类名`；嵌套符号用点分路径、如 `外函数.内函数`；同文件续锚省略文件前缀、写 `::符号`；同码多站点只列代表性的若干处，完整集合以守门测试的 AST 结果为准）。**禁止行号锚点**（#521）——行号随代码演进静默漂移，符号存在性与「该符号行范围内确实抛出本码」由 `backend/tests/unit/test_error_codes_doc_sync.py` 的 AST 守门逐一验证。
>
> 两个**非 HTTP** 形态：`SESSION_ABORTED` 与 `VALIDATION_FAILED` 的逐日条目形态，是重算 / catch-up 响应里 `results[].errors` 与 `auto_confirmed` 条目的 `code`（响应仍 200，见[快照规则](#rule-snapshot)的重算事务约定）。

| 码 | HTTP | 触发条件 | 抛出位置（取样） |
| --- | --- | --- | --- |
| `ACCOUNT_LOCKED` | 403 | 账户处于登录失败锁定期（`utils/security.py` 进程内 `login_failure_tracker`：连续失败达 5 次锁 15 分钟）。登录端点两种触发：请求时已锁定；本次密码错误正好把计数推到阈值。已持 Token 的请求经 `get_current_user` 时 `is_account_locked` 为真同样拒绝 | dependencies.py::get_current_user; routers/auth.py::login |
| `ALREADY_EXISTS` | 400 | 创建时自然键已存在（均显式 `http_status=400`）：投资人 `code`、组合 `code`、产品 `(code, market)` 复合键、维度值 `code`；另在产品 PUT 改 `market` 时目标 `(code, new_market)` 已被另一条产品占用 | services/product_service.py::create_product; services/portfolio_service.py::create_portfolio |
| `AMOUNT_MISMATCH` | 422 | 卖出调仓且已传价格时，显式输入的到账金额与推导值 `quantize(shares×price) − fee` 相差 > 0.01；仅场内 `CN_EXCHANGE` 做此对账，场外传价不对账（确认时按 T 日净值重算覆盖） | services/trade_service.py::_derive_sell_amounts |
| `BULK_DELETE_FAILED` | 500 | `DELETE /api/snapshots/{portfolio}/bulk/{from_date}` 的逐日删除循环中，某日抛出**非** `BusinessError` 的异常（`BusinessError` 如级联回退失败原样透传）；逐日 commit 语义下已成功的日期保留 | routers/snapshots.py::delete_snapshots_bulk |
| `CALENDAR_NOT_SYNCED` | 422 | 日历覆盖不足以解析所需的**前/后第 N 个交易日**：`get_next_trading_day`/`get_prev_trading_day` 走步时步数耗尽（含**部分耗尽**——`days=3` 只剩 1 个交易日也抛，不再回退返回入参或伪造自然日，#591）；快照估值取价日 `_prev_trading_day` 的前序开市日不足（`target_date` 贴近日历**起点**）；连续性校验发现最新快照日之后已无交易日；`/is-open` 无该日 calendar 行。**`days=0` 豁免**：场内 T+0 的合法零查询路径，直接返回入参、不抛。编排「到头即停」用 `try_get_*` 探测（返回 None），不用本码 | services/trading_utils.py::get_next_trading_day; ::get_prev_trading_day; services/snapshot_service.py::_prev_trading_day; ::_validate_snapshot_continuity; ::catch_up_snapshots; ::generate_next_snapshot; routers/trading_calendar.py::get_is_trading_day |
| `CANNOT_CANCEL_EXCHANGE` | 422 | cancel 调仓交易时 `trade.market == "CN_EXCHANGE"`（场内不可取消，须 PUT 改字段或 DELETE 重建）；状态门先于此判（非 pending → `INVALID_STATUS`） | services/trade_service.py::cancel_trade |
| `CANNOT_DELETE_CONFIRMED` | 422 | 删除申赎或调仓交易时 `status == "confirmed"`（须先 unconfirm 回 pending）；pending/cancelled 放行 | services/subscription_service.py::delete_subscription; services/trade_service.py::delete_trade |
| `CANNOT_MODIFY_CONFIRMED` | 422 | PUT 直改申赎 / 调仓交易 / 份额变动事件时 `status == "confirmed"`（含基金级子记录，其恒为 confirmed）；同函数内 `cancelled` 另抛 `INVALID_STATUS`（事件 PUT 例外，见该码）。#493 两个窄例外**不**落本码：调仓 notes-only 对 confirmed 放行；confirmed **卖出**且字段子集 ⊆ `{notes, cash_confirm_date}` 且真的传了 `cash_confirm_date` 时走「到账日修正」分支（混入其他字段则整体拒绝回落到本码） | services/trade_service.py::update_trade; services/subscription_service.py::update_subscription |
| `CANNOT_UNCONFIRM_CHILD` | 422 | 对 `parent_event_id` 非空的基金级事件子记录单独 unconfirm（须对父记录执行，由父级联删除子记录）；判在 `status != "confirmed"` 之后、快照保护之前 | services/share_change_event_service.py::unconfirm_share_change_event |
| `CASH_TRADE_FORBIDDEN` | 422 | 现金腿不得旁路操作：创建调仓时解析后 `product_code == "CASH"`（现金只能经申赎 / 基金调仓配对腿 / 跨平台转移生成）；PUT 修改 CASH 腿且改动字段集合超出 `{notes}`；#493 新增：**调仓组（`transfer_group` 以 `rebal_` 开头）的 CASH 腿**被直接 confirm / unconfirm / cancel / delete（只能由基金腿驱动；该限制以调仓组为边界，不动申赎与独立现金转移的生命周期）。注意 PUT 的 CASH 腿守卫先于状态门，故已 confirmed 的调仓现金腿改财务字段仍报本码 | services/trade_service.py::confirm_single_trade; ::create_trade; ::update_trade; ::cancel_trade; ::unconfirm_trade; ::delete_trade |
| `CASH_CONFIRM_DATE_NOT_ALLOWED` | 422 | 现金腿现金日的方向闸门（#493）：**卖出创建**时传 `cash_confirm_date`（到账日在确认时录入）；或**买入**（创建或确认）传入不等于下单日 T 的 `cash_confirm_date`（扣款日固定 T） | services/trade_service.py::resolve_cash_leg_plan; ::create_trade |
| `CASH_LEG_MISSING` | 422 | 已确认卖出 PUT `cash_confirm_date` 时，组内不存在配对 CASH buy 腿（存量异常数据，无法同步到账日）；提示先 unconfirm 再重新确认以重建到账腿 | services/trade_service.py::_update_confirmed_sell_arrival_date |
| `CASH_PLATFORM_NOT_ALLOWED` | 422 | 现金腿平台的方向闸门（#493）：**卖出创建**时传 `cash_platform_code`（到账平台在确认时录入）；或**买入确认**时传与既有扣款腿平台不同的 `cash_platform_code`（扣款平台创建时确定） | services/trade_service.py::resolve_cash_leg_plan; ::create_trade |
| `CASH_TRANSFER_NON_CASH_LEG` | —（非 HTTP 码：auto\_confirm 的 `auto_confirm_failed` 条目） | auto\_confirm 跨天转移分支在置 confirmed 前发现组内存在**非 CASH** 腿（`_confirm_pair` 的显式业务校验，替代可被 `-O` 关闭的 assert）：该分支服务跨平台现金转移，调仓腿须人工确认，不得被空确认（不取价、不建腿） | services/snapshot_service.py::auto_confirm_after_snapshot._confirm_pair |
| `CONFIRM_BEFORE_STARTED` | 422 | 申购确认预览与确认路径（同一实现）中，`sub_type == "subscribe"` 且组合 `started_at` 非空、T+1 确认日 **<** `started_at`（乱序补录闸门；等于放行以支持同日多平台，`started_at` 为空豁免，赎回不校验） | services/subscription_service.py::calculate_subscription_confirm_preview |
| `CONFIRM_REQUIRED` | 422 | 快照批量删除未显式传 `confirm=true`（破坏性操作守卫，因逐日 commit 不可中途回滚）；`dry_run=true` 在此之前直接返回预览、不触发本码。同步重算 `POST /api/snapshots/recalculate` 未传 `confirm=true` 同样触发（管理员会话亦不豁免），`details` 带区间预览（不改写快照与账务数据；代理 Key 的滑动续期会顺延 `expires_at`；`total_trading_days` 为工作量上界，非成功承诺） | routers/snapshots.py::delete_snapshots_bulk; ::recalculate |
| `DATA_SOURCE_NOT_CONFIGURED` | 503 | `POST /api/trading-calendar/sync` 捕获 `TushareNotConfiguredError`——`TUSHARE_TOKEN` 未配置（`services/tushare_client.py`） | routers/trading_calendar.py::sync_trading_calendar |
| `DATA_SOURCE_PROBE_FAILED` | 422 | 产品创建/数据源切换的**连通检测**未通过（#880，`probe_data_source`）：目标源窄窗取数无合格净值（reason=no_data）、上游不可达/瞬态失败重试耗尽（reason=unreachable）、或鉴权失败（reason=auth_error）。检测独立于同步重试预算（2 次尝试 + 快速重试），失败阻断保存且零写入；无强制保存。token 缺失另归 `INVALID_DATA_SOURCE`（reason=token_missing），不发起上游调用 | services/data_source_probe.py::probe_data_source |
| `DATE_BEFORE_SNAPSHOT` | 422 | 存在最新快照日时，业务日期 `<=` 最新快照日（要求严格晚于）：调仓 `trade_date`（创建与 PUT 改日期共用 `validate_trade_date`）、现金转移 `transfer_date`、申赎按**确认日**口径（`confirm_date <=` 最新快照日即拒，创建与 PUT；`apply_date` == 最新快照日当天放行，#495）、事件 `ex_date`（创建与 PUT 共用 `_validate_event_dates`） | services/trade_service.py::validate_trade_date; services/subscription_service.py::create_subscription |
| `DELETE_FAILED` | 500 | `DELETE /api/snapshots/{portfolio}/{date}` 删除中抛出**非** `BusinessError` 的异常；`BusinessError`（如级联回退失败整体中止）rollback 后原样透传，不降级为本码 | routers/snapshots.py::delete_snapshot |
| `DIMENSION_RULE_CONFLICT` | 422 | 维度值 PUT 全量替换 `dimension_rules` 的收紧保护：某维度改为 `required`（原非 required）而该 asset_class 下存量产品该维度为空；或删除规则行（→ `forbidden`）而存量产品该维度非空 | services/asset_classification_service.py::_apply_rule_changes |
| `DIMENSION_VALUE_IN_USE` | 422 | 维度值 PUT 缩减 `applicable_asset_classes`（全量替换语义）时，被移除的 asset_class 下仍有产品引用该维度值（`details` 带产品清单） | services/asset_classification_service.py::update_classification |
| `DIVIDEND_METHOD_REQUIRED` | 422 | `dividend_pending` 未提供现金/再投候选时，确认、预览与计算单点拒绝；自动确认输出同码 skip 指引，不改账务 | services/share_change_event_service.py::_validate_confirm_preconditions; ::compute_event_fields |
| `DUPLICATE_TRADE` | 422 | 自然键防重：同组合/产品/市场/平台/方向/交易日下已有 `pending`/`confirmed` 交易，买入比 `actual_amount`、卖出比量化后 `shares` 相等即命中。创建路径可传 `allow_duplicate` 放行；PUT 因改日期 / 买入金额 / 卖出份额而与他人（排除自身 id）撞车时无放行口 | services/trade_service.py::create_trade; ::update_trade |
| `DUPLICATE_SUBSCRIPTION` | 422 | 自然键防重：同组合/投资人/平台/类型/申请日下已有 `pending`/`confirmed` 申赎，申购比量化后金额、赎回比量化后份额相等即命中；`cancelled` 不算。创建路径可传 `allow_duplicate` 放行；PUT 不查重（Phase B 可选项） | services/subscription_service.py::create_subscription |
| `DUPLICATE_SHARE_EVENT` | 422 | 自然键防重：同组合/产品/市场/事件族/除息日/平台下已有 `pending`/`confirmed` 父事件（`parent_event_id IS NULL`）即命中。分红三类归一为 `dividend` 族；`forced_adjustment` 另比量化后 `shares_change` + `cash_change`；`cancelled` 与子记录不算，且不按 `event_source` 过滤（自动 `dividend_pending` 同样可命中）。创建路径可传 `allow_duplicate` 放行；PUT 不查重（Phase B 可选项） | services/share_change_event_service.py::create_share_change_event |
| `EMPTY_ADJUSTMENT` | 422 | `event_type == "forced_adjustment"` 且 `shares_change` 与 `cash_change` 均为 None（否则确认后零效果且无告警）；创建、PUT（按合并后生效值）、confirm（兜底防存量脏数据）三处共用同一校验 | services/share_change_event_service.py::_validate_adjustment_not_empty |
| `AUTH_REQUIRED` | 401 | 密码 Token 无效、过期、缺少持久化会话标识，或会话已过期/撤销/删除；代理 Key 无效、过期或撤销。必须重新登录或由管理员提供有效 Key，不能以续期恢复已失效凭证 | services/auth_service.py::authenticate_session; ::renew_session; ::authenticate_api_key |
| `FORBIDDEN` | 403 | 权限门（非资源不存在）：`get_current_admin` 要求 `current_user.role == "admin"`，非 admin 访问 admin-only 端点即拒；改密端点非 admin 且 `target_code` 指向他人；代理 Key 的 scope 不允许当前方法/路由（未知路由默认拒绝；#855 起 `snapshot:ops` 也只放行白名单内两个端点，其余无论读写一律拒绝） | dependencies.py::get_current_admin; ::get_current_user; routers/auth.py::change_password |
| `HK_CODE_UNMAPPED` | 422 | 港互认建档的代码归一失败（#705）：`market == "HK_MUTUAL"` 且传入 6 位内地销售码，但东财港基排名表（`akshare_client._resolve_hk10`）查无对应 10 位香港基金码。**排名表不可得同归本码、不给 500**——上游超时/连接失败与 akshare 未安装都在取数点 `akshare_client._ensure_hk_code_map` 归一为 `AkshareAPIError`（前者经 `_retry`，与本模块其余上游调用同一漏斗），故「映射不可得」的三种形态在建档侧口径一致；文案不区分是哪一种，根因看链式异常与 ERROR 日志。入库码不能靠猜，故拒绝建档；归一排在 `ALREADY_EXISTS` 判定**之前**（先用归一后的 10 位码查复合键）。传 10 位码不触发本码——反查 6 位销售码失败只让 `hk_sale_code` 落 NULL，由读侧 `display_code` 回退机器码 | services/product_service.py::create_product |
| `INSUFFICIENT_CASH` | 422 | 支出超过扣款平台实时可用现金（先量化 2 位再精确比较、无容差）：调仓买入按 `as_of` 校验（创建/PUT/确认共用，加回自身 CASH sell 腿——#493 起含 pending/confirmed，且只加回查询时点已计提的扣款，见「可用量口径」节；确认侧 `skip_available_check` 跳过）；赎回确认按确认日校验该平台可用现金（`skip_cash_check` 跳过）；现金转移按转出平台校验（#493 起按 `transfer_date` 时点）；**撤销**（#788）把验资面扩到转入平台回退——买入腿已 confirmed（资金已入账）时撤销需从转入平台可用现金减回等额，不足即阻断；买入腿 pending 的跨天在途未入账，无此守卫 | services/trade_service.py::validate_buy_cash_with_addback; services/subscription_service.py::confirm_single_subscription; services/cash_transfer_service.py::cancel_cash_transfer |
| `INSUFFICIENT_SHARES` | 422 | 卖出/赎回份额超过实时可用份额：调仓卖出（创建/PUT/确认共用 `validate_sell_shares_with_addback`，自身 pending 卖出份额加回防双重计数）；赎回创建按申请日投资人可用份额，赎回 PUT 按新份额（本条 pending 旧份额加回） | services/trade_service.py::validate_sell_shares_with_addback; services/subscription_service.py::create_subscription |
| `INVALID_AMOUNT` | 422 | 金额入参为 None 或量化到 2 位后 `<= 0`：调仓买入含费现金支出（创建/PUT/确认共用）、现金转移金额（原值与量化后两道）、申购金额（创建原值 + 量化后、PUT 量化后）；另卖出调仓有价格时 `quantize(shares×price) − fee <= 0`（fee 不小于毛额）。**现金手动覆盖的变体口径（#644）**：0 合法（清空当日现金），拒绝非有限数（`NaN`/`Infinity`）、`< 0` 或超 `99,999,999,999.9999`（Numeric(15,4) 列容量 = 11 位整数 + 4 位小数），原值与量化后两道、文案分别点名「原值超容量」与「量化到分后超容量」，**可接受的最大值按分为 `99,999,999,999.99`**（原值等于列容量会被量化进位那道拒），见[现金账本](#rule-cash)。**另一类语义（#598 读侧）**：累计收益计算遇到 confirmed 交易 `actual_amount` 为 NULL 时同码拒绝——这是**存量数据不完整**而非入参非法（应用写路径恒写 `actual_amount`，只有库外写入/历史脏数据能命中），处置是修数据不是改入参；服务刻意不回退 `amount`、不伪装为零 | services/trade_service.py::validate_buy_cash_with_addback; services/cash_transfer_service.py::create_cash_transfer; services/position_service.py::update_cash_position; services/cumulative_profit_service.py::compute_cumulative_profits |
| `INVALID_CLASSIFICATION` | 422 | 资产分类维度字典新建/编辑形态非法：`dimension` 不在五维白名单；`code` 非全大写或不带该维度前缀（ASSET_/REGION_/STYLE_/SIZE_/SEG_）；asset_class 值却传 `applicable_asset_classes`、非 asset_class 值传 `dimension_rules` 或适用大类为空（新建/更新均须 ≥1）；`dimension_rules` 的维度或规则值越界；关联的适用大类不存在/不是 asset_class 维度值，或其规则矩阵无该维度行（无行 = 禁止） | services/asset_classification_service.py::create_classification; ::_validate_applicable_classes |
| `INVALID_CONFIRM_DAYS` | 422 | 产品 `confirm_days` 非法（`validate_confirm_days`）：显式传 null、< 0，或场内（`CN_EXCHANGE`）不为 0。create 仅在显式传入时校验（未传按 market+is_qdii 推导）；update 对合并后终态**无条件**校验——即使本次没改该字段，存量脏值（NULL/负数）也会在任何 PUT 上被拦 | services/product_service.py::validate_confirm_days |
| `INVALID_CREDENTIALS` | 401 | 登录：`code` 查无该投资人，或 `verify_password` 对 password_hash 校验不通过（两种情形同一分支、不区分用户是否存在），且账户进入时未被锁定、本次失败也未新触发锁定（锁定态一律 403 `ACCOUNT_LOCKED`） | routers/auth.py::login |
| `INVALID_DATA_SOURCE` | 422 | 产品数据源非法（#880，`validate_data_source`，create/update 共用单一实现）：值不在枚举（tushare/akshare）、虚拟产品（CASH/IN_TRANSIT）或空市场设置数据源、港互认（HK_MUTUAL）选 tushare（取数不支持，硬拦防静默不同步）；另含切 tushare 但 token 未配置（reason=token_missing，先于探测）。显式 null 由 null_guard 归 `INVALID_PARAM`，不在本码 | services/product_service.py::validate_data_source; services/data_source_probe.py::probe_data_source |
| `INVALID_DATE_ORDER` | 422 | 份额变动事件 `ex_date <= entitlement_date`（除息日必须严格晚于权益登记日；设了非空 `share_confirm_date` 的再投资、或 `cash_dividend` 时放宽为仅 `ex_date < entitlement_date` 拒绝，文案改按 `ex_date >= entitlement_date` 要求，#743/#765），现金分红的非空 `cash_pay_date < ex_date`（#522，到账日不能早于除息日）、**同日现金分红 `cash_pay_date == ex_date`**（#765，同日到账日须严格晚于除息日），或再投资的非空 `share_confirm_date <= ex_date`（#743，份额确认日必须晚于除息日）；创建与 PUT 改日期（按合并后生效值重跑）共用 `_validate_event_dates`（权益登记日/除息日）、`_validate_cash_pay_date`（分红到账日）与 `_validate_share_confirm_date`（再投资份额确认日）。**调仓 CASH 腿日期闸门（#493）**：确认日 C 早于下单日 T、到账日 A 早于基金确认日 C（见[调仓](#rule-trade)的配对 CASH 腿日期不变量）——确认/预览共用 `resolve_cash_leg_plan`，PUT 修正 confirmed 卖出的到账日同口径 | services/share_change_event_service.py::_validate_event_dates; ::_validate_cash_pay_date; ::_validate_share_confirm_date; services/trade_service.py::resolve_cash_leg_plan; ::_update_confirmed_sell_arrival_date |
| `INVALID_DATE_RANGE` | 422 | 区间查询同一组日期参数 start > end：调仓列表 trade_date 组与 confirm_date 组、申赎列表 apply_date 组与 confirm_date 组、快照历史 start/end（两参可选，均传才比）、净值覆盖 `get_nav_coverage` start/end（两参必填、无 None 短路）、事件列表 ex_date_start/ex_date_end（唯一在 router 内直接抛 `BusinessError` 的站点）、现金流水 from_date/to_date（#725，两参可选、均传才比） | services/trade_service.py::list_trades; routers/share_change_events.py::get_share_change_events; services/cash_flow_service.py::list_cash_flows |
| `INVALID_DIMENSION_TAGS` | 422 | 产品五维标签校验（`validate_dimension_tags`）四层任一不过：维度值不存在或 `dimension` 与字段不匹配；值 `is_active=False`（create 全查，update 只查实际变化字段）；`asset_class_code` 为空却填了其余维度；大类规则矩阵 required 维度缺失、或无规则行（= forbidden）的维度有值；所选值未在 `asset_dimension_applicability` 关联该 asset_class | services/product_service.py::validate_dimension_tags |
| `INVALID_DISPLAY_CONFIG` | 422 | 组合 `display_config`（持仓明细二级组合键维度子集覆盖，#915）非法：不是 dict；key 不是字典中 `dimension=asset_class` 的维度值（不校验 is_active）；value 非字符串/空串/纯空白/拆分后为空（不支持强制平铺）；拆分项含未知维度名（限 region/style/size/segment）、未在该大类 `asset_class_dimension_rule` 登记（无规则行的大类如 ASSET_CASH 任何配置均拒）、或重复项。合法子集按全序归一入库。create 恒校验；update 仅在非 UNSET 哨兵时校验，null/{} 归一为清空、不触发校验 | services/portfolio_service.py::validate_display_config |
| `INVALID_ENTITLEMENT_DATE` | 422 | 份额变动事件 `entitlement_date`（权益登记日）不是**产品市场日历**（HK_MUTUAL→HKEX，其余→SSE，经 `exchange_for_market`，#784）的交易日（`trading_calendar.is_open`）；创建与 PUT 改日期共用，是双日期校验链的第一道（早于除息日交易日、日期先后、晚于最新快照日）。HKEX 行缺失按「非交易日」拒绝，不报 `CALENDAR_NOT_SYNCED`（见[交易日](#rule-trading-day)） | services/share_change_event_service.py::_validate_event_dates |
| `INVALID_EX_DATE` | 422 | 份额变动事件 `ex_date`（除息日）不是**产品市场日历**（HK_MUTUAL→HKEX，其余→SSE，#784）的交易日；创建与 PUT 改日期共用，紧随权益登记日交易日校验之后 | services/share_change_event_service.py::_validate_event_dates |
| `INVALID_MARKET` | 422 | PUT 产品时 `market` **值实际变化**且新值不在枚举（CN_EXCHANGE/CN_OTC/HK_MUTUAL）；守卫在系统虚拟产品保护（`SYSTEM_PRODUCT_PROTECTED`）之后。create 路径不校验 market 枚举（虚拟产品 `market=""` 由此可落库） | services/product_service.py::_validate_identity_change |
| `INVALID_NAV_LAG_DAYS` | 422 | 产品 `nav_lag_days` 非法（`validate_nav_lag_days`）：为 null（NOT NULL 列的「清除」语义一并拒）、< 0，或场内（`CN_EXCHANGE`）不为 0。create 恒校验（默认 0）；update 按 market + nav_lag_days 合并终态**无条件**校验，故 CN_OTC→CN_EXCHANGE 迁移残留 lag>0、或存量脏值在任何 PUT 上都会被拦 | services/product_service.py::validate_nav_lag_days |
| `INVALID_OLD_PASSWORD` | 400 | 改密时 `verify_password(old_password, hash)` 不通过；仅在「非 admin，或 admin 改自己密码」这条必须验旧密码的分支触发（admin 改他人密码不校验旧密码）。未传 old_password 是 400 `OLD_PASSWORD_REQUIRED`，非本码 | routers/auth.py::change_password |
| `INVALID_PARAM` | 422 | **代理 Key 到期时间**（#797）：提供的到期时间不晚于当前 UTC 时拒绝，省略则长期有效（services/auth_service.py::create_api_key）。**#855 同码（snapshot:ops 专用）**：含该 scope 的 Key 创建时省略到期时间，或到期时间超过创建时点 +90 天（services/auth_service.py::create_api_key）；代理 Key 对同步重算省略 `portfolio_code`（routers/snapshots.py::recalculate）。**更新端点的显式 null 收口**（通用收口 `null_guard.reject_explicit_nulls`，#573；#579 起全仓口径统一——投资人 / 产品 / 资产分类 / 申赎 / 调仓 / 份额事件六个服务与 `platforms` / `data_sources` / `portfolios` 三个路由均已接入）：PUT 语义是「不传 = 不动」，除显式声明的清除型字段（申赎 `notes`、投资人 `phone`/`email`、分类 `description`、产品五个维度标签、平台 `platform_type`、组合 `description`/`display_config`、调仓 `notes`、份额事件可空数值/备注字段及 `cash_pay_date`、`share_confirm_date`）外任一字段显式传 null 一律拒绝——防落库脏数据（如 investor.role / product.is_qdii 落 NULL 后响应模型 500、该行 GET 恒 500）与静默改写（产品 `market: null` 静默 no-op、分类 `dimension_rules: null` 静默清空规则）。**专用码优先**：产品 `product_type: null` 走 `INVALID_PRODUCT_TYPE`（身份守卫先于通用收口，同体还能回到 `SYSTEM_PRODUCT_PROTECTED` / `PENDING_TRANSACTIONS_EXIST`）；资产分类侧收口排在适用关系校验之前，会抢占 `INVALID_CLASSIFICATION` / `DIMENSION_RULE_CONFLICT`（代价换「拒绝即零写入」）。申赎侧另有字段与 `sub_type` 错位——申购传 `shares`、赎回传 `amount`。**#579 路由侧同码**：`platforms` 的 `name: null` 此前直落 setattr → IntegrityError 500，现 422（`platform_type` 是清除型 allow，null = 清除类型）；`data_sources` 的 `api_key` / `is_enabled` 显式 null 此前静默跳过并谎报「配置已更新」（零写入），现 422，无写入路径（未提供 / 空串）message 如实报「未变更」，未知数据源 404 先于收口。**#579 服务侧同码**：`trades` 数值/日期字段显式 null 此前被 `_dec()` 归为「未提供」静默 no-op（`fee` 无法经 null 清零），现 422、`fee` 清零改显式传 0（收口排在状态守卫之后，`CANNOT_MODIFY_CONFIRMED` / `INVALID_STATUS` / `CASH_TRADE_FORBIDDEN` 等专用码优先）；`share_change_events` 的 `ex_date`/`entitlement_date` 是 NOT NULL 列，显式 null 此前直落 setattr → IntegrityError 500，现 422（收口排在 confirmed 阻断之后）；`portfolios` 的 `name`/`auto_snapshot_enabled` 显式 null 此前被 `is not None` 静默跳过（恒 no-op），现 422，`description` 转为清除型（null = 清空，哨兵区分「不传」）。**#493 调仓侧同码**：confirmed 卖出 PUT `cash_confirm_date: null`（不传即保持原值）；**pending** 交易（买或卖）传 `cash_confirm_date`（买入扣款日固定 T、卖出到账日在确认时录入）。**#522 事件侧同码**：非现金分红事件传非空 `cash_pay_date`，创建与更新按合并后终值拒绝；现金分红的 `cash_pay_date: null` 是显式允许的清空，不适用通用拒绝。**#765 同日到账日必填**：同日登记/除息（`entitlement_date == ex_date`）的 `cash_dividend` 缺失 `cash_pay_date` 报 `INVALID_PARAM`（`details.field="cash_pay_date"`），到账日等于除息日走 `INVALID_DATE_ORDER`（见该码）；创建、更新（合并后终值，含显式 null 清空同日事件的到账日）、确认/预览候选三处同口径。**#743 同族**：非 `reinvest_dividend` 事件传非空 `share_confirm_date` 同按合并后终值拒绝；再投资的 `share_confirm_date: null` 同为显式清空（清空后份额改按 `ex_date` 应用）。**#725 现金流水读侧同码**（只读端点的参数值域，非 null 收口）：`status` 不在 `settled / in_transit`、`flow_type` 不在 7 类值域、`page < 1`、`page_size` 超出 1-100；`platform_code` 空串归一为「未筛选」而不报错。**#744 红利再投资输入同码**：`reinvest_dividend` 的产品 `market` 不在 CN_OTC / HK_MUTUAL（场内份额只能现金分红），或显式 `reinvest_nav <= 0`（未发布应留空）；创建、更新（合并后值）、确认/预览三处同口径，存量 0 值须先清空为 null 才能确认。**#764 每份分红金额同码**：`cash_dividend` / `reinvest_dividend` 显式 `div_cash <= 0`（0 落一条空事件、负数折出负向份额或负向现金），创建、更新（合并后值）、确认/预览三处同口径；省略（NULL）放行（人工允许「先建事件、金额待补」；检测口（tushare/akshare）#771/#881 起不再建缺失金额的事件），非分红类型不校验（前端对所有类型都提交 `div_cash: 0`）。**#771 同码两处**：计算单点 `compute_event_fields` 对分红类显式非正 `div_cash` 兜底拒绝（判据与 preamble 同一函数），挡住绕过 preamble 的调用与存量脏行；`auto_confirm_after_snapshot` 对这类行**不抛错**，只在条目里以同一 code 标注 `action=auto_confirm_skipped` 并给出补录指引（code 在此是条目标识，不是拒绝出口，见[份额变动事件](#rule-event)）。**#942 批量产品分类**：清单为空、超过50只、键为空、重复/不存在/虚拟产品，或 patch 为空/含非分类字段；矩阵拒绝仍沿用既有分类错误码并附产品身份，整批边界见[产品规则](#rule-product) | services/null_guard.py::reject_explicit_nulls; services/share_change_event_service.py::_validate_reinvest_input; ::_validate_dividend_div_cash; ::compute_event_fields; services/subscription_service.py::update_subscription; services/trade_service.py::_update_confirmed_sell_arrival_date; ::update_trade; services/share_change_event_service.py::_validate_cash_pay_date; ::_validate_share_confirm_date; services/cash_flow_service.py::list_cash_flows; services/product_service.py::batch_update_product_tags |
| `INVALID_PRODUCT_TYPE` | 422 | `product_type` 不在枚举（ETF/OEF/LOF/CASH/IN_TRANSIT）（`validate_product_type`）：create 恒校验；update 仅在 product_type **实际变化**时校验（前端编辑恒带该字段，显式传原值不进门禁） | services/product_service.py::validate_product_type |
| `INVALID_SHARE_CONFIRM_DATE` | 422 | 再投资份额确认日落在**产品市场日历**（HK_MUTUAL→HKEX，其余→SSE，#784）的非交易日（#743，仅 `share_confirm_date` 非空且 `trading_calendar.is_open` 为假时抛出；权益登记日/除息日非交易日仍各自用 `INVALID_ENTITLEMENT_DATE` / `INVALID_EX_DATE`）。刻意用专用码而非通用 `NON_TRADING_DAY`，与既有双日期校验链的同族形态一致。其余非法形态分码：非 `reinvest_dividend` 传入用 `INVALID_PARAM`、不晚于除息日用 `INVALID_DATE_ORDER`；创建与 PUT（按合并后终值）同口径。该日同时是快照的份额应用日与 auto_confirm 判键，落非交易日会让份额永远等不到那张快照，故必须为交易日；落 SSE 休市/HKEX 开市日时 auto_confirm 不命中、pending 闸门阻断下一 SSE 快照并经人工确认消化（[交易日规则](../rules/rule-trading-day.md#trading-day-dual-calendar)半开形态口径，#784） | services/share_change_event_service.py::_validate_share_confirm_date |
| `INVALID_SHARES` | 422 | 份额输入为空或量化到 2 位后 <= 0：赎回创建（`shares` 为 None/≤0，以及量化后再判 ≤0）、赎回 PUT 改 `shares`；调仓卖出侧 `validate_sell_shares_with_addback`（`new_shares` 为 None，或量化后 ≤0），由卖出 create / update（shares 或 trade_date 变动时）/ confirm 三条路径共用 | services/trade_service.py::validate_sell_shares_with_addback; services/subscription_service.py::create_subscription |
| `INVALID_STATUS` | 422 | 三态生命周期状态门（[生命周期](#rule-lifecycle)）的通用拒绝码：confirm 与确认预览要求 `status == "pending"`（申赎/调仓/事件；调仓 preview 与 confirm 两处由 router 抛 `HTTPException` 422，事件 preview 由 service 抛同码 `BusinessError`，#424）；cancel 要求 pending；unconfirm 要求 confirmed；PUT 拒绝 cancelled。申赎侧经子类 `InvalidStatusError`；事件 PUT 只拒 confirmed，cancelled 事件不拦（与调仓/申赎不对称）；**撤销**（#788）的转移组例外还在此码拒绝「两腿状态混合」（一条已 cancelled、另一条未取消）的异常组，不猜语义、零写入 | services/subscription_service.py::InvalidStatusError; services/trade_service.py::update_trade; services/cash_transfer_service.py::cancel_cash_transfer |
| `INVALID_TYPE` | 422 | 创建时枚举兜底：申赎 `sub_type` 既非 `subscribe` 也非 `redeem`；调仓 `trade_type` 既非 `buy` 也非 `sell`（schema 为裸 `str`，REST/CLI 都能传非法值，故在 if/elif 链的 else 分支拦截） | services/subscription_service.py::create_subscription; services/trade_service.py::resolve_cash_leg_plan |
| `INVESTOR_HAS_SHARES` | 422 | 删除投资人时，其**最新快照日**的 `investor_holding` 行 `shares > 0`（份额未清零不允许物理删除；只看最新一行，历史行有份额不阻断） | services/investor_service.py::delete_investor |
| `INVESTOR_HAS_PORTFOLIO` | 422 | 删除投资人时，其被台账型组合归属（`portfolio.owner_investor_code` 引用本投资人，#905 新增外键）；需先解除归属再删除，避免悬空归属。与 `INVESTOR_HAS_SHARES`（持有份额）同族但语义独立 | services/investor_service.py::delete_investor |
| `MANUAL_OVERRIDE_NOT_FOUND` | 404 | 撤销（删除）现金更新记录时，按 (组合, 平台, `product_code="CASH"`, `value_date`) 查不到 `manual_market_value` 行 | services/position_service.py::delete_manual_cash_override |
| `MARKET_AMBIGUOUS` | 422 | `resolve_product_market`：只给 `product_code`、省略或传空 `market`，而该 code 在 `product` 表存在多个 market（LOF 一码多市场）时拒绝自动补全，`details` 带 `available_markets`。调仓创建、份额事件创建、不带 market 的产品详情共用 | services/product_service.py::resolve_product_market |
| `MARKET_CHANGE_REFERENCED` | 422 | 更新产品且 `market` **实际变化**（新值非 None 且 != 原值）时，旧 `(code, market)` 已被任一 `trade` / `share_change_event` / `portfolio_position` 引用（三类计数任一 > 0）；系统虚拟产品先被 `SYSTEM_PRODUCT_PROTECTED` 拦截 | services/product_service.py::_validate_identity_change |
| `MISSING_NAV` | 422 | 净值严格匹配、禁止向前回退（[快照规则](#rule-snapshot)）：① 快照侧按产品 `nav_lag_days` 定取价日（0 = 当日、N = 前第 N 个交易日），任一持仓缺该日 `price_record` 即拒绝生成（`db.add_all` 前抛，整体回滚）；预校验中**纯** price_data 失败同报此码，与其他检查项混合失败则降级 ValueError → `VALIDATION_FAILED`。② 调仓确认侧场外净值型基金（OEF/LOF × CN_OTC/HK_MUTUAL）缺 T 日（`trade_date`）净值即拒绝确认，`sync_nav=true` 时自动回填后重试一次、回填异常或仍缺也报此码。③ 份额变动事件 `reinvest_dividend` 预览/确认缺除息日（`ex_date`）净值即拒绝（#744，`details` 含 `event_id`/`product_code`/`market`/`nav_date`），确认可传 `sync_nav=true` 回填后重试一次；`auto_confirm_after_snapshot` 命中时记 `auto_confirm_failed`、事件保持 pending。catch-up/recalculate 逐日循环捕获后写进 `results[].errors`（响应仍 200） | services/snapshot_service.py::_generate_portfolio_position; services/trade_service.py::confirm_single_trade; services/share_change_event_service.py::resolve_reinvest_nav |
| `MISSING_OR_INVALID_PRICE` | 422 | 创建调仓时价格闸门：`product.market == "CN_EXCHANGE"`（场内）且未传 `price`；或任意市场显式传入的 `price <= 0` | services/trade_service.py::create_trade |
| `MISSING_POSITION_SNAPSHOT` | 422 | 份额变动事件缺基数快照（确认与**确认预览**同码，两侧口径一致）：① `entitlement_date` 该组合**无任何** `portfolio_position` 行（两路径同款前置，预览在 `compute_share_change_event_preview` 内）；② 基金级事件（`platform_code is None`）自动拆分时该产品在 `entitlement_date` 的 `event.market` 下无 `shares > 0` 的持仓行（确认侧 `_confirm_fund_level_event` 的 `ValueError` 被包装为此码，预览侧在计算前显式拒绝——否则会返回 0/0.00 的「假预览」，看着能确认、点下去才炸；#461：口径以 `event.market` 为边界，另一市场有持仓不算命中） | services/share_change_event_service.py::_require_entitlement_snapshot; ::compute_share_change_event_preview; ::confirm_share_change_event |
| `NAV_NOT_AVAILABLE` | 422 | 申赎确认/预览的净值决策落到兜底：申请日无 `portfolio_value_snapshot`，**且**已存在 `confirm_date <= apply_date` 的 confirmed 申购（即资金已到账、不在 1.0000 首窗内，[申赎规则](#rule-subscription)）。首窗内不抛、按 1.0000 计价 | services/subscription_service.py::NavNotAvailableError |
| `NEGATIVE_CASH` | 422 | 快照持仓生成时，任一平台 CASH 行（`cash_amount IS NOT NULL`）计算出的 `cash_amount < 0` 即硬阻断（#203 由告警升级），抛出点在 `db.add_all` 之前、调用方整体回滚；存量脏数据另经 status 端点 `negative_cash_platforms` 暴露 | services/snapshot_service.py::_generate_portfolio_position |
| `NON_TRADING_DAY` | 422 | 目标日期不在 `trading_calendar.is_open`：调仓创建/PUT 的 `trade_date`（`validate_trade_date` 共用）、**调仓确认日 C 与到账日 A（#493，确认/预览共用 `resolve_cash_leg_plan`，PUT 修正到账日同口径另实现）**、申赎创建/PUT 的 `apply_date`、跨平台现金转移的 `transfer_date`、现金更新的 `update_date`（缺省取 `date.today()`）。快照生成侧同型检查抛 ValueError 而非此码 | services/trade_service.py::validate_trade_date; ::resolve_cash_leg_plan; ::_update_confirmed_sell_arrival_date; services/position_service.py::update_cash_position |
| `NOT_FOUND` | 404 | 通用「资源不存在」码，全部站点均走 `NotFoundError`（无显式 `http_status` 覆盖，恒 404）：组合（`_get_portfolio_or_404` 及创建交易/事件/申赎时的组合校验）、投资人、产品 `(code, market)` 组合（`details` 带 `available_markets`）、维度值、组合最新一条市值快照（`get_latest_value_snapshot`）、按产品/按平台聚合视图的组合前置校验（#595，`holding_aggregation_service`，纯读路径刻意走通用码而非 `PORTFOLIO_NOT_FOUND`）、聚合视图显式 `snapshot_date` 该日无持仓快照（#672）与该日无组合市值快照（`compute_cumulative_profits`，经 strict 路径上抛）。与专用码分工：快照 catch-up/generate-next 与现金重估路径用 `PORTFOLIO_NOT_FOUND`，市场解析用 `PRODUCT_NOT_FOUND` | services/portfolio_service.py::_get_portfolio_or_404; services/investor_service.py::update_investor; services/holding_aggregation_service.py::aggregate_holdings_by_product; services/holding_aggregation_service.py::aggregate_holdings_by_platform; services/cumulative_profit_service.py::compute_cumulative_profits; services/auth_service.py::create_api_key; ::revoke_api_key; services/investor_service.py::delete_investor |
| `NO_SNAPSHOT_BASELINE` | 422 | 组合尚无任何快照（`get_latest_snapshot_date` 为 None）时调 `catch_up_snapshots` 或 `generate_next_snapshot`——两者都以最新快照日为增量基线，无基线须改用 recalculate 从最早交易日重建 | services/snapshot_service.py::catch_up_snapshots; ::generate_next_snapshot |
| `OLD_PASSWORD_REQUIRED` | 400 | `PUT /api/auth/password`：需验旧密码的分支（`current_user.role != "admin"` **或** `target_code == current_user.code`，即改自己的密码）下请求体未提供 `old_password`。router 直接抛 `HTTPException`，不经 `BusinessError` | routers/auth.py::change_password |
| `PENDING_TRANSACTIONS_EXIST` | 422 | ① 关闭组合时该组合存在 pending 申赎或 pending 调仓（两类计数任一 > 0）；② 修改产品 `product_type` 且值**实际变化**时，该产品存在 pending `trade` 或 pending `share_change_event`（`details` 带两类计数） | services/portfolio_service.py::close_portfolio; services/product_service.py::_validate_identity_change |
| `PLATFORM_NOT_ALLOWED` | 422 | 创建份额变动事件时 `event_type` 属基金级（`share_split` / `share_merge` / `bonus_share`）却指定了 `platform_code`（空串已在入口归一为 None，故只有真值触发） | services/share_change_event_service.py::create_share_change_event |
| `PLATFORM_NOT_COVERED` | 422 | 创建平台级事件（`cash_dividend` / `reinvest_dividend` / `forced_adjustment`）时，`entitlement_date` 该产品**同 `market`** 有 `shares > 0` 持仓的平台，未被「同 `(产品, market)`、同 `ex_date` 的非 cancelled 平台级事件 ∪ 本次 `platform_code`」全覆盖（#461：持仓侧与已录事件侧都按 market 收窄，LOF 另一市场的持仓/事件不参与）；传 `force_cover=true` 降级为 warning | services/share_change_event_service.py::create_share_change_event |
| `PLATFORM_NOT_FOUND` | 404 | 传入平台 code 在 `platform` 表查无记录（全部站点均 `NotFoundError`，恒 404）：调仓的 `platform_code` 与 `cash_platform_code`、申赎创建与 PUT 的 `platform_code`、平台级事件的 `platform_code`、现金转移的转出/转入平台、现金更新的 `platform_code` | services/trade_service.py::resolve_cash_leg_plan; services/subscription_service.py::create_subscription |
| `PLATFORM_REQUIRED` | 422 | 创建份额变动事件时 `event_type` 属平台级（cash_dividend / reinvest_dividend / forced_adjustment）而 `platform_code` 为空（空串先归一为 None，#343）；创建调仓交易未传 `platform_code`——基金腿平台决定持仓归属，缺省会让买入现金闸门退化为全组合聚合 | services/share_change_event_service.py::create_share_change_event; services/trade_service.py::create_trade |
| `PORTFOLIO_ALREADY_CLOSED` | 422 | `close_portfolio`：目标组合 status 已为 closed 时重复关闭被拒（组合不存在走 `_get_portfolio_or_404` 的 404） | services/portfolio_service.py::close_portfolio |
| `PORTFOLIO_HAS_DEPENDENT_DATA` | 409 | 删除空壳组合（draft/closed）时，任一依赖表仍有引用本组合 `code` 的行（判据按元数据派生、不硬编码表名清单，仅覆盖**外键**引用；无 FK 的 `portfolio_code` 列由守门测试显式豁免登记；`details.dependencies` 给出表名→计数）。刻意不与 `PORTFOLIO_NOT_DELETABLE` 合并：前者是「数据还挂着」，后者是「状态不对」，处置动作不同（#820） | services/portfolio_service.py::delete_draft_portfolio |
| `PORTFOLIO_KIND_NOT_ALLOWED` | 422 | 组合类型闸门（#905）：台账型组合（`kind='ledger'`）调用净值型专属写入口——申赎/调仓/现金转移/份额事件创建、快照生成（`_validate_portfolio`）、现金覆盖写入/删除、分红配置写入；或手动激活端点 `POST /portfolios/{code}/activate` 用于非台账型组合。单点 helper 收敛，净值型（`kind='nav'`，含存量默认）逐字放行 | services/portfolio_service.py::assert_nav_portfolio; ::activate_ledger_portfolio |
| `PORTFOLIO_NOT_ACTIVE` | 422 | 组合状态非 active 的写操作闸门：创建调仓、编辑调仓、创建跨平台现金转移、**关闭组合**（#820 收紧，draft 不再可关）均要求 `status == "active"`；创建申赎口径较宽——status 不在 (active, draft) 才拒，draft 放行以支持首购确认时激活（[组合管理](#rule-portfolio)） | services/trade_service.py::create_trade; services/subscription_service.py::create_subscription; services/portfolio_service.py::close_portfolio |
| `PORTFOLIO_NOT_CLOSED` | 422 | `reactivate_portfolio`：组合 `status != "closed"`（draft / active）时不可重开 | services/portfolio_service.py::reactivate_portfolio |
| `PORTFOLIO_NOT_DELETABLE` | 409 | 删除组合时 `status` 不在 (draft, closed)（即 active；#820 扩围口径，closed 空壳可删、active 一律拒绝），`details.status` 回显当前状态 | services/portfolio_service.py::delete_draft_portfolio |
| `PORTFOLIO_NOT_FOUND` | 404 | 按 code 查不到 portfolio 行：快照 status / list / bulk-delete 端点与 recalculate-async 的组合前置校验（router 侧 `HTTPException` 404）；catch-up、generate-next、现金转移创建、现金更新的写入/列表/删除/参照值、现金流水聚合查询（#725，只读端点同码）（service 侧 `NotFoundError`）。注意单日 generate 的组合不存在不落本码，走 ValueError → `VALIDATION_FAILED`；纯读路径的聚合视图（#595/#672）刻意走通用 `NOT_FOUND`，与本码分工见该行 | routers/snapshots.py::recalculate_async; services/snapshot_service.py::catch_up_snapshots; services/cash_flow_service.py::list_cash_flows |
| `POSITION_NOT_FOUND` | 422 | 份额变动事件指向不存在的持仓行：① 确认平台级 `forced_adjustment` 时，`entitlement_date` 当日快照无 (product_code, market, platform_code) 持仓行（提前快失败，否则要到快照生成才炸）；② 快照生成应用窗口内 confirmed 事件时，该三元组键在持仓字典中不存在（LOF market 误填为典型），或键存在但命中的是现金行（`cash_amount IS NOT NULL`） | services/snapshot_service.py::_generate_portfolio_position; services/share_change_event_service.py::resolve_entitlement_shares |
| `POSITION_TABLE_PROTECTED` | 422 | POST / PUT / DELETE `/api/positions` 三端点无条件拒绝（handler 首行即抛，不读请求体、不查记录）：`portfolio_position` 是系统生成的快照表，现金修正须走 cash-position（`manual_market_value` 覆盖层），删快照走 `DELETE /snapshots/{portfolio_code}/{snapshot_date}` | routers/positions.py::create_position; ::update_position |
| `PRICE_NAV_MISMATCH` | 422 | 确认或预览确认场外净值型基金（product_type ∈ OEF/LOF 且 market ∈ CN_OTC/HK_MUTUAL）时显式传入 price，经 `quantize_nav` 归一到 4 位（ROUND\_HALF\_UP，#428）后与 T 日（`trade_date`）净值不等——手动价只作一致性校验，不参与计算也不覆盖净值，不传价则直接取净值。份额变动事件 `reinvest_dividend` 同口径（#744）：事件上非空的 `reinvest_nav` 与除息日净值归一后不等即拒绝，手填值不覆盖数据源净值，清空后由确认取数据源净值 | services/trade_service.py::calculate_confirm_preview; services/share_change_event_service.py::resolve_reinvest_nav |
| `PRODUCTS_PARAM_CONFLICT` | 422 | 列表过滤参数互斥（两处均显式 `http_status=422`）：调仓列表 `products`（逗号分隔 `code\|market` 多选）解析出非空项时又传了 product_code 或 market（判据为 `market is not None`）；份额变动事件列表 products 非空时又传了 product_code | services/trade_service.py::list_trades; routers/share_change_events.py::get_share_change_events |
| `PRODUCT_HAS_DEPENDENT_DATA` | 409 | 删除产品时任一依赖表仍有引用本 `(code, market)` 的行（#906 统一规则：任何产品未被引用才可删，CASH/IN_TRANSIT_* 系统虚拟产品不加额外保护也不给豁免）。判据按元数据派生复合外键引用表（trade / portfolio_position / share_change_event / price_record / dividend_method_config），另显式补查无 FK 的 `manual_market_value.product_code`；`details.dependencies` 给出表名→计数。校验后并发插入引用的竞态由 savepoint 内 delete+flush 捕获 IntegrityError 转本码兜底，消灭 MySQL 下未捕获 IntegrityError → 500（同族 `PORTFOLIO_HAS_DEPENDENT_DATA`，#820） | services/product_service.py::delete_product |
| `PRODUCT_INACTIVE` | 422 | `create_trade`：标的产品 `is_active=false`（#856 停用），买/卖同挡；只拦创建单点，存量 pending 的 confirm/cancel/PUT 与份额变动事件不受影响 | services/trade_service.py::create_trade |
| `PRODUCT_NOT_FOUND` | 404 | `resolve_product_market`：调用方省略 market，而按 product_code 查不到任何 Product 行（markets 集合为空）。省略 market 但命中多个市场走 `MARKET_AMBIGUOUS`；显式给了 `(code, market)` 却不存在时各入口抛 `NOT_FOUND`，不落本码 | services/product_service.py::resolve_product_market |
| `PRODUCT_REQUIRED` | 422 | 创建份额变动事件时 `product_code` 为空（falsy）——事件必须挂具体产品；基金级事件靠 `platform_code` 为空区分，不能省略产品 | services/share_change_event_service.py::create_share_change_event |
| `RECALCULATION_FAILED` | 500 | `POST /snapshots/recalculate` 的兜底 `except Exception`：ValueError 已被前一分支翻成 422 `VALIDATION_FAILED`，其余任何异常（逃出逐日 try 的 `BusinessError`、router 内 `db.commit()` 失败、DB/连接错误等）rollback 后统一 500。**逐日失败不走这里**——它们进 `results[].errors` 并以 200 返回；该端点无 `except BusinessError` 分支（generate/generate-next 有，领域异常原样上抛） | routers/snapshots.py::recalculate |
| `RECALC_JOB_CONFLICT` | 409 | `POST /snapshots/recalculate-async`：`submit_snapshot_recalc_job` 发现 sync_job 表已有 `job_type=snapshot_recalc` 且 `status ∈ (pending, running)` 的记录（同类型单 active 锁）抛 `ConflictError`，router 翻成 409 | routers/snapshots.py::recalculate_async |
| `SAME_PLATFORM` | 422 | `create_cash_transfer`：`from_platform == to_platform`，跨平台现金转移两端必须不同 | services/cash_transfer_service.py::create_cash_transfer |
| `SESSION_ABORTED` | —（非 HTTP 码：200 + `results[].errors` / `auto_confirmed` 条目） | auto_confirm 单条守护判定 DB session 不可恢复时写入的根因 code（#305/#419）：进守护前 `db.is_active` 为假；或守护内 savepoint 回滚自身失败、捕获 `PendingRollbackError`、`DBAPIError.connection_invalidated`、失败后 `is_active` 仍为假。重算逐日循环见到它即 break 并追加进 `results[].errors`（触发 router 整体 rollback），catch-up / 调度路径经 `auto_confirmed` 条目透传 | services/snapshot_service.py::_auto_confirm_guarded; ::recalculate_snapshots |
| `SHARES_CHANGE_ON_CASH_PRODUCT` | 422 | 事件标的为现金型/在途产品（按 product_code(+market) 查得 `product_type ∈ {CASH, IN_TRANSIT}`），且 `event_type` 属结构性份额类型（share_split / share_merge / bonus_share / reinvest_dividend，确认时必产生份额变动）或显式填了 `shares_change`；创建、PUT（按合并后值）、确认三处均校验。纯现金调整（`shares_change` 为空，如 #279 对 CASH 的现金修正）不触发 | services/share_change_event_service.py::_validate_product_allows_shares_change |
| `SNAPSHOT_DEPENDENCY` | 422 | 快照保护，须先删快照走级联回退（`details.from_date` = 需删除的起始日）。① **申赎/事件**：unconfirm 时确认日（申赎取 `confirm_date`、事件取 `ex_date`）及之后已有快照即拒；申赎侧 `check_snapshot=False`（快照删除级联自身调用）跳过。② **调仓（#493 组级）**：update/cancel/delete/unconfirm 时**组内任一腿**会计生效日（`confirm_date`，缺省 `trade_date`）及之后已有快照即拒，改日期时新值一并纳入保护。③ **调仓 confirm（#493）**：有效基金确认日 C 不晚于最新快照日即拒；买入需校正既有扣款腿时扣款日已被快照消费即拒。④ **分红应收/在途守卫（#743 再投资，#765 现金分红，#766 同日 `dividend_pending`）**：pending 事件设了 `share_confirm_date`（再投资应收）、为 `cash_dividend`（分红在途）、或为**同日 `dividend_pending`**（`event_type="dividend_pending"` 且 `entitlement_date == ex_date`，自 `ex_date` 起派生**无上界**现金在途），且 `ex_date` ≤ 最新快照日——该笔派生值已计入 `ex_date` 及之后的快照市值/在途，此时 update（豁免判据为**实际变更的字段**而非请求键集合——编辑弹窗恒发日期字段，按键集合判会让豁免在 UI 上不可达；故仅改 `notes`、或整对象重提交而值未变，均豁免）、cancel、delete 一律拒绝；**解除冻结**：先删除 `details.from_date`（= `ex_date`）及之后的快照。本守卫只约束 pending 事件；删除后最新快照日 < `ex_date`，守卫即不再命中（快照删除级联只会把 `entitlement_date == 被删快照日` 的 confirmed 事件退回 pending，不会改变本事件的状态），随后即可改/取消/删除。例外与边界：未设确认日的再投资、**非同日**不带到账日的现金分红不产生派生在途（后者由 pending 闸门自 `ex_date` 阻断快照、守卫不可达），仍由 pending 闸门阻断快照生成；同日 `dividend_pending` **不适用**此例外——其除息日快照由闸门特判放行、派生金额已烘焙进快照，故守卫对它生效，仅**确认/预览路径**在调用点跳过（确认即消化在途、写库金额与派生同源，不改变已生成快照；见[份额变动事件](#rule-event)）。unconfirm 走 ①（判键 `ex_date` 不变）。⑤ **现金更新（#976）**：`POST /positions/portfolio/{code}/cash-position`（新建或同日修改）与 `DELETE /positions/portfolio/{code}/cash-position/{platform_code}/{update_date}`（撤销）在 `value_date <= 最新快照日` 时一律拒绝（`details.from_date` = 该更新日、`snapshot_count` = 该日及之后快照张数），须先删除该日及之后的快照；校验在写前、失败零写入。现金更新不走①–④的级联回退，也不再存在「写入后重算」形态。 | services/subscription_service.py::unconfirm_single_subscription; services/trade_service.py::validate_group_snapshot_free; ::_require_date_not_snapshot_consumed; ::resolve_cash_leg_plan; services/share_change_event_service.py::_require_receivable_not_snapshotted; services/position_service.py::_assert_cash_override_writable |
| `SNAPSHOT_GENERATION_FAILED` | 500 | `POST /snapshots/generate` 与 `/generate-next` 的兜底 `except Exception`：`BusinessError` 已原样上抛交全局 handler、ValueError 已翻成 422 `VALIDATION_FAILED`，剩下的非预期异常（DB/连接错误、commit 失败等）rollback 后统一 500 | routers/snapshots.py::generate_snapshot; ::generate_next |
| `SNAPSHOT_NOT_CONTINUOUS` | 422 | 单日生成的连续性校验（`check_continuity=True`；重算逐日重建 bypass）：组合已有快照时，`target_date` 既不等于最新快照日（重建最新一日）也不等于最新快照日的下一交易日——早于最新日属单独重建中间快照、晚于属跳过交易日，两者都拒；零快照首次生成不受限 | services/snapshot_service.py::_validate_snapshot_continuity |
| `SNAPSHOT_REQUIRES_RECALCULATE` | 422 | 单日 generate 的「零快照失忆」守卫（#180）：组合无任何 `portfolio_value_snapshot`，且存在 `confirm_date < target_date` 的 confirmed 申赎或交易（`confirm_date` 为 NULL 的异常数据回退按 apply_date / trade_date 比较）——增量窗口无前序基线会退化为仅目标日，早期到账被静默漏掉，须改用 recalculate 从最早 `confirm_date` 逐日重建；目标日即最早到账日（`confirm_date == target_date`）不受影响 | services/snapshot_service.py::_validate_no_silent_history_gap |
| `SYNC_FAILED` | 500 | `POST /trading-calendar/sync`：Tushare 接口报错（`TushareAPIError`）或任何其他异常导致同步失败，两分支均 500（Tushare 未配置走 503 `DATA_SOURCE_NOT_CONFIGURED`，不落本码） | routers/trading_calendar.py::sync_trading_calendar |
| `TASK_ALREADY_RUNNING` | 409 | `POST /system/tasks/{code}/run`：`submit_task` 发现同一 `task_code` 已有 `status ∈ (pending, running)` 的执行记录（手动路径的单 active 锁，#714）抛 `ConflictError`，router 翻成 409。此前手动触发完全没有并发保护，连击会并发跑两份 nav_sync；调度侧 MySQL `GET_LOCK` 只挡调度不挡 HTTP | routers/tasks.py::run_task |
| `TASK_NOT_FOUND` | 404 | `run_task` 的派发表守卫（#406）：`task_code` 不在 `_TASK_DISPATCH` 覆盖的四个任务码（`nav_sync` / `snapshot_generate` / `trading_calendar_sync` / `log_cleanup`）内，`details.available_tasks` 回传可选集；**不建执行记录**——没执行过的任务不该有执行历史。经 `POST /system/tasks/{code}/run` 时通常由 router 的前置校验（查 `scheduled_task`）先命中，本码覆盖「任务表有行但派发表未覆盖」的漂移；#714 起手动触发在 `submit_task` 提交侧同样先判一次（未知码不建 `pending` 行） | services/task_runner.py::run_task; ::submit_task |
| `SYSTEM_PRODUCT_PROTECTED` | 422 | `update_product` 的系统虚拟产品守卫，两类触发：① **身份字段**——产品 code ∈ (CASH, IN_TRANSIT_BUY, IN_TRANSIT_SELL, IN_TRANSIT_DIVIDEND) 且本次更新**实际改变** `product_type` 或 `market` 的值（显式传原值不进门禁，`_validate_identity_change`）；② **停用**——`product_type ∈ (CASH, IN_TRANSIT)` 且传 `is_active=false`（#856，虚拟产品份额只由业务流程生成、不走 create_trade，停用会造成「已停用却仍在记账」误读） | services/product_service.py::_validate_identity_change; ::update_product |
| `TRANSFER_ALREADY_CANCELLED` | 422 | `cancel_cash_transfer`（#788）：转移组两腿均已 cancelled 时再调撤销——幂等拒绝、零写入、无第二次审计 | services/cash_transfer_service.py::cancel_cash_transfer |
| `TRANSFER_NOT_FOUND` | 404 | `confirm_cash_transfer`：按 (portfolio_code, transfer_group) 查不到 `product_code=CASH` 且 `status=pending` 的腿——组不存在或组内两腿已全部 confirmed（`NotFoundError` → 404）；`cancel_cash_transfer`（#788）：组不存在、两腿结构异常、或 `transfer_group` 以 `rebal_`/`sub_` 开头（调仓/申赎组不走转移撤销端点） | services/cash_transfer_service.py::confirm_cash_transfer; ::cancel_cash_transfer |
| `TRANSFER_NOT_READY` | 422 | `confirm_cash_transfer`：存在 pending CASH 腿，但其生效确认日（首条腿的 `confirm_date`，为空则取该腿 `trade_date` 的下一交易日）晚于今天——跨天转移尚未到账日，不允许提前确认（[现金转移的非对称状态](#rule-trade)） | services/cash_transfer_service.py::confirm_cash_transfer |
| `VALIDATION_FAILED` | 422（router 包装 ValueError）；逐日条目形态为 200 | 两形态同名：① generate / recalculate / generate-next 端点把下游 ValueError 翻成 422——组合不存在或非 active（`_validate_portfolio`）、目标日非交易日、依赖校验有 failed 项（纯 price_data 缺失走 `MISSING_NAV`、不落本码）、重算整区间静态预校验失败；② recalculate 逐日循环里 `validate_snapshot_dependencies` 出现 failed 项时写入 `results[].errors` 的 code（响应 200，随后 break、整体 rollback） | routers/snapshots.py::generate_snapshot; services/snapshot_service.py::recalculate_snapshots |

<a id="rule-precision"></a>
## 量化产生点清单

份额与金额统一 2 位小数、净值/市值/成本价 4 位小数、**三者均 ROUND\_HALF\_UP**、负数按绝对值对称（远离零进位，符合场外基金惯例），量化误差计入基金财产。**量化只发生在下列产生点**，读取/累加路径不量化；可用量闸门先量化再精确比较、无容差。每个精度各有唯一 helper，调用点不得写 `Decimal("0.01"/"0.0001")` 字面量——`quantize` 不传 `rounding=` 会走 Decimal 缺省的 HALF\_EVEN（#428 的教训：4 位口径曾静默漂移 7 处）。实现见 [quantize.py](../../backend/app/utils/quantize.py)，代表测试见 [test_quantize.py](../../backend/tests/unit/test_quantize.py)，其中 `TestFinancialQuantizationGuard` 检查财务范围内绕过统一 helper 的直接量化，边界数值测试另行验证舍入结果；范围与例外见[后端精度入口](../../backend/AGENTS.md#13-核心服务)。

* **份额产生点**（`quantize_shares`）：申购确认 `amount/nav`、调仓买入 `amount/price`、卖出与赎回的用户输入、份额事件的变动计算。

* **金额产生点**（`quantize_amount`）：卖出与赎回确认 `shares×nav`、买入金额与手续费的用户输入、申赎金额、现金分红 `cash_change`、`forced_adjustment` 用户填写、`manual_market_value` 写入、现金转移金额、trade PUT 直改。

* **净值/估值产生点**（`quantize_nav`，#428）：`_generate_portfolio_value_snapshot` 构造快照行的 `total_value` / `unit_price` / `unit_price_change_pct` / `in_transit_total`；`_generate_investor_holding` 的 `cost_per_share` 与 `market_value` / `total_cost` / `profit` 三列（#696，`total_cost` 由落库收口值 `cost_per_share` 派生、`profit` 为两收口值之差，见下）；`_generate_portfolio_position` 的产品持仓 `cost_price` 无本金额事件摊薄（#673，见[份额变动事件](#rule-event)）与**买入路径的加权平均 `cost_price`**、持仓 `market_value = 份额 × 净值`（#691）；以及**确认对账比较**——场外传入价与 T 日净值两侧归一到 4 位后精确比较（`PRICE_NAV_MISMATCH`，无容差）。

* **行情日涨跌产生点**（`quantize_nav`，#692）：`price_record.pct_change` 是**百分数**（1.2195 即 1.2195%），列标度 `Numeric(8,4)`，与快照的 `unit_price_change_pct` 同 helper 同标度但**语义不同**（后者是组合净值日变动），两列不得互相拷贝。产生点都在 `market_data_service`：`_normalize_raw` 收口上游透传值（场内 `pct_chg`、akshare 场外「日增长率」、港互认 `NAVCHGRT`），`_derive_otc_pct_change` 收口 tushare 场外（`market="CN_OTC"`）的就地推导 `(accum_d / accum_prev − 1) × 100`——上游 `fund_nav` 不给涨跌幅字段，基准取该产品更早的最近一条累计净值非空行（刻意不引交易日历）。存量由迁移 0020 回填，SQL 侧 `ROUND(…, 4)` 在 MySQL 上是 half-away-from-zero、与 `quantize_nav` 同模式，落值一致属**实测性质而非 MySQL 的文档保证**（`×100` 的声明标度只 8 位，服务端在 `ROUND` 时保留了更高内部精度；docker `mysql:8.4` 上 20 万组 4 位净值对 0 例分叉，最贴边界穿越对亦同值——证据与复测前提见迁移 0020 头注释，不可当逐位对账凭据），SQLite 的 `ROUND` 走二进制 float，末位可差一个单位，只影响本地/CI 的展示列。缺值、坏值与平盘 `0.0` 三者必须可区分：无基准或基准非正时保持 NULL，**不伪造 `0.00%`**；平盘日落 `0.0000`，折成 NULL 前端读作「无数据」。净负涨跌是真实下跌，与「净值为负是坏值」是两件事——**单价与涨跌各用各的写入判据**（#701）：`unit_price`/`accumulated_nav` 走判正的判据，`pct_change` 只判可用性，两类输入不共用一个「必须为正」；口径正文见[快照](#rule-snapshot)。`market_data_service` 暂不在 `TestFinancialQuantizationGuard` 的模块清单内，该文件的直接量化不由守卫拦截（维护者决定，纳入与否另议）。

* **列标度不是收口点**（#691）：写入路径须自行量化到列标度，不得把收口交给数据库方言。MySQL 在 INSERT 时按 `DECIMAL` 标度 half-away-from-zero 舍入，SQLite 不强制列标度——SQLAlchemy 把值存成二进制 float、读回时按列标度收口，而十进制半数存不进双精度，偏哪边逐值而定，同一份代码 + 同一份数据两侧可差一个末位（实测等份额两笔买入的 60 组构造 27 组分叉、2 位份额 × 4 位净值的 12 万组 2.5% 分叉）。生产（MySQL）落值恰好等于 `quantize_nav` 口径，来自驱动以 `repr()` 送字面量、服务端因此看到精确半数——是巧合不是保证，换驱动或列类型即静默漂移。`market_value` 逐行收口后 `total_value` 成为「Σ 行市值」而非「未收口乘积求和后一次舍入」，与读侧按行聚合（`holding_aggregation_service`、`/api/positions` 的持有收益）同口径；实测修复前**生产上这两者就已对不上**（`0.50×1.0001` 与 `200.10×1.0825` 两持仓：行市值之和 217.1084，组合市值 217.1083）。本条曾登记「尚未覆盖的同类写入点」——`_generate_investor_holding` 的 `market_value` / `total_cost` / `profit` 三列（`Numeric(15,4)`、按 `float()` 直写），#696 已收口覆盖：生产同形绑定路径实测（temp SQLite vs 本地 docker `mysql:8.4.11`，同 CI 镜像）`market_value` 2×4 形态 12 万组 1586 组分叉（1.32%，与 #691 的 2.5% 同量级、配比区间不同）、`total_cost` 现状形态（1~3 笔申购窗未收口商 × 2 位份额，商最长 28 位）0.63%、`profit` 差值形态 0.53%；其中 206+180 组 MySQL 落值 ≠ `quantize_nav(精确真值)` 是长小数经 `float()` 往返被 `repr()` 塌缩成较短半数字面量的**驱动侧失真**（服务端对其输入仍按 half-away 正确舍入——「巧合不是保证」正是指这类依赖），口径 A 收口后该形态消失、≤6 位取值域 12 万组实测 0 例不符。收口口径定为 `total_cost` 由落库收口值 `cost_per_share` 派生（行内自洽 `total_cost == quantize_nav(份额 × cost_per_share)`，模型注释即此语义；用未收口中间量则行内不一致随份额相对无界），`profit` 取两收口值之差、恒精确 4 位无需再量化（2 万组实测 0 分叉）。后果：MySQL 上窗口含申购且加权平均商非恰好 ≤4 位的行在重算时**合法换值**（`market_value` / `cost_per_share` 仍逐行不变），对账口径见 issue #696 收窄后的验收第 7 条。

* 估值口径（`market_value` / `total_value` / `unit_price` / `cost_per_share`）保持 4 位、不进现金账本；DB 字段精度收紧留作后续迁移。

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
