---
rule_id: rule-subscription
authority: docs/reference/business-constraints.md#rule-subscription
load_when: backend/app/services/subscription_service.py, backend/app/routers/subscriptions.py, backend/tests/integration/test_subscriptions_create.py, backend/tests/integration/test_subscriptions_first_window.py, backend/tests/integration/test_subscriptions_lifecycle.py, backend/tests/integration/test_subscriptions_dedupe.py
invariants_test: backend/tests/integration/test_subscriptions_first_window.py::TestFirstWindowPricingAndGate, backend/tests/integration/test_subscriptions_create.py::TestSubscriptionCreate, backend/tests/integration/test_subscriptions_dedupe.py::TestSubscriptionDedupe
---

# 规则单元：申购赎回（rule-subscription）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-subscription)。

* 申购输入**金额**（份额 = 金额 / 申请日净值）；赎回输入**份额**（金额 = 份额 × 申请日净值）。

* **定价时间线**：申请日 T 必须是交易日，且其确认日（T+1）必须晚于最新快照日——T 日快照已生成后仍允许补录 `apply_date == T` 的申赎（T 日真实下单、收盘后快照才生成的场景），按 T 日净值计价、T+1 确认生效；T 日收盘生成快照定净值，T+1 确认仍按 **T 日申请日净值**计价，不是确认日净值。创建期“确认日晚于最新快照”和确认期“申请日已有快照”是同一时间线的两端。

* **确认日恒为申请日的下一交易日（T+1）**，创建时即写入，与产品 `confirm_days` 无关（后者只作用于调仓）；pending 记录的 `confirm_date` 是预计确认日。确认生成一条 `sub_{id}` 配对 CASH 腿，平台决定现金归属，不改变投资人份额不分平台的口径。

* **首窗判定**（#179）：确认时申请日无快照**且**不存在 `confirm_date <= apply_date` 的 confirmed 申购（等价于申请日零持仓、净值结构性恒 1.0）→ 按 1.0000 计价，申购份额等于金额、无需行情，覆盖首日多平台及分笔申购；已有资金到账却无申请日快照 → `NAV_NOT_AVAILABLE`（禁止回退旧净值或当前净值）。

* **乱序补录**（#180）：确认日早于组合 `started_at` → `CONFIRM_BEFORE_STARTED`（等于放行，以支持同日多平台申购）；乱序单 auto\_confirm 记 `auto_confirm_failed`，需手动按序处理。

* **创建期日期闸门**（#495）：记账不变量是确认日必须晚于最新快照日（`DATE_BEFORE_SNAPSHOT`）——快照增量窗口按 `confirm_date` 过滤，申请日更早的申赎其确认日必然落入已冻结区间、会静默漏记；`apply_date` == 最新快照日当天放行（恒 T+1 下两者等价，取对准真实不变量的表述）。调仓、现金转移、份额事件的同源闸门不在本次放宽范围，见各自章节。

* 申赎必填 `platform_code`（现金归属平台）；申请日快照要求按上述首窗判据处理，不以“是否第一笔申购”代替。

* **录入防重（#994 Phase A）**：同组合/投资人/平台/类型/申请日，且申购金额或赎回份额（均量化到 2 位）相同的 `pending`/`confirmed` 申赎，未传 `allow_duplicate` 报 `DUPLICATE_SUBSCRIPTION`（422，`details.existing_id` 指向已有记录）；`cancelled` 不阻塞重新录入。申购只比金额、赎回只比份额，两者不互相碰撞；并发竞态留给 Phase B（#997）的 `dedupe_key` 唯一索引。校验顺序沿用既有流程、查重在可用份额校验之后，故全额/接近全额赎回的同键重试可能先报 `INSUFFICIENT_SHARES` 而非重复错误，`allow_duplicate` 也不放宽真实可用份额上限。
