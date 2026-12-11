---
rule_id: rule-trading-day
authority: docs/reference/business-constraints.md#rule-trading-day
load_when: backend/app/services/trading_utils.py, backend/app/routers/trading_calendar.py, backend/app/utils/business_time.py, backend/tests/integration/test_trading_day.py, backend/tests/unit/test_trading_utils.py
invariants_test: backend/tests/integration/test_trading_day.py::TestClosedWeekCalendar, backend/tests/integration/test_trading_day.py::TestClosedWeekWrites, backend/tests/integration/test_trading_day.py::TestPartialExhaustionIsNow422, backend/tests/integration/test_trading_day.py::TestIsOpen, backend/tests/integration/test_trading_day.py::TestExhaustedCalendarWrites, backend/tests/integration/test_trading_day.py::TestCalendarListExchangeDefault
---

# 规则单元：交易日（rule-trading-day）

> 本切片持有 `rule-trading-day` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-trading-day)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

交易操作（申购、赎回、调仓、现金进出、事件权益登记日与除息日）原则上仅允许交易日，以 `trading_calendar.is_open` 为准，不用自然日或周一至周五替代；**份额变动事件的权益登记日/除息日/再投资确认日按产品市场日历判定**（HK_MUTUAL→HKEX，其余→SSE，经 `exchange_for_market` 单点映射，#784；确认基数快照与快照日序列仍为 SSE，见[双市场日历](#trading-day-dual-calendar)）。**唯一新增例外为现金分红 `cash_pay_date`（#522）**：允许非交易日，按实际到账日生效，由下一交易日快照窗口消费；不扩展到事件 `ex_date` / `entitlement_date`、调仓到账日或其他业务日期，快照本身仍只在交易日生成。实现入口为 [trading_utils.py](../../backend/app/services/trading_utils.py) 的 `get_next_trading_day` / `get_prev_trading_day`；[test_trading_day.py](../../backend/tests/integration/test_trading_day.py) 的 `TestClosedWeekCalendar` / `TestClosedWeekWrites` 显式构造工作日闭市、连续长假和缺失记录，并验证写入口拒绝时无业务字段残留。

<a id="trading-day-dual-calendar"></a>**双市场日历（#777）**：`trading_calendar` 按 `(calendar_date, exchange)` 联合唯一存两套日历——`SSE`（上交所，缺省）与 `HKEX`（港交所，源 Tushare `hk_tradecal`）。全部日历 helper 带 `exchange` 参数（缺省 SSE，A 股调用点零变化）；产品市场 → 日历的单点映射为 `trading_utils.exchange_for_market`（HK_MUTUAL → HKEX，其余 → SSE）。**切 HKEX 的有四处**（#784 起）：港互认快照取价的 T-N 解析（休市日估值冻结到最近港股交易日净值）、港互认调仓腿的下单日校验、港互认确认间隔推算、**港互认份额变动事件的权益登记日/除息日/再投资确认日校验**（#784：`_validate_event_dates`/`_validate_share_confirm_date` 按 `exchange_for_market(event.market)` 判交易日；半开形态口径——权益登记日仅 HKEX 开市的事件可创建但确认要求该日落在组合 SSE 快照日序列内，否则 `MISSING_POSITION_SNAPSHOT` 显式拒绝；除息/确认日落 SSE 休市日的事件 auto_confirm 不命中、由 pending 闸门阻断下一快照并经人工确认消化——业务已确认接受，顾佳林 2026-10-31）。**保持 SSE 的**：组合快照日序列与生成闸门、投资人份额申赎、份额变动事件的确认基数快照（权益登记日持仓行）与份额/现金应用窗口、现金腿/现金转移与卖出到账日（现金在内地平台清算）。HKEX 日历覆盖不足在**抛错版 helper**（`get_next/prev_trading_day`）消费点（T-N 取价日解析、确认间隔推算）同抛 `CALENDAR_NOT_SYNCED`（`details` 含 `exchange`）；**份额事件日期校验走探测版 `is_trading_day`，HKEX 行缺失按「非交易日」拒绝**（`INVALID_ENTITLEMENT_DATE`/`INVALID_EX_DATE`/`INVALID_SHARE_CONFIRM_DATE`，与 SSE 缺行行为一致，不报 `CALENDAR_NOT_SYNCED`）；同步侧 `trading_calendar_sync` 任务与 `POST /api/trading-calendar/sync`（缺省）一次同步两套，查询端点带可选 `exchange` 参数（缺省 SSE）。**所有 `TradingCalendar` 查询必须带 exchange 过滤**——双日历后同一日期有两行，漏过滤会随机命中另一市场的行。

**「今天」的业务日定义（#746）**：调度与取数窗口语境下的「今天」是 `settings.timezone`（默认 Asia/Shanghai）的当日，经 [business_time.py](../../backend/app/utils/business_time.py) 的 `business_today()` 取得——与进程/容器时区解耦（生产容器为 UTC 时，07:00 CST 触发瞬间的进程日期仍是前一日）。交易日闸门的判断日、`nav_sync` / 快照任务的目标日（业务昨天）、取数上界缺省值均属此类业务日期；进程瞬时戳（`started_at`、JWT exp 等）不在此列。口径正文见[任务执行规范的业务时钟段](../reference/logging.md#logging-tasks)。

**日历不足一律抛错，禁止回退（#591）**：需要第 N 个前/后交易日而日历覆盖不够（**含部分耗尽**——`days=3` 只剩 1 个可解析也抛）时，抛错版 `get_next_trading_day` / `get_prev_trading_day` 抛 `CALENDAR_NOT_SYNCED`（422，`details` 带 `requested_days` / `resolved_days`），**绝不**回退返回入参本身、也**绝不**用自然日加减伪造日期。快照取价日 `_prev_trading_day` 同口径：前序开市日不足即抛 `CALENDAR_NOT_SYNCED`，**不**改成 `target_date - lag 自然日`——那会把编造的取价日写进估值（静默错价），与「取不到即由调用方报 `MISSING_NAV`」的既定意图冲突。两码边界不得互串：**日历解析不出取价日 → `CALENDAR_NOT_SYNCED`；解析得出但该日无 `PriceRecord` → `MISSING_NAV`**。

`days=0` 是场内 / 虚拟产品 T+0 的合法路径：零次日历查询、直接返回入参、永不抛错。

编排若要「到日历头就停」（循环推进、逐组合跳过、无下一交易日则跳过确认），显式改用探测版 `try_get_next_trading_day` / `try_get_prev_trading_day`（返回 `Optional[date]`），把「日历到头」表达成调用点可见的合法控制流——而不是依赖抛错版曾经提供的隐藏回退。

**日历不足兼容矩阵**（各入口的失败出口与回滚范围）：

| 入口 | 日历不足时的出口 | 回滚范围 |
| --- | --- | --- |
| REST 申赎 / 调仓 / 现金转移（创建、改期、确认、回退、`sync_transfer_group`） | service 抛 `CALENDAR_NOT_SYNCED` → 全局 handler 422 | 请求事务不提交即结束（`get_db` 关会话时回滚），零业务残留；跨天转移创建的抛出点在两腿 `flush()` **之后**，半笔转移全靠这道回滚清掉 |
| 同步重算 `POST /snapshots/recalculate` | 预校验阶段抛出 → router `except BusinessError` 回滚后原样上抛 → 422 | 预校验早于任何删除，对外「无变化」 |
| 异步重算 `POST /snapshots/recalculate-async` | 执行体捕获 → job 终态 `failed`、`error_message` 记日历错误 | 业务事务整体回滚，job 行落终态 |
| catch-up（追平） | 入口即无下一交易日 → 422；中途到头 → 干净 `break` | 逐日 checkpoint：已生成日保留，响应 200 + `warnings`（`calendar_exhausted`），消息不得称「追平完成」 |
| generate-next（单日顺延） | 422 冒泡（该端点无 errors 契约） | 未生成任何快照 |
| 调度回补 `daily_snapshot_generate` | 单组合到头 → 记 `outcome.warnings` 跳过该组合、继续其余组合；全任务无可补日 → warnings 后返回 | 执行记录 `success`（warnings 计入 error_message），不因单组合到头判 failed |
| auto_confirm（跨天转移 / 份额事件两段） | D 之后无交易日 → 跳过这两段；`next_trading_day(D) > business_today()`（#747 到期守卫）→ 同样跳过 | 申赎段（按 `apply_date <= D`）不受影响；抛错属可证明的 no-op（`confirm_date` / `ex_date` 创建期已校验为日历交易日）；被守卫挡下的到期事项由后续快照任务的补确认（结果并入既有 `auto_confirm_failed` / `warnings` 通道）消化 |
| `/api/trading-calendar/next`、`/prev` | 422 + `details`（由 helper 给出，取代旧 router 的 `result == from_date` 哨兵） | 只读，无写入 |
| `/api/trading-calendar/is-open` | 无该日 calendar 行 → 422（区别于「非交易日」的 200） | 只读 |
