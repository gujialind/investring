---
rule_id: rule-cash-flow
authority: docs/reference/business-constraints.md#rule-cash-flow
load_when: backend/app/services/cash_flow_service.py, backend/tests/integration/test_cash_flows_api.py, backend/tests/integration/test_cash_flows_balance.py
invariants_test: backend/tests/integration/test_cash_flows_api.py::TestOverviewAndBreakdown, backend/tests/integration/test_cash_flows_balance.py::TestBalanceEqualsEngine, backend/tests/integration/test_cash_flows_balance.py::TestGroupReconciliation
---

# 规则单元：现金流水读侧（rule-cash-flow）

> 本切片持有 `rule-cash-flow` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-cash-flow)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

- **现金流水读侧口径**（#725，端点 `GET /api/portfolios/{code}/cash-flows` 复数）：一行 = 某平台现金账本的一笔变动，四类来源合并——CASH 腿（申赎 / 调仓配对 / 平台间转移，转移按腿拆两行）、平台级现金事件、手动更新可用现金。基金级父事件不出行（否则与其平台级子记录双计）；cancelled 腿排除（回退不是流水）；`platform_code IS NULL` 的 CASH 腿排除（现金按平台分账，无归属的行算不出平台日终余额也归不进构成）。**与既有 `/{code}/cash-flow`（单数，申赎汇总）并存、口径不同**，禁止混用或改名旧端点（破坏性变更）。`flow_type` 筛选值域固定 7 类（rebal_buy/rebal_sell/sub_buy/redeem/dividend/transfer/revalue）；现金调整（forced_adjustment）归 `dividend` 值域、标签按 `event_type` 区分（现金分红/现金调整），**不另立筛选档**。
- **流水的现金日 = 余额锚点日**（#725/#948）：卖出腿锚 `trade_date`、买入腿锚 `confirm_date`、事件锚有效现金日、更新锚 `value_date`——与可用现金时点口径逐字同源，故「平台日终余额」列**必须逐键等于标量可用现金计算(as_of=现金日, 该平台)**；批量入口只是同口径性能实现，不得另立第二套业务口径，否则详情对账块不可能闭合。**对账式是组级而非单笔级**：前日日终 + 同日同平台**全部已生效流量** = 日终；重估日以覆盖值替换该式（覆盖是绝对值，不参与求和）。「前日 + 本笔 = 日终」只在当日该平台恰好一笔且非重估日时成立，不得写成通用口径。前一交易日按现金日期去重后一次解析（日历覆盖不足返回空值，不因区间贴近日历起点整体失败）。方向按**账本口径**：申购的 CASH buy 腿 = 流入（投资人注资入账）、赎回的 CASH sell 腿 = 流出；按「申购 = 扣款」的基金视角反向标注会与余额列不闭合。金额 4 位原值直出、读侧不量化（量化职责见[量化产生点清单](../reference/business-constraints.md#量化产生点清单)），展示格式由前端承担。
- **流水的已生效/在途是派生两值**（`settled`/`in_transit`），不透出 raw `trade.status`：confirmed 且锚点日 ≤ 今天为已生效，否则在途（confirmed + 未来到账日在余额语义上仍是在途）。该口径**不等于**快照的 `IN_TRANSIT_*` 虚拟产品口径：后者买入侧含「现金已扣、基金腿未生效」，而那笔 CASH sell 腿在本视图是已生效行；两套判据不得互换。更新行金额是**绝对值不是增量**：两级流入/流出都排除、也不进在途（未生效的重估是「覆盖还没被快照吸收」而不是钱在路上），由 `is_override` 标记打断余额链。**更新行的 settled 判据与流量行不同**：取「已写入快照」（`value_date ≤ 今天` 且 `≤ 最新快照日`），未写入时标「待生效」+ note「该日尚无快照，生成当日快照后生效」；`status=in_transit` 会选中它，但它对 `overview.in_transit` 的金额贡献恒为 0——存量卡与筛选档在更新行上刻意不同源，不得据其一推另一。**更新行操作矩阵**（#976）：`baked=false` 给「修改」（同键 upsert，保存后仍一条记录）与「撤销」（二次确认后硬删除 + 审计，不可恢复）；`baked=true` 只给「详情」（只读）。已写入快照的更新日三个写动作都被服务端 422 拒绝，前端不得渲染修改/撤销。副标题「当日可用现金（更新前）」由批量排除该日更新的口径现算，不是写入时快照值。
- **流入/流出的两级排除与构成对账**（#725/#948）：组合级不含平台间转移两腿（内部搬运，不改组合现金总额），平台级含该平台转移腿；两级都不含手动更新行、不含在途行。按平台构成弹窗的行值 = 筛该平台时的四卡、合计 = 组合口径，故**行和与合计之差 = 区间内已生效的转移腿净额**（转出计、在途转入不计），该差必须显式命名，不得静默不平。流量卡对**筛选后全集**聚合（不是当页），存量卡（可用现金/在途）只随平台筛选切 scope、不随区间/类型/状态变化；「当日另有 N 笔」的 N 由后端按「解除类型筛选、保留区间/平台/状态」的同 (平台, 现金日) 组给出，前端不得按当页推断。`include_breakdown` 默认 `true` 保持旧契约；传 `false` 时字段存在但为 `null`，服务跳过构成计算。构成 rows 由后端按可用现金降序、同值按平台代码升序排列（#976），前端只消费不重排、合计行恒置最后。现金流水页主列表与同日钻取固定传 `false`，仅构成弹窗打开时独立请求完整构成；写操作失效缓存须同时覆盖列表、构成与同日查询。
- **流水的方向标签由后端给出**（#725）：`flow_type_label` 是读侧唯一方向文案来源，前端一律消费、**不按 `flow_type` 或申赎类型自行重算方向**（设计 mockup 的申赎方向标注是错的，不作基线）；页面视觉形态见[视觉规范](../design/visual-spec.md) §8 与 §12。**端点与页面单向消费**：现金流水页消费 `/cash-flows`，撤端点前必须先撤页面（#726/#727），端点不可在页面仍在时单独撤。
