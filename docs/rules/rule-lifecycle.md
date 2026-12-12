---
rule_id: rule-lifecycle
authority: docs/reference/business-constraints.md#rule-lifecycle
load_when: backend/app/services/subscription_service.py, backend/app/services/trade_service.py, backend/app/services/cash_transfer_service.py, backend/tests/integration/test_trades_lifecycle.py, backend/tests/integration/test_subscriptions_lifecycle.py
invariants_test: backend/tests/integration/test_trades_lifecycle.py::TestUpdateDeletePairedSync, backend/tests/integration/test_subscriptions_lifecycle.py::TestSubscriptionUpdate, backend/tests/integration/test_cash_transfers_cancel.py::TestCancelGuards
---

# 规则单元：生命周期通用错误码（rule-lifecycle）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-lifecycle)。

交易、申赎、事件共用 pending/confirmed/cancelled：confirm 计算待定量并生成配对记录；unconfirm 回 pending；cancel 仅允许 pending，confirmed 不可直接改删、须先 unconfirm。#788 唯一例外：跨平台现金转移组经 `cancel_cash_transfer` 可撤销 confirmed 两腿，逻辑取消（两腿置 cancelled、保留 trade 行、记审计）而非物理删除；组级快照保护与转入平台现金守卫（金额减回，不足 `INSUFFICIENT_CASH` 阻断）照旧。

- **配对腿并非无条件同状态或同 trade_date**（#493）；调仓矩阵、日期与备注例外见[调仓规则](rule-trade-leg.md)。申赎 unconfirm 物理删除配对 CASH 腿。
- **净值稳定性**：申购、赎回、现金分红、份额拆分/合并不改净值，调仓可能改变净值。
- **负现金两道防线**：unconfirm 无前置现金守卫；赎回确认校验平台可用现金、快照生成拒绝负 CASH（`NEGATIVE_CASH`）。

* 已 confirmed 的 trade/subscription 直接 PUT → `CANNOT_MODIFY_CONFIRMED`；DELETE → `CANNOT_DELETE_CONFIRMED`（须先 unconfirm）。#493 窄例外：**notes-only** 对 pending/confirmed 放行（非会计更新）；**confirmed 卖出**额外开放 `cash_confirm_date`（见「调仓交易」）。

* **三态状态门 `INVALID_STATUS`**：confirm 与预览要求 `pending`、cancel 要求 `pending`、unconfirm 要求 `confirmed`、PUT 拒绝 `cancelled`。**不对称**：份额变动事件 PUT 只拒 `confirmed`（`cancelled` 放行），与调仓/申赎不同。**预览三条路径同码**（#424）：申赎/调仓/事件均抛同一码。逐站点见[错误码总表](../reference/business-constraints.md#错误码总表)。

* 场内 trade cancel → `CANNOT_CANCEL_EXCHANGE`。

* **快照保护**（#493 组级）：unconfirm/cancel/delete/update 时，**组内任一腿**的会计生效日（`confirm_date`，缺省 `trade_date`）及之后已有组合快照 → `SNAPSHOT_DEPENDENCY`（`details.from_date` = 需删除的起始日）；申赎按自身确认日、事件按 `ex_date`。#743：设 `share_confirm_date` 的 pending 再投资，派生应收进入快照（`ex_date` ≤ 最新快照日）后，改（豁免判据为**实际变更字段**：仅改 notes 或整对象重提交且值未变，不影响派生应收）/取消/删除同样拒绝。#765 同款守卫扩展到 pending 现金分红：派生在途进入快照后同样冻结（不带到账日的分红无在途区间、pending 闸门自 `ex_date` 阻断快照，守卫不可达）。confirm 侧保护**有效基金确认日 C**（C 及之后有快照即拒）；买入待校正扣款腿保护其扣款日。

* 要求交易日的业务日期落在非交易日 → `NON_TRADING_DAY`（事件权益登记日/除息日/再投资份额确认日用专用码，#743）；现金分红 `cash_pay_date` 允许非交易日，见[交易日例外](rule-trading-day.md)。

* 快照生成对 CASH `cash_amount < 0` 硬阻断 → `NEGATIVE_CASH`。
