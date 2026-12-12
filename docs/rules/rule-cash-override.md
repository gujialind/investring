---
rule_id: rule-cash-override
authority: docs/reference/business-constraints.md#rule-cash-override
load_when: backend/app/services/position_service.py, backend/app/models/manual_market_value.py, backend/app/routers/positions.py, backend/tests/integration/test_cash_reference_976.py, backend/tests/integration/test_cash_flows_balance.py
invariants_test: backend/tests/integration/test_cash_reference_976.py::TestReferenceEndpoint, backend/tests/integration/test_cash_flows_balance.py::TestInTransitAndOverride, backend/tests/integration/test_cash_flows_balance.py::TestRevalueBaking
---

# 规则单元：现金更新（rule-cash-override）

> 本切片持有 `rule-cash-override` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-cash-override)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

- **现金更新的金额闸门、快照闸门与参照值**（#644/#645/#976）：金额只接受有限十进制数且 `0 <= 金额 <= 99,999,999,999.9999`（列 Numeric(15,4)，整数位 11 位）；**0 合法 = 清空当日现金**；负值、NaN/Infinity 或超上限拒绝 `INVALID_AMOUNT`，原值与量化到分后两道校验（按分上限 `99,999,999,999.99`；字面填满 15,4 容量会因进位被拒，拒绝文案分别点名原值超容量与量化后超容量）。上限与前端 MAX_CASH_AMOUNT 同口径须同步，容量本身由列类型派生用例钉住。写入/撤销都先过**快照闸门**：`value_date <= 最新快照日` 拒绝 `SNAPSHOT_DEPENDENCY`（422，`details.from_date`/`snapshot_count`），须先删除该日及之后快照；校验在写前、失败零写入，写/撤销共用单一实现，`requires_snapshot_regen` 恒 false。**未写入快照的更新只是「待生效」**：更新值只贴在当日已有 CASH 持仓行上，无现金行不生效；到最新快照日之间须能按[快照规则](../reference/business-constraints.md#rule-snapshot)连续生成（否则 `SNAPSHOT_NOT_CONTINUOUS`；零快照且此前已有 confirmed 申赎/交易报 `SNAPSHOT_REQUIRES_RECALCULATE`）。**参照值不落库**：按「假设该 (组合, 平台, 日期) 更新不存在」现算可用现金，基线取严格早于 `value_date` 的最新快照日，补录 ≤ D 流水后变化属预期；非交易日仍返回数值，`blocked_reason` 优先级 `non_trading_day > snapshot_covered`；提交时参照值只进审计 `new_value.reference_cash` 供详情回溯。
