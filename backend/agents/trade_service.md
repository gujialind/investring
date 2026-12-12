# 服务切片：trade_service.py

> 本切片持有 `backend/AGENTS.md` §1.3 中该条目的完整实现说明（#1061 Phase 2 第 4 条）。
> 入口仍在 [backend/AGENTS.md](../AGENTS.md) §1.3，业务规则正文仍在 [调仓](../../docs/reference/business-constraints.md#rule-trade)与[生命周期](../../docs/reference/business-constraints.md#rule-lifecycle)；
> 本文件不复制业务规则，只持实现侧的机制、边界与例外。

* **`trade_service.py`**：完整操作矩阵见[调仓](../../docs/reference/business-constraints.md#rule-trade-leg)与[生命周期](../../docs/reference/business-constraints.md#rule-lifecycle)，不以两腿同状态假设替代规则。
  - `sync_transfer_group` 是同步单点；编辑日期 `propagate_dates=True` 时买入扣款跟随 T，不传播 confirm_date、不制造 pending 调仓 CASH 腿。组号须在 flush 前分配；确认的 `validate_confirm_cash_leg` 在 setattr 前只读校验，实际写腿由 `_apply_confirm_cash_leg` 执行。
  - `compute_confirm_plan` 组合 `calculate_confirm_preview` 与 `resolve_cash_leg_plan`，preview/confirm 共用；`validate_group_snapshot_free(extra_dates=...)` 供改删回退复用，现金加回由 `validate_buy_cash_with_addback` 单点处理。
  - `build_paired_cash_leg_map` 按组合/组号批量取反向 CASH 腿，不得受列表 status/platform/分页筛选截断，`cash_platform_code` / `cash_confirm_date` 由它派生。#719 的 `build_paired_leg_map` 是它的**双向推广**（键 = 锚点行 `trade.id`，返回同组另一条腿，方向不限）：只读、不并行进 `items`，故 `total`/分页/排序键不变；组内行数 ≠ 2 整体跳过（宁可不补也不猜），`sub_` 申赎腿天然落在该分支返回 None。两者并存不互写，接线在 `routers/trades.py`（list 与单对象 GET 同形填充，#789；preview 恒 null），守门 [test_trades_paired_leg.py](../tests/integration/test_trades_paired_leg.py)。
  - **现金转移（实现位于 [`cash_transfer_service.py`](../app/services/cash_transfer_service.py)；业务规则正文见[调仓](../../docs/reference/business-constraints.md#rule-trade-leg)「跨平台现金转移」与[生命周期](../../docs/reference/business-constraints.md#rule-lifecycle)的 #788 例外，本切片只记实现）**：`list_cash_transfers` 的 `cross_day` 派生按买入腿 `confirm_date > 卖出腿 trade_date`（#787）；`create_cash_transfer` 写入两腿前按 `transfer_date` 校验转出平台可用现金（不足抛 `INSUFFICIENT_CASH`）；`confirm_cash_transfer` 只确认组内仍 pending 的 CASH 腿；`cancel_cash_transfer` 整组撤销，两腿先 `with_for_update()` 行锁再校验（与 `routers/trades.py` 生命周期端点同口径，#788 评审）——否则并发双撤销可各自通过状态校验而落重复审计。
