---
rule_id: rule-trade-read
authority: docs/reference/business-constraints.md#rule-trade-read
load_when: backend/app/services/trade_service.py, backend/app/routers/trades.py, backend/tests/integration/test_trades_paired_leg.py, backend/tests/integration/test_trades_list.py, backend/tests/unit/test_trade_group_paging.py
invariants_test: backend/tests/integration/test_trades_paired_leg.py::TestPairedLegBidirectional, backend/tests/integration/test_trades_list.py::TestListGroupPagination, backend/tests/unit/test_trade_group_paging.py::TestWalkGroupPages
---

# 规则单元：交易列表读侧（rule-trade-read）

> 本切片持有 `rule-trade-read` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-trade-read)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

* **配对腿的读侧口径**（#719）：**补信息，不补行**。交易列表给每行挂只读派生对象 `paired_leg` = 同 `(portfolio_code, transfer_group)` 内的另一条腿（方向不限），界面据此在锚点行下合成配对子行。它是视图概念：`items` 行数、`total`、分页与排序键与不带该字段时逐字一致；被筛选条件挡掉的对手腿照样回填，「按产品筛选后看不见现金腿」不靠放宽筛选解决。三档恒为 `null`：`sub_` 申赎腿（对手方是 subscription 记录）、`transfer_group` 为空串的行（历史退化形态，正常写入不产生，读侧按「凑不出恰好两腿」处理）、组内行数 ≠ 2 的异常组（**宁可不补也不猜**）。对手腿已作为真实行出现在结果集内时以真实行为准，同一组现金信息只出现一次。填充时机同 `product_name` / `display_code`：`GET /api/trades` 与单对象 `GET /api/trades/{id}` 产出（#789 起单对象与列表同形；单对象须带 `portfolio_code` 做归属校验，跨组合与不存在的 id 同返 404，不泄露存在性），preview 恒 `null`。该字段不回写，也不改变[生命周期](../reference/business-constraints.md#rule-lifecycle)的现金腿写侧门控（CASH 腿直接 confirm/unconfirm/cancel/delete 或 PUT 改财务字段仍 `CASH_TRADE_FORBIDDEN`，notes 例外）。与 #493 的 `cash_platform_code` / `cash_confirm_date` 并存不互写：那两个只讲基金腿→现金腿一个方向。

* **调仓列表的排序键**（#734）：`组锚点日期 desc, transfer_group, id desc`，锚点 = 同组内 `max(trade_date)`（独占组即自身日期）。卖出组两腿 `trade_date` 天然分叉（基金腿 T、CASH 腿 C，见[平台与现金账本](../rules/rule-cash.md)），按行自身日期分档会拆散同组、同一笔卖出重复出现；锚点让同组共用一个日期档、结果集内恒相邻，分页后同组两腿**恒同页**（#752，见下条）。锚点取全组 `max(trade_date)`、与筛选区间解耦：筛选下可见行可能不按自身日期单调，且产品/平台筛选与 Top-N 短列表的窗口成员会变化——自身日期很旧但锚点较新的腿可能挤进窗口，顶掉较新的单腿行；该取舍由 `test_anchor_decoupled_from_date_filter` 钉住。

* **调仓列表的分页（按组切，不拆组）**（#752）：分页单位仍是行（`page` / `page_size` 语义不变），但页边界不得落进组内——装满时若下一行是同组剩余腿整组带上，下一页从该组之后开始，页间不重叠、不漏行。后果：一页可能比 `page_size` 多出行（上界 = `page_size + 组大小 - 1`），末页可能短于 `page_size`。该上界同样作用于 Top-N 短列表（产品页/平台页/平台产品页「交易记录」卡 `page_size=5`，最多渲染 6 行）；调用点刻意不截断——截掉多出的行等于把同组两腿拆开。`total` 保持行数语义（组数会让 `ir trade list --all` 的收尾条件静默少取行），组口径另给出 `total_groups` / `total_pages`：判页数一律用 `total_pages`；无匹配行（或 `page_size <= 0`）时 `total_pages` 为 0。`transfer_group` 空串行各自独立成组（singleton，`paired_leg` 恒 null），聚成退化组会让页边界算术失真。同页契约成立后，`paired_leg` 从「跨页拼一笔卖出」的必需兜底退为筛选把对手腿挡在结果集外时的防御层。守门：`test_trades_list.py::TestListGroupPagination` 与 `test_trade_group_paging.py`（页窗口首尾相接、铺满 `[0, total)`）。
