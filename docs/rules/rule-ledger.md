---
rule_id: rule-ledger
authority: docs/reference/business-constraints.md#rule-ledger
load_when: backend/app/models/investor_holding.py, backend/app/models/portfolio_value_snapshot.py, backend/app/models/portfolio_position.py, backend/app/services/snapshot_service.py, backend/app/services/subscription_service.py, backend/app/services/trade_service.py
invariants_test: backend/tests/integration/test_trades_in_transit_lifecycle.py::TestConservationWithFee, backend/tests/integration/test_subscriptions_create.py::TestUnconfirmSubscriptionSnapshotProtection
---

# 规则单元：双层账本（rule-ledger）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-ledger)。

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
