---
rule_id: rule-portfolio
authority: docs/reference/business-constraints.md#rule-portfolio
load_when: backend/app/services/portfolio_service.py, backend/app/routers/portfolios.py, backend/tests/integration/test_portfolios.py, backend/tests/integration/test_portfolio_delete.py, backend/tests/integration/test_ledger_kind_immutable.py, backend/tests/integration/test_subscriptions_first_window.py
invariants_test: backend/tests/integration/test_portfolios.py::TestPortfolioStatus, backend/tests/integration/test_portfolio_delete.py::TestStatusGate, backend/tests/integration/test_portfolio_delete.py::TestDependentDataGate, backend/tests/integration/test_portfolios.py::TestPortfolioDisplayConfig, backend/tests/integration/test_ledger_kind_immutable.py::TestKindImmutable
---

# 规则单元：组合管理（rule-portfolio）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-portfolio)。

* 创建为 draft，首次申购确认置 active；active 可 close 为 closed，closed 可 reactivate。**close 只对 active 开放**（#820）——draft 不经激活直接关闭会绕过生命周期，应走删除而不是 close。已关闭组合禁止申赎/调仓、允许查历史。
* **误建组合的清理**（#820，扩围口径由维护者 2026-11-05 定案）：只有「`status ∈ {draft, closed}` **且** 全部依赖表计数为 0」的空壳可由管理员物理删除（`DELETE /api/portfolios/{code}`，记审计）。两个条件缺一不可：撤销首笔确认会把 active 退回 draft 而申赎行仍在，只信 status 会删掉有历史账务的组合；closed 同理，注册后未清账的组合靠依赖计数拦下。active 一律拒绝，不提供「先 close 再删」之外的清理旁路（close 本身即正常生命周期动作）；不做软删除、不做级联删除，删除成功后同 code 可立即重建。
* **started_at** 为现存 confirmed 申购的最小 confirm_date（#180），代表到账事实、与激活轮次正交。确认时在 started_at 为空时写入（覆盖空组合 reactivate 后首购）；unconfirm 后重算最小值，close/reactivate 不修改。无 confirmed 申购且状态 active 时回退 draft，closed 不回退——关闭是用户意图，级联删快照只是数据修复。
* 组合自身无份额列，总份额只在每日 `portfolio_value_snapshot.total_shares`。
* **auto_snapshot_enabled**（#156）默认 False、opt-in，只约束自动任务，不影响手动生成/重算。**display_config**（#144/#915）保存持仓明细二级组合键的**维度子集**显式覆盖项：值为逗号分隔维度名（如 `{"ASSET_STOCK": "region,segment"}`），单值天然兼容为单元素子集；入库按固定全序 `region→style→size→segment` 归一（顺序无语义），仅存显式覆盖项，NULL=默认子集表（股票/债券 `region,segment`、商品 `segment`、现金空=平铺）。子集收窄为单维时分组结果与单维分组完全一致；组合键按 code 元组分组、按 name 以「·」拼接显示（两侧无空格），分隔符与全序是存量观感契约，变更须另立决策。读侧对历史脏值防御回退默认子集（不抛错）；**下游消费方不得沿用「value ∈ 该大类登记维度集合」的单值判据**——多值串须拆分后逐项校验（写侧 `validate_display_config` 已按子集校验）。**页面级临时切换（#915 B2）**：持仓明细「按产品」视图各大类分区头下的切换 chip 行可临时改该大类入选子集（单维快捷切换与多选直切子集为同一交互），经 URL `?sub=` 参数持久化（视图状态，与 `?view=` 先例同构），**不写回 display_config、不新增浏览器存储/个人偏好**；「默认」项 = 跟随组合配置/默认子集，取消最后一维同义（不支持强制平铺）；覆盖含规则未登记维时整条失效回退（与读侧脏值同语义）。
* **组合类型 kind**（#905）：`nav`=净值型（默认，存量回填）/ `ledger`=平台市值台账型。创建期指定、**创建后不可改**（update 白名单排除 + raw body 显式拒绝 `INVALID_PARAM`）；台账型必填 `owner_investor_code`（组合级归属投资人，非份额关系）、净值型禁填。台账型经 `POST /portfolios/{code}/activate` 手动激活（draft→active，绕开申购激活路径，`started_at` 写激活日）；其净值型专属写入口（申赎/调仓/现金转移/份额事件/快照生成/现金覆盖/分红配置）由单点闸门 `assert_nav_portfolio` 拒绝（`PORTFOLIO_KIND_NOT_ALLOWED`），且不进自动快照轮（`task_runner` 过滤 `kind=='nav'`）。台账型绩效按类型分流：PR1 维持返 empty，PR2 起提供区间收益与年化（XIRR），逐日序列指标返 None（P1=口径A）。台账市值/进出/收益的独立台账表与读侧口径见 #905 SPEC（PR2/PR3 落地）。
* 删除投资人的份额保护见[投资人与份额](../reference/business-constraints.md#rule-investor)。

* 存在 pending 申赎或 pending trade 时关闭 → `PENDING_TRANSACTIONS_EXIST`；已关闭再关 → `PORTFOLIO_ALREADY_CLOSED`；对非 active（含 draft）关闭 → `PORTFOLIO_NOT_ACTIVE`（#820）；非 `closed` 调 reactivate → `PORTFOLIO_NOT_CLOSED`。
* 删除组合的状态闸门 → `PORTFOLIO_NOT_DELETABLE`（非 draft/closed，即 active，409）；依赖表仍有行 → `PORTFOLIO_HAS_DEPENDENT_DATA`（409，`details.dependencies` 给出表名与计数）（#820）。

* 持仓表禁止手动 CRUD（`POSITION_TABLE_PROTECTED`），现金修正走 `cash-position` 覆盖层（见下）。
