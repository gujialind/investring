---
rule_id: rule-subscription
authority: docs/reference/business-constraints.md#rule-subscription
load_when: backend/app/services/subscription_service.py, backend/app/routers/subscriptions.py
invariants_test: backend/tests/integration/test_subscriptions_first_window.py::TestFirstWindowPricingAndGate, backend/tests/integration/test_subscriptions_create.py::TestSubscriptionCreate, backend/tests/integration/test_subscriptions_dedupe.py::TestSubscriptionDedupe
---

# 规则单元：申购赎回（rule-subscription）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-subscription)。

* 申购输入**金额**（份额 = 金额 / 申请日净值）；赎回输入**份额**（金额 = 份额 × 申请日净值）。

* **定价时间线**：申请日 T 必须是交易日，且确认日（T+1）晚于最新快照日——T 日快照已生成后仍允许补录 `apply_date == T`（收盘后快照才生成），按 T 日净值计价、T+1 确认生效，不是确认日净值。

* **确认日恒为申请日下一交易日（T+1）**，创建时即写入，与产品 `confirm_days` 无关（后者只作用于调仓）；pending 的 `confirm_date` 是预计确认日。生成 `sub_{id}` 配对 CASH 腿，平台决定现金归属，不改变投资人份额不分平台的口径。

* **首窗判定**（#179）：确认时申请日无快照**且**无 `confirm_date <= apply_date` 的 confirmed 申购（等价于申请日零持仓、净值恒 1.0）→ 按 1.0000 计价，份额等于金额、无需行情，覆盖首日多平台及分笔申购；已有资金到账却无申请日快照 → `NAV_NOT_AVAILABLE`（禁回退旧/当前净值）。

* **乱序补录**（#180）：确认日早于组合 `started_at` → `CONFIRM_BEFORE_STARTED`（等于放行）；乱序单 auto\_confirm 记 `auto_confirm_failed`，需手动按序处理。

* **创建期日期闸门**（#495）：确认日必须晚于最新快照日（`DATE_BEFORE_SNAPSHOT`）——增量窗口按 `confirm_date` 过滤，申请日更早的确认日会静默漏记；`apply_date` == 最新快照日当天放行。

* 申赎必填 `platform_code`（现金归属平台）；申请日快照按首窗判据，不以“是否第一笔申购”代替。

* **录入防重（#994/#997）**：同键重复报 `DUPLICATE_SUBSCRIPTION`（`details.existing_id` 指向原记录），`cancelled` 不阻塞重录。普通创建由版本化自然键哈希 `dedupe_key` 和唯一索引兜底并发；`allow_duplicate=true` 与未回填的历史行保持 NULL，NULL 行不因 PUT 自动升级。取消时清空 key，确认/反确认保留；物理删除后可重建。PUT 不另做主动查重，但已托管 key 的行按合并终值重算，撞其他活跃行时返回同一重复码，字段更新与审计整体回滚。**顺序与上限**：查重在可用份额校验后，全额赎回的同键重试可能先报 `INSUFFICIENT_SHARES` 而非重复错误；`allow_duplicate` 不放宽真实可用份额上限。

以上错误码的逐码触发条件见[错误码总表](../reference/business-constraints.md#错误码总表)。
