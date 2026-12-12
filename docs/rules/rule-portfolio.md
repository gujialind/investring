---
rule_id: rule-portfolio
authority: docs/reference/business-constraints.md#rule-portfolio
load_when: backend/app/services/portfolio_service.py, backend/app/routers/portfolios.py, backend/tests/integration/test_portfolios.py, backend/tests/integration/test_portfolio_delete.py, backend/tests/integration/test_ledger_kind_immutable.py, backend/tests/integration/test_subscriptions_first_window.py
invariants_test: backend/tests/integration/test_portfolios.py::TestPortfolioStatus, backend/tests/integration/test_portfolio_delete.py::TestStatusGate, backend/tests/integration/test_portfolio_delete.py::TestDependentDataGate, backend/tests/integration/test_portfolios.py::TestPortfolioDisplayConfig, backend/tests/integration/test_ledger_kind_immutable.py::TestKindImmutable
---

# 规则单元：组合管理（rule-portfolio）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-portfolio)。

* 创建为 draft，首次申购确认置 active；active 可 close 为 closed，closed 可 reactivate。**close 只对 active 开放**（#820）——draft 直接关闭会绕过生命周期，应走删除；已关闭组合禁止申赎/调仓、允许查历史。
* **误建组合的清理**（#820）：只有「`status ∈ {draft, closed}` **且** 全部依赖表计数为 0」的空壳可由管理员物理删除（`DELETE /api/portfolios/{code}`，记审计）。两条件缺一不可：unconfirm 首笔会让 active 退回 draft 但申赎行仍在，只信 status 会误删有账务组合。active 一律拒绝；不软删、不级联，删除后同 code 可重建。
* **started_at** 为现存 confirmed 申购的最小 confirm_date（#180），代表到账事实；确认时为空则写入，unconfirm 后重算最小值，close/reactivate 不改。无 confirmed 申购且 active 时回退 draft，closed 不回退（关闭是用户意图）。
* 组合无份额列，总份额只在每日快照 `total_shares`。
* **auto_snapshot_enabled**（#156）默认 False、opt-in，只约束自动任务，不影响手动生成/重算。**display_config**（#144/#915）存持仓明细二级组合键的维度子集覆盖，入库按 `region→style→size→segment` 全序归一，仅存显式覆盖项；NULL=默认子集表（股票/债券 `region,segment`、商品 `segment`、现金空=平铺）。组合键按 code 元组分组、name 以「·」拼接（无空格），变更另立决策。读侧脏值回退默认子集；下游多值须拆分逐项校验。页面级 `?sub=` 是视图状态，不写回 display_config、不加浏览器存储；覆盖含未登记维整条失效。「默认」=跟随组合 `display_config` 或默认子集表；取消最后一维=移除该大类覆盖回默认（#915 Q8，禁止空子集/强制平铺）；单值=单元素子集，单维子集与原单维分组等价（#915 BA3）。
* **组合类型 kind**（#905）：`nav`=净值型（默认，存量回填）/ `ledger`=平台市值台账型。创建期指定、**创建后不可改**（update 白名单排除；raw body 传 `kind`/`owner_investor_code` 即 422 `INVALID_PARAM`）；台账型必填 `owner_investor_code`（非份额归属）、净值型禁填；台账型经 `POST /portfolios/{code}/activate` 手动激活：仅 `draft` 可激活为 active，非 draft 拒绝 `INVALID_STATUS`，`started_at` 写激活日；其净值型专属写入口由 `assert_nav_portfolio` 拒绝（`PORTFOLIO_KIND_NOT_ALLOWED`），不进自动快照轮。台账型绩效与台账表口径见[台账型组合](../reference/business-constraints.md#rule-ledger-portfolio)。
* 删除投资人保护见[投资人与份额](../reference/business-constraints.md#rule-investor)。

* 生命周期四类拒绝：①关闭时仍有 pending 申赎/调仓；②重复关闭或对非 `closed` 重开；③对非 active（含 draft）关闭；④删除 active 或依赖未清零（`details.dependencies` 给表名与计数）（#820）。错误码、HTTP 状态与细节见[错误码总表](../reference/business-constraints.md#错误码总表)。

* 持仓表禁止手动 CRUD，现金修正走 `cash-position` 覆盖层（见[现金更新](./rule-cash-override.md)）。
