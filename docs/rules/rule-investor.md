---
rule_id: rule-investor
authority: docs/reference/business-constraints.md#rule-investor
load_when: backend/app/models/investor_holding.py, backend/app/services/position_service.py, backend/app/services/subscription_service.py, backend/app/routers/investors.py, backend/app/services/snapshot_service.py
invariants_test: backend/tests/integration/test_positions.py::TestInvestorAvailableShares, backend/tests/unit/test_snapshot_service.py::TestInvestorHoldingDerivedFields, backend/tests/integration/test_investors.py::TestInvestorCRUD
---

# 规则单元：投资人与份额（rule-investor）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-investor)。

- 份额记在 `investor_holding`，唯一约束 `(portfolio, investor, snapshot_date)`；**投资人份额不分平台**，平台只决定现金归属，确认后与投资人不再关联。
- 份额只因申赎变化；产品/平台维度的份额事件不并入投资人账本，分红再投资只改成分基金份额。
- 市值 = 份额 × 组合净值。投资人成本价 `investor_holding.cost_per_share` 首次取组合净值，后续为 `(old×cost + new×price)/(old + new)`；产品持仓的 `portfolio_position.cost_price` 是另一套口径，见[份额变动事件](../reference/business-constraints.md#rule-event)。
- 可用份额必须实时计算（#277），不能只读快照冻结份额，见[可用量口径](../reference/business-constraints.md#可用量口径)。份额为 0 才能删除投资人，不支持强制物理删除。
- `investor_holding.profit` 读作「持仓收益」（当前在手份额浮动盈亏，赎回时成本价不变、总成本随份额等比缩小，已落袋盈亏不含在内），与 #598「累计收益」（全历史净流量，投资人粒度见[累计收益](../reference/business-constraints.md#rule-cumulative-profit)）两口径并列展示、列头用词不得互换；未计算（历史 NULL）显示 `--`。
