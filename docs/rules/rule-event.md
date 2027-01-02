---
rule_id: rule-event
authority: docs/reference/business-constraints.md#rule-event
load_when: backend/app/services/share_change_event_service.py, backend/app/routers/share_change_events.py, backend/app/models/share_change_event.py, backend/app/schemas/share_change_event.py, backend/tests/integration/test_share_events_create.py, backend/tests/integration/test_share_events_update.py, backend/tests/integration/test_share_events_dedupe.py, backend/tests/integration/test_share_events_market_scoping.py, backend/tests/integration/test_share_events_entitlement_api.py
invariants_test: backend/tests/integration/test_share_events_dedupe.py::TestShareEventDedupe, backend/tests/integration/test_share_events_create.py::TestShareChangeEventCreate, backend/tests/integration/test_share_events_update.py::TestUpdateShareChangeEvent, backend/tests/integration/test_share_events_market_scoping.py::TestShareChangeEventMarketScoping, backend/tests/integration/test_share_events_market_semantics.py::TestShareEventInputNormalize, backend/tests/integration/test_share_events_entitlement_api.py::TestEntitlementSharesSnapshot
---

# 规则单元：份额变动事件（rule-event）

> 本切片持有 `rule-event` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-event)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

分红、拆合、送股、强制调整等外部事实只改变产品份额和现金，不改变组合份额或投资人份额。

* **录入防重（#995/#997）**：同组合/产品/市场/事件族/除息日/平台下已有 `pending`/`confirmed` 父事件时，未传 `allow_duplicate` 报 `DUPLICATE_SHARE_EVENT`（422，`details` 给出已有记录 id/状态/类型）。分红三类归一为同一事件族；其余类型按精确类型区分，同日「拆分 + 送股」不互撞。`forced_adjustment` 追加份额与现金变动参与比较（按列标度量化的终值比较），未填与 `0` 视为同一「无该腿」，同日不同金额可并存、完全相同才拦。`cancelled` 不阻塞、子记录不参与；查询不按 `event_source` 过滤，自动检测创建的 `dividend_pending` 对人工录入同样可见。父事件写版本化哈希 key，`platform_code=NULL` 也能被唯一索引拦截；子记录、`allow_duplicate=true` 行和未回填历史行保持 NULL。取消清空父事件 key，确认、分红方式选型和反确认保留同一事件族 key。PUT 不另做主动查重，但已托管 key 的行按合并终值重算（含强制调整金额），撞其他活跃行时返回同一重复码并回滚字段与审计；NULL 行不自动补键。自动检测逐条使用独立保存点，仅本单唯一键冲突按跳过处理，不回滚同批其他候选。
* **确认时才计算变动量**（#424）：自动计算型事件 pending 时 shares_change / shares_after / cash_change 为 NULL，读取方不得当 0 展示。确认从权益登记日快照回写基数份额；现金分红确认 `cash_change` 并按有效现金日入账（此前按分红在途计），再投资只增加成分基金份额。
* **登记日权益份额只读查询**（#999）：`GET /api/share-change-events/entitlement-shares` 供新建事件弹窗录入参考，与确认/预览共用同一查询口径：仅取 `entitlement_date` 当天快照、不回退最近可用快照，LOF 双市场按 `market` 隔离；快照缺失返回 `source=missing_snapshot` 且 `entitlement_shares=null`（不得用 0 冒充有效快照值），合法未来日/非交易日无快照同样返回 200 而非 422。快照存在但按口径无正份额返回 0；`forced_adjustment` 有快照但无该平台持仓行返回 `position_not_found`。该查询只读、不写库、不触发同步，viewer 可读；弹窗自动带出值仅为录入参考，未手改不随创建提交，手填值仅用于创建暂存，确认时仍按登记日快照重算。
* **分级**：基金级（拆合/送股，`platform_code` 空）确认时在 `event.market` 内按平台自动拆子记录；平台级（现金/再投资/待定分红/强制调整）每个有持仓 `(market, 平台)` 各录 1 条。两类均以 `event.market` 为边界（#461）：LOF 一码多市场时另一市场持仓不参与计算与覆盖校验，两市场须分别录入。
* **输入校验**（#279，创建/更新/确认三路径同口径）：`forced_adjustment` 至少一项（份额/现金）非空，否则 `EMPTY_ADJUSTMENT`；现金型产品不接受份额变动（结构型事件无条件拒、其余显式份额变动拒，`SHARES_CHANGE_ON_CASH_PRODUCT`）。
* **market 补全**（#258，与调仓 #83 同口径）：创建时省略/空串按产品唯一市场补全；一码多市场（LOF）报 `MARKET_AMBIGUOUS`；产品不存在 `PRODUCT_NOT_FOUND`。
* **持仓存在性防线**（#278）：`forced_adjustment` 确认精查权益登记日 `(产品, market, 平台)` 持仓行，无行 `POSITION_NOT_FOUND`（LOF market 误填提前快失败）；快照生成对份额事件硬拒绝 `POSITION_NOT_FOUND`：指向不存在的持仓行（不静默新建 0 份额行）或作用于现金行；负向调整打空持仓行产出 `event_zeroed_position` 告警（不阻断）。
