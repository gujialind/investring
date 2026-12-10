# 服务切片：subscription_service.py

> 本切片持有 `backend/AGENTS.md` §1.3 中该条目的完整实现说明（#1061 Phase 2 第 4 条）。
> 入口仍在 [backend/AGENTS.md](../AGENTS.md) §1.3，业务规则正文仍在 [申赎](../../docs/reference/business-constraints.md#rule-subscription)、[组合管理](../../docs/reference/business-constraints.md#rule-portfolio)与[生命周期](../../docs/reference/business-constraints.md#rule-lifecycle)；
> 本文件不复制业务规则，只持实现侧的机制、边界与例外。

* **`subscription_service.py`**：定价见[申赎](../../docs/reference/business-constraints.md#rule-subscription)，激活见[组合管理](../../docs/reference/business-constraints.md#rule-portfolio)。unconfirm 重算期望 confirm_date 而非置 None，防 SQL NULL 比较漏过 pending 检查。
  - 不恢复申购 unconfirm 前的现金守卫（#203：曾阻断快照级联产生孤儿），消费点防线见[生命周期](../../docs/reference/business-constraints.md#rule-lifecycle)；存量负现金经 status 的 negative_cash_platforms 暴露。
