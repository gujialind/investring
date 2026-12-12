---
rule_id: rule-trade
authority: docs/reference/business-constraints.md#rule-trade
load_when: backend/app/services/trade_service.py, backend/app/routers/trades.py, backend/tests/integration/test_trades_amount.py, backend/tests/integration/test_trades_nav_confirm.py, backend/tests/integration/test_trades_update_contract.py, backend/tests/integration/test_trades_validation_preview.py
invariants_test: backend/tests/integration/test_trades_amount.py::TestExchangeSellAmountDerivation, backend/tests/integration/test_trades_update_contract.py::TestUpdateTradeValidation, backend/tests/integration/test_trades_nav_confirm.py::TestNonQDIIrigorousNav
---

# 规则单元：调仓交易核心（rule-trade）

> 本切片持有 `rule-trade` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-trade)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

调仓是组合内部资产互换，不改组合份额、可能改净值。每条基金腿最终都有等额 CASH 腿，金额恒等基金腿 actual_amount；#493 起状态与生效日可以不同，卖出确认前只有基金腿是刻意的半成品组，不是数据缺失。

* 金额：买入 `amount = actual_amount − fee`、`shares = amount/price`；卖出 `amount = actual_amount + fee`。**卖出金额为纯派生量**（#190）：有价格时 `amount = quantize(shares × price)`、`actual_amount = amount − fee`；创建时显式传入的 amount/actual\_amount（两参同义、`actual_amount` 优先）仅作一致性校验（差值超 0.01 报 `AMOUNT_MISMATCH`），落库恒用推导值——金额即 shares/price/fee 的「校验和」，用于对账；无价格（场外未传价）时创建期占位，确认按 T 日净值重算。

* **PUT 直改与创建同口径**（#182）：编辑 pending 交易时 buy 的 amount/actual\_amount 视为含费现金支出（`actual_amount` 优先），service 层联动重算净额列并镜像 CASH 腿；buy 的 `shares` 同为纯派生量（#565）：price/amount/fee 任一变动即按**终值** `(actual\_amount − fee) / price` 重算，显式传 `shares` 时以输入为准，无价格（场外未传价）占位 0 待确认按净值自愈；sell 有价格时与创建同口径（#190）：按新 shares/price/fee 重推导、显式金额仅作对账（场内超差拒绝、场外静默），无价格占位单仍输入为准；改金额/份额/日期实时校验可用量（加回自身 pending 旧值）、非交易日直接拒绝不静默滚交易日、自然键防重排除自身（无 `allow_duplicate`）；CASH 腿仅 notes 放行；校验全部通过前零写入。

* **确认的计划与写入分离**（#493）：`compute_confirm_plan`（NAV/份额/金额 + 现金腿计划）供 confirm 与 preview 共用，**纯只读**；confirm 在全部校验通过后才 setattr，配对腿校正的前置校验也在 setattr 之前（拒绝即零写入）。preview 不构腿、不改 ORM、不写审计，`sync_nav` 只属于 confirm。

* **确认取价**：`confirm_date` 创建时即按 `product.confirm_days` 设定（`confirm` 可传参覆盖，补录用）；场内用成交价（录入时必填）、场外严格用 T 日净值（含 QDII；未同步则拒绝，禁止向前查找；可传 `sync_nav`/`--sync-nav` 在 MISSING\_NAV 时自动回填净值并重试一次，#90）。场外确认可选传入价格，仅与 T 日净值做一致性校验（不一致 `PRICE_NAV_MISMATCH`），不覆盖净值。快照估值侧与此正交：按产品 `nav_lag_days` 取价（`0`=当日、`N`=前第 N 个交易日），详见[快照规则](../reference/business-constraints.md#rule-snapshot)。**HK_MUTUAL 的下单日校验与确认间隔推算在 HKEX 日历上进行（#777）**：港股休市日基金暂停申赎且当日净值永不发布，下单直接拒 `NON_TRADING_DAY`；卖出到账日与现金腿日期仍按 SSE 校验（现金在内地平台清算），HK_MUTUAL 的确认日落入「SSE 休市、港股开市」日时，缺省到账日 = 确认日会被 SSE 校验拒绝，须显式传 SSE 交易日的到账日。

* 防重：同组合/产品/市场/平台/方向/交易日且金额（买）或份额（卖）相同的 pending/confirmed 交易，未传 `allow_duplicate` 报 `DUPLICATE_TRADE`（cancelled 不算）。

* 仅给 product\_code 且一码多市场（LOF）须显式指定 market（`MARKET_AMBIGUOUS`，`details.available_markets` 列可选项）；场内 trade 不可 cancel。

* `trade.transfer_group` NOT NULL；REST 直接创建 `product_code="CASH"` 的交易 → `CASH_TRADE_FORBIDDEN`。
