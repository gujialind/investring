---
rule_id: rule-lifecycle
authority: docs/reference/business-constraints.md#rule-lifecycle
load_when: backend/app/services/subscription_service.py, backend/app/services/trade_service.py, backend/app/services/cash_transfer_service.py, backend/tests/integration/test_trades_lifecycle.py, backend/tests/integration/test_subscriptions_lifecycle.py
invariants_test: backend/tests/integration/test_trades_lifecycle.py::TestUpdateDeletePairedSync, backend/tests/integration/test_subscriptions_lifecycle.py::TestSubscriptionUpdate, backend/tests/integration/test_cash_transfers_cancel.py::TestCancelGuards
---

# 规则单元：生命周期通用错误码（rule-lifecycle）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-lifecycle)。

交易、申赎、事件共用 pending / confirmed / cancelled：confirm 计算待定量并生成配对记录；unconfirm 回到 pending；cancel 仅允许 pending，confirmed 不可直接改删、须先 unconfirm。**唯一例外**（#788）：跨平台现金转移组经专用 `cancel_cash_transfer` 端点可撤销 confirmed 两腿——转错平台/金额填错/重复转移的正式撤销通道，逻辑取消（两腿置 cancelled、保留 trade 行、记审计）而非物理删除，组级快照保护与转入平台现金守卫（撤销后金额从转入平台可用现金减回，不足 `INSUFFICIENT_CASH` 阻断）照旧。

- **配对腿并非无条件同状态或同 trade_date**（#493）；调仓组级操作矩阵、日期与备注例外见[调仓规则](rule-trade-leg.md)。申赎 unconfirm 物理删除配对 CASH 腿。
- **净值稳定性**：申购、赎回、现金分红、份额拆分/合并不改变净值，调仓可能改变净值。
- **负现金两道防线**：unconfirm 不设前置现金守卫；消费点由赎回确认校验平台可用现金、快照生成拒绝负 CASH 余额（`NEGATIVE_CASH`）。

* 已 confirmed 的 trade/subscription 直接 PUT → `CANNOT_MODIFY_CONFIRMED`；直接 DELETE → `CANNOT_DELETE_CONFIRMED`（须先 unconfirm）。#493 的两个窄例外：**notes-only** 对 pending/confirmed 一律放行（非会计更新）；**confirmed 卖出**额外只开放 `cash_confirm_date`（见「调仓交易」节）。

* **三态状态门的通用拒绝码 `INVALID_STATUS`**（与上条是同一次 dispatch 的兄弟分支）：confirm 与确认预览要求 `pending`、cancel 要求 `pending`、unconfirm 要求 `confirmed`、PUT 拒绝 `cancelled`。**不对称点**：份额变动事件的 PUT 只拒 `confirmed`（`cancelled` 事件放行），与调仓/申赎不同。**确认预览的三条路径同码不同层**（#424）：申赎 preview 走子类 `InvalidStatusError`、调仓 preview 在 router 抛 `HTTPException`、事件 preview 由 service 抛同码 `BusinessError`（与事件 confirm 共用同一句常量消息）。逐站点触发条件见下文错误码总表。

* 场内 trade cancel → `CANNOT_CANCEL_EXCHANGE`。

* **快照保护**（#493 起为**组级**口径）：unconfirm/cancel/delete/update 时，**组内任一腿**的会计生效日（`confirm_date`，缺省 `trade_date`）及之后已有该组合快照 → `SNAPSHOT_DEPENDENCY`（`details.from_date` = 需删除的起始日）；申赎仍按自身确认日（事件按 `ex_date`）。#743 扩展：设了 `share_confirm_date` 的 pending 再投资事件，其派生应收一旦进入快照（`ex_date` ≤ 最新快照日），改（豁免判据为**实际变更的字段**：仅改 notes、或整对象重提交而值未变，均不影响派生应收）/取消/删除同样拒绝，处置形态与组级口径一致（先删快照）。**#765 同款守卫扩展到 pending 现金分红**：其派生在途进入快照（`ex_date` ≤ 最新快照日）后同样冻结改/取消/删除（不带到账日的现金分红没有在途区间、pending 闸门自 `ex_date` 阻断快照，守卫对其天然不可达）。confirm 侧保护**有效基金确认日 C**（C 及之后有快照即拒）；买入待校正的扣款腿则保护其扣款日。

* 要求交易日的业务日期落在非交易日 → `NON_TRADING_DAY`（事件权益登记日/除息日/再投资份额确认日使用各自专用码，#743）；现金分红 `cash_pay_date` 允许非交易日，见[交易日例外](rule-trading-day.md)。

* 快照生成对 CASH `cash_amount < 0` 硬阻断 → `NEGATIVE_CASH`。
