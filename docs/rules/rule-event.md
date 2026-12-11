---
rule_id: rule-event
authority: docs/reference/business-constraints.md#rule-event
load_when: backend/app/services/share_change_event_service.py, backend/app/routers/share_change_events.py, backend/app/models/share_change_event.py, backend/app/schemas/share_change_event.py, backend/tests/integration/test_share_events_create.py, backend/tests/integration/test_share_events_update.py, backend/tests/integration/test_share_events_dedupe.py, backend/tests/integration/test_share_events_market_scoping.py
invariants_test: backend/tests/integration/test_share_events_dedupe.py::TestShareEventDedupe, backend/tests/integration/test_share_events_create.py::TestShareChangeEventCreate, backend/tests/integration/test_share_events_update.py::TestUpdateShareChangeEvent, backend/tests/integration/test_share_events_market_scoping.py::TestShareChangeEventMarketScoping, backend/tests/integration/test_share_events_market_semantics.py::TestShareEventInputNormalize
---

# 规则单元：份额变动事件（通用）（rule-event）

> 本切片持有 `rule-event` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

分红、拆合、送股、强制调整等外部事实只改变产品份额和现金，不改变组合份额或投资人份额。

* **录入防重（#995 Phase A）**：同组合/产品/市场/事件族/除息日/平台下已有 `pending`/`confirmed` 父事件（`parent_event_id IS NULL`）时，未传 `allow_duplicate` 报 `DUPLICATE_SHARE_EVENT`（422，`details.existing_id`/`existing_status`/`existing_event_type` 指向已有记录）。分红三类（`cash_dividend`/`reinvest_dividend`/`dividend_pending`）归一为同一事件族，已有待确认分红时手工建现金/再投资分红同样被拦；其余类型按精确类型区分，同日「拆分 + 送股」不互撞。仅 `forced_adjustment` 追加 `shares_change`（2 位）与 `cash_change`（先收口 4 位列标度再折到分）参与比较，未填与 `0` 视为同一「无该腿」，同日不同金额可并存、完全相同才拦。`cancelled` 不阻塞，子记录不参与；查询**不按 `event_source` 过滤**，自动检测创建的 `dividend_pending` 对人工录入同样可见。并发竞态留给 Phase B（#997）的 `dedupe_key` 唯一索引。

* **确认时才计算变动量**（#424）：自动计算型事件在 pending 时 shares_change / shares_after / cash_change 为 NULL，读取方不得当 0 展示。确认从权益登记日快照回写基数份额；现金分红确认 `cash_change` 金额、按有效现金日入现金账本（此前按下文规则计分红在途），再投资只增加成分基金份额。

* **分级**：基金级（`share_split`/`share_merge`/`bonus_share`，`platform_code` 空，确认时在 `event.market` 内按平台自动拆子记录）；平台级（`cash_dividend`/`reinvest_dividend`/`dividend_pending`/`forced_adjustment`，每个有持仓 `(market, 平台)` 各录 1 条）。两类事件均以 `event.market` 为边界（#461）：LOF 一码多市场时另一市场的持仓不参与计算与覆盖校验，两市场须分别录入。

* 输入校验（#279，创建/更新/确认三路径同口径）：`forced_adjustment` 必须至少一项（`shares_change`/`cash_change`）非空，否则 `EMPTY_ADJUSTMENT`；现金型产品（`product_type` 为 CASH/IN_TRANSIT）不接受份额变动（结构型事件无条件拒、其余类型显式 `shares_change` 拒，`SHARES_CHANGE_ON_CASH_PRODUCT`）。

* **market 补全口径**（#258，与调仓 #83 同口径）：创建时 `market` 省略/空串按产品唯一市场自动补全；一码多市场（LOF）报 `MARKET_AMBIGUOUS`；产品不存在报 `PRODUCT_NOT_FOUND`——杜绝 `(product_code, market)` 复合外键违约 500。

* 持仓存在性防线（#278）：`forced_adjustment` 确认时精查权益登记日 `(产品, market, 平台)` 持仓行，无行拒绝 `POSITION_NOT_FOUND`（LOF market 误填提前快失败）；快照生成对份额事件硬拒绝 `POSITION_NOT_FOUND`：①指向不存在的持仓行（不静默新建 0 份额行）、②作用于现金行（`cash_amount IS NOT NULL` 的行存在但不得承载份额变动），负向调整打空持仓行产出 `event_zeroed_position` 告警（不阻断）。
