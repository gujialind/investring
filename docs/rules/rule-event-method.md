---
rule_id: rule-event-method
authority: docs/reference/business-constraints.md#rule-event-method
load_when: backend/app/services/dividend_config_service.py, backend/app/models/dividend_method_config.py, backend/app/routers/dividend_configs.py, backend/app/schemas/dividend_config.py, backend/tests/integration/test_dividend_configs.py, backend/tests/integration/test_share_events_dividend_method.py
invariants_test: backend/tests/integration/test_dividend_configs.py::TestListAndResolve, backend/tests/integration/test_dividend_configs.py::TestCreate, backend/tests/integration/test_dividend_configs.py::TestDelete, backend/tests/integration/test_share_events_dividend_method.py::test_selection_is_complete_candidate_not_patch
---

# 规则单元：分红方式配置层（rule-event-method）

> 本切片持有 `rule-event-method` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event-method)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* **分红方式配置层**（#887）：新表 `dividend_method_config` 以键 `(portfolio_code, product_code, market, platform_code)` + `effective_from` 建 append-only 生效区间；**解析键是权益登记日**（取 `effective_from <= entitlement_date` 的最大行），不是除息日或检测执行日。`source` 分级：`default`（迁移 0027 为存量 CN_OTC 持仓回填 reinvest_dividend）只作确认弹窗预选与来源标注，检测器视同无配置、永不自动入账；`explicit`（配置页/CLI/「一次确认即沉淀」写入）供检测器自动建带类型事件。**写侧市场恒 CN_OTC**（港互认/场内不回填、不写入、不展示配置入口；既有再投市场白名单与人工登记港互认路径不动）。检测侧 CN_EXCHANGE 强制现金、不读配置（#1066；`pay_date` 不可用时回退 `dividend_pending` 并记 `dividends_degraded`，`config_method="cash_dividend"`）。写规则：同键同生效日 default 遇 explicit 即提升替换（不论日期）、今日/未来 explicit 可替换、**历史 explicit 行不可改不可删**、同方式幂等、删除仅今日/未来行。**确认/自动确认/快照闸门/重放/应收派生一律不读配置**；检测器是 explicit 配置的唯一账务消费方（`source_filter='explicit'`）：无 explicit 时 `dividend_pending` 行为不变，后端确认时不替用户补方式（`DIVIDEND_METHOD_REQUIRED` 原样），配置不被确认反向改写，已确认事件不因配置存在而改写。检测器消费公告 `pay_date`：现金同日须严格晚于除息日、非同日允许等于；再投须为产品市场交易日且晚于除息日，叠加 `pay_date >= try_get_next_trading_day(ex_date, nav_lag_days+1)` 滞后守卫（日历耗尽回退）；pay_date 缺失/非法/不满足判据 → 回退 `dividend_pending` + degraded 留痕（`dividends_degraded`，与 `dividends_skipped`「不建事件」语义分立）。akshare 缺发放日由取数层归一 `div_cash=None` 走 `dividends_skipped`，不产生 pending+degraded 兜底。确认弹窗预选只在前端呈现层，「记住」默认不勾选、确认成功后由用户明确动作沉淀。每次写入留审计（`resource_type=dividend_config`）；迁移可逆性见[回滚手册](../runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险) 0027。
  - 方式在确认时逐笔选择：只允许独立平台级 pending 分红在待定/现金/再投之间解析或改选；不可改成拆合/强制调整，不通过 PUT 修改 `event_type`。已有人工事件不强制重选，自动确认保持原行为；confirmed 先按既有快照保护取消确认，回退与级联回退保留已选方式。
  - 预览与确认共用独立候选构造；预览不改 ORM、不 flush、不审计、不访问外部行情；确认校验/计算全部成功后才一次写回方式、适用日期与状态并审计。不得先 PUT 方式再预览，避免后台抢先确认。
  - 选择对象即**完整候选**：`event_type` 必填且仅现金/再投；适用日期省略/null **仅非同日形态**按除息日。**同日形态（`entitlement_date == ex_date`）不允许省略**：选现金缺 `cash_pay_date` → `INVALID_PARAM`、等于除息日 → `INVALID_DATE_ORDER`；选再投缺 `share_confirm_date` 落入严格日期序判据 → `INVALID_DATE_ORDER`。非空不适用日期拒绝，跨方式清除旧专属日期/再投净值，同类型保留净值一致性校验；预览返回候选类型与有效日期，不能用列表旧类型解释新预览。
  - 待定记录只可编辑登记日、除息日、每份红利与备注，不可填写方式专属或计算字段；解析为已知方式时每份红利必须有效且为正，不改变既有人工分红的 NULL 口径。改选/改日先查旧应收快照依赖，再校验目标市场与日期；同类型同日期正常确认不重新套创建期「晚于最新快照」门槛。同日改选现金必须携带严格晚于除息日的 `cash_pay_date`（缺失 `INVALID_PARAM`、等于 `INVALID_DATE_ORDER`）；改选再投仍须 `share_confirm_date`。
