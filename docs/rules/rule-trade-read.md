---
rule_id: rule-trade-read
authority: docs/reference/business-constraints.md#rule-trade-read
load_when: backend/app/services/trade_service.py, backend/app/routers/trades.py, backend/tests/integration/test_trades_paired_leg.py, backend/tests/integration/test_trades_list.py, backend/tests/unit/test_trade_group_paging.py
invariants_test: backend/tests/integration/test_trades_paired_leg.py::TestPairedLegBidirectional, backend/tests/integration/test_trades_list.py::TestListGroupPagination, backend/tests/unit/test_trade_group_paging.py::TestWalkGroupPages
---

# 规则单元：交易列表读侧（rule-trade-read）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-trade-read)。

* **配对腿的读侧口径**（#719）：**补信息，不补行**。交易列表给每行挂只读派生对象 `paired_leg` = 同 `(portfolio_code, transfer_group)` 内的另一条腿（方向不限），界面据此在锚点行下合成配对子行。它是视图概念：`items` 行数、`total`、分页与排序键与不带该字段时逐字一致；被筛选条件挡掉的对手腿照样回填，「按产品筛选后看不见现金腿」不靠放宽筛选解决。三档恒为 `null`：`sub_` 申赎腿（对手方是 subscription 记录）、`transfer_group` 为空串的行（空串退化形态）、组内行数 ≠ 2 的异常组（**宁可不补也不猜**）。对手腿作为真实行出现时以真实行为准，同一组现金信息只出现一次。`GET /api/trades` 与单对象 `GET /api/trades/{id}` 产出（#789 起单对象与列表同形；单对象带 `portfolio_code` 做归属校验，跨组合与不存在同返 404），preview 恒 `null`。该字段不回写，也不改变[生命周期](../reference/business-constraints.md#rule-lifecycle)的现金腿写侧门控（`rebal_` 组 CASH 腿不得直接 confirm/unconfirm/cancel/delete；所有 CASH 腿 PUT 仅 notes 放行，财务字段拒绝）。与 #493 平铺字段 `cash_platform_code` / `cash_confirm_date` 并存不互写（只讲基金腿→现金腿方向）。

* **调仓列表的排序键**（#734）：`组锚点日期 desc, transfer_group, id desc`，锚点 = 同组内 `max(trade_date)`（独占组即自身日期）。卖出组两腿 `trade_date` 天然分叉（基金腿 T、CASH 腿 C，见[平台与现金账本](../rules/rule-cash.md)），按行自身日期分档会拆散同组、同一笔卖出重复出现；锚点让同组共用一个日期档、结果集内恒相邻，分页后同组两腿**恒同页**（#752）。锚点取全组 `max(trade_date)`、与筛选区间解耦：筛选下可见行可能不按自身日期单调，且产品/平台筛选与 Top-N 短列表的窗口成员会变化——自身日期很旧但锚点较新的腿可能挤进窗口，顶掉较新的单腿行。

* **调仓列表的分页（按组切，不拆组）**（#752）：分页单位仍是行（`page` / `page_size` 语义不变），但页边界不得落进组内——装满时若下一行是同组剩余腿整组带上，下一页从该组之后开始，页间不重叠、不漏行。后果：一页可能比 `page_size` 多出行（上界 = `page_size + 组大小 - 1`），末页可能短于 `page_size`。该上界同样作用于 Top-N 短列表（交易记录卡 `page_size=5`，最多 6 行）；调用点不截断（截掉即拆开同组两腿）。`total` 保持行数语义（组数会破坏 `ir trade list --all` 的收尾条件），组口径另给出 `total_groups` / `total_pages`：判页数一律用 `total_pages`；无匹配行（或 `page_size <= 0`）时 `total_pages` 为 0。`transfer_group` 空串行各自独立成组（singleton，`paired_leg` 恒 null），聚成退化组会让页边界算术失真。守门：`test_trades_list.py::TestListGroupPagination`（页窗口首尾相接、铺满 `[0, total)`）。
