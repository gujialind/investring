---
rule_id: rule-cash
authority: docs/reference/business-constraints.md#rule-cash
load_when: backend/app/services/position_service.py, backend/app/services/snapshot_service.py, backend/app/models/manual_market_value.py, backend/tests/integration/test_trade_cash_check.py, backend/tests/integration/test_ledger_cash_isolation.py, backend/tests/integration/test_snapshot_negative_cash.py
invariants_test: backend/tests/integration/test_trade_cash_check.py::TestNoSnapshotOverBuyBlocked, backend/tests/integration/test_ledger_cash_isolation.py::TestCashIsolation, backend/tests/integration/test_snapshot_negative_cash.py::TestGenerateNegativeCashBlock
---

# 规则单元：平台与现金账本（rule-cash）

> 本切片持有 `rule-cash` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-cash)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

现金按平台分账，变动必须显式记录，不从申赎/调仓隐式反推。

| 来源 | 记录 | 关联与生效 |
| --- | --- | --- |
| 申赎/调仓/转移 | trade 的 CASH 腿 | transfer_group 关联 |
| 现金分红等事件 | share_change_event | cash_change，按有效现金日（effective 日期）生效：现金分红取 cash_pay_date，NULL 回退 ex_date；其他事件仍取 ex_date |
| 手动更新 | manual_market_value | 按 (组合, 平台, 日期) 绝对替换当日可用现金，不进 trade/event；同键一天一条，同日提交为原地更新并记审计；**更新日已写入快照（`value_date <= 最新快照日`）即冻结**（`SNAPSHOT_DEPENDENCY`，须先删该日及之后快照）；晚于最新快照日的更新待生效。金额闸门、参照值与操作矩阵见[现金更新](rule-cash-override.md) |

下表中 T 为下单日、C 为基金确认日、A 为现金到账日。

| 操作 | CASH 腿 | transfer_group |
| --- | --- | --- |
| 申购确认 | 1 条 buy，直接 confirmed | `sub_{subscription.id}` |
| 赎回确认 | 1 条 sell，直接 confirmed | `sub_{subscription.id}` |
| 基金买入 | 创建即 CASH sell confirmed，现金日 T；基金腿 pending | `rebal_{uuid}` |
| 基金卖出 | 创建时无 CASH 腿；确认时 CASH buy confirmed，trade_date=C、confirm_date=A | `rebal_{uuid}` |
| 跨平台转移 | CASH sell + CASH buy | `{uuid}` |

- **CASH 腿日期不变量**（#493）：任一 CASH 腿恒有 `trade_date <= confirm_date`（读侧可依赖的**数据不变量**；同日或正常顺序偏离均为合法形态）。该不变量由申赎确认、调仓配对腿、跨平台转移**三处独立写入方**分别成立，**并无共用闸门**——调整日期校验规则须逐一排查三处。
- **可用现金实时计算**：快照基线 + 增量；无快照则基线为 0、全量流水各计一次（#515）。流出 sell 的资金承诺锚定下单日 trade_date（pending/confirmed 均计）；流入 buy 须 confirmed 且 confirm_date ≤ T 才计。pending 卖出不增加可用现金，不足时须先卖后买两步操作（#70/#78）。自身扣款加回见[可用量口径](../reference/business-constraints.md#可用量口径)。
- **跨平台转移防重**（#996 Phase A）：创建时按 `(组合, 转出平台, 转入平台, 转移日, 量化到分的金额)` 查同组 CASH sell/buy，命中未全部撤销的组且未传 `allow_duplicate` 时返回 `DUPLICATE_CASH_TRANSFER`；方向为有序对，`cross_day` 与备注不参与键。**只有同组两腿都 `cancelled` 才不阻塞**；sell cancelled + buy 活跃等异常半取消组仍按活跃处理。查重在金额校验之后、可用现金校验之前，因此首笔已扣款后的同键重试先提示重复；日期/快照冻结校验仍在其前，`allow_duplicate` 不豁免验资。同日同额的即时与跨天转移会互判重复，前端展示两者到账形态并由用户显式放行。#997 由 sell 腿的版本化哈希 `dedupe_key` 与唯一索引兜底并发，buy 腿恒为 NULL；`allow_duplicate=true` 行和未回填历史行也保持 NULL。专用取消与通用 `cancel_trade` 都只在裸 CASH 组双腿均 `cancelled` 时释放 sell key，半取消组不释放；`rebal_`、`sub_` 组不使用本键。
- **CASH 腿来源受限**：仅申赎、基金调仓配对、跨平台转移三条路径生成，均预置 transfer_group；该列 NOT NULL，REST 禁止直接创建 CASH 交易。
- **快照现金行**按 `cash_amount IS NOT NULL` 判定（CHECK 保证与 shares 恰有其一），不看产品类型字符串，CASH 与在途均适用。**交易 CASH 腿**则按 `product_code == "CASH"` 判定；不能将两种数据对象的判据混用。现金腿自身**无份额、无净值语义**（`shares` 恒 NULL、`price` 恒为记账单位 1、`fee` 恒 0，`amount = actual_amount` = 真正进出账户的现金）：读侧不得把它渲成「份额 @ 净值」形态（`1.0000` 会伪装成净值型产品），现金行的来源与去处按[调仓](../reference/business-constraints.md#rule-trade-read)的配对腿读侧口径取。
- 市值 = Σ(场内份额 × 收盘价) + Σ(场外份额 × 净值) + Σ(现金行 cash_amount)；净值 `unit_price = total_value / total_shares`（4 位），在途合计另记 `portfolio_value_snapshot.in_transit_total`。
