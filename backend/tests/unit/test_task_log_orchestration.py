# ============================================================================
# 单元测试：任务执行记录归一口径（issue #406）
# ============================================================================
# 覆盖 `task_runner` 内部的两张表：
# - `_TASK_DISPATCH`：任务码 → 执行体。新增任务只加 dispatch 而漏定 records 口径
#   时，`run_task` 会在 `_derive_log_fields` 抛 ValueError，本测试把该约束固化。
# - `_derive_log_fields`：各任务返回 dict → (status, total, success, failed, error_message)。
#   重点守 #305 语义（snapshot_generate 的 warnings / auto_confirm_failed 归并 +
#   1000 字符截断）与「failed 为 None 表示未度量、不是零失败」的口径。
# 派生口径部分为纯函数测试，无需 DB；接管预建行与孤儿回收两类需 test_db
#（自持会话经 patch_non_closing_session_local 重定向，见 #592 口径）。
# ============================================================================

import pytest

from app.services.exceptions import NotFoundError
from app.services.task_runner import (
    ERROR_MESSAGE_MAX,
    TRIGGER_CASCADE,
    TRIGGER_MANUAL,
    TRIGGER_RETRY,
    TRIGGER_SCHEDULED,
    _TASK_DISPATCH,
    _derive_log_fields,
    run_task,
)


class TestTriggerTypeConstants:
    """trigger_type 取值口径（列宽 String(20)）"""

    def test_values_fit_column_width(self):
        assert (TRIGGER_MANUAL, TRIGGER_SCHEDULED) == ("manual", "scheduled")
        assert all(
            len(v) <= 20
            for v in (TRIGGER_MANUAL, TRIGGER_SCHEDULED, TRIGGER_RETRY, TRIGGER_CASCADE)
        )

    def test_retry_and_cascade_are_distinguishable_triggers(self):
        """#715：重试与联动各自独立取值——同一 nav_sync/snapshot_generate 的多次运行
        必须能从执行记录上分辨「定时首跑」「自动重试」「重试成功后的快照联动」。"""
        values = (TRIGGER_MANUAL, TRIGGER_SCHEDULED, TRIGGER_RETRY, TRIGGER_CASCADE)
        assert (TRIGGER_RETRY, TRIGGER_CASCADE) == ("retry", "cascade")
        assert len(set(values)) == 4


class TestDispatchCoverage:
    """派发表与归一口径必须同时覆盖四个任务码"""

    def test_all_task_codes_dispatched(self):
        assert set(_TASK_DISPATCH) == {
            "nav_sync", "snapshot_generate", "trading_calendar_sync", "log_cleanup",
        }

    def test_every_dispatched_code_has_record_semantics(self):
        """每个能被执行的任务码都必须能归一，不得抛「未定义口径」"""
        dummy = {
            "products_count": 0, "failed_products": [],
            "portfolios_processed": 0, "warnings": [], "auto_confirm_failed": [],
            "synced_count": 0, "login_logs": 0,
        }
        for code in _TASK_DISPATCH:
            status, *_ = _derive_log_fields(code, dummy)
            assert status  # 不抛异常即达标

    def test_unknown_code_raises_value_error(self):
        with pytest.raises(ValueError, match="未定义任务执行记录口径"):
            _derive_log_fields("no_such_task", {})


class TestAdoptPreCreatedRow:
    """run_task(execution_id=...)（#714 异步手动触发）：接管预建行，不新建记录"""

    def test_missing_execution_id_raises_not_found(self, test_db):
        """行已不在（被清理/同 id 从未建）时响亮失败，不得静默新建一条冒名记录。"""
        from app.models.task_execution_log import TaskExecutionLog

        with pytest.raises(NotFoundError) as exc:
            run_task(test_db, "log_cleanup", execution_id=999999)

        assert exc.value.code == "TASK_NOT_FOUND"
        assert "999999" in exc.value.message
        assert test_db.query(TaskExecutionLog).count() == 0


class TestOrphanTaskExecutionRecovery:
    """recover_orphan_task_executions（#714）：启动期回收未终态行，松开单 active 锁"""

    def _mk(self, test_db, code, status):
        from app.models.task_execution_log import TaskExecutionLog

        log = TaskExecutionLog(task_code=code, trigger_type="manual", status=status)
        test_db.add(log)
        test_db.commit()
        return log

    def test_pending_and_running_become_interrupted(self, test_db, monkeypatch):
        from app.services.task_runner import recover_orphan_task_executions
        from tests.session_helpers import patch_non_closing_session_local

        patch_non_closing_session_local(monkeypatch, test_db)
        pending = self._mk(test_db, "nav_sync", "pending")
        running = self._mk(test_db, "snapshot_generate", "running")
        done = self._mk(test_db, "log_cleanup", "success")

        assert recover_orphan_task_executions() == 2
        assert pending.status == "interrupted"
        assert "提交后未被执行体接管" in pending.error_message
        assert running.status == "interrupted"
        assert "可能上次崩溃遗留" in running.error_message
        # 已终态的行不属于孤儿，不得被改写
        assert done.status == "success"
        assert done.error_message is None

    def test_terminal_rows_only_noop(self, test_db, monkeypatch):
        from app.services.task_runner import recover_orphan_task_executions
        from tests.session_helpers import patch_non_closing_session_local

        patch_non_closing_session_local(monkeypatch, test_db)
        self._mk(test_db, "nav_sync", "failed")

        assert recover_orphan_task_executions() == 0


class TestUnknownTaskCode:
    """未知任务码：抛 NotFoundError，且不建执行记录"""

    def test_unknown_code_raises_not_found(self, test_db):
        from app.models.task_execution_log import TaskExecutionLog

        with pytest.raises(NotFoundError) as exc:
            run_task(test_db, "no_such_task")

        assert exc.value.code == "TASK_NOT_FOUND"
        assert exc.value.http_status == 404
        assert "no_such_task" in exc.value.message
        assert exc.value.details["available_tasks"] == sorted(_TASK_DISPATCH)
        # 没执行过的任务不该留下执行记录
        assert test_db.query(TaskExecutionLog).count() == 0


class TestNavSyncDerivation:
    """nav_sync：total = products_count、failed = len(failed_products)、success = 差额"""

    def test_all_success(self):
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 42, "products_count": 9, "failed_products": [],
        })
        assert (status, total, success, failed, message) == ("success", 9, 9, 0, None)

    def test_partial_failure_is_self_consistent(self):
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 30, "products_count": 9, "failed_products": ["A.OF", "B.OF"],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (9, 7, 2)
        assert total == success + failed  # 验收断言：三者自洽
        assert message is None  # 无降级产品时不写 error_message

    def test_accum_degradation_shows_in_terminal_state_without_failing(self):
        """#704：累计净值整段降级的产品在终态可见，但不算失败。

        降级批次单位净值已落库、冲突行的既有 accumulated_nav 已保留，判 failed 会让
        `records_failed` 谎报「这个产品没同步」；判 success 且不留痕又会让它与完全正常
        的成功同形——运维答不出「哪些产品的累计净值待补」。
        """
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": [],
            "degraded_products": ["000001.OF"],
        })
        assert (status, total, success, failed) == ("success", 3, 3, 0)
        assert total == success + failed
        assert "累计净值降级" in message
        assert "000001.OF" in message

    def test_accum_degradation_coexists_with_failures(self):
        """降级与失败同时出现：status 仍按失败判，自洽关系不变，两类信息都不丢。"""
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": ["B.OF"],
            "degraded_products": ["000001.OF"],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (3, 2, 1)
        assert total == success + failed
        assert "000001.OF" in message

    def test_dividend_skip_shows_in_terminal_state_without_failing(self):
        """#771：分红公告因 `div_cash` 缺失/非正未建事件 → 终态留痕，但不算失败。

        与 #704 降级同一手法：不改 status/records（净值同步本身成功、事件是**刻意**不建
        的），只写 error_message。静默吞掉会让「公告有、事件没建」与「压根没有公告」同形，
        运维无从得知这笔红利要人工补录。
        """
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": [],
            "dividends_skipped": [{
                "product_code": "007169.OF", "ex_date": "2026-10-19",
                "div_cash": -0.0039,
                "reason": "每份分红金额缺失或非正，未建事件；请核对公告后手工录入",
            }],
        })
        assert (status, total, success, failed) == ("success", 3, 3, 0)
        assert total == success + failed
        assert "分红公告跳过" in message
        assert "007169.OF@2026-10-19" in message
        assert "-0.0039" in message

    def test_dividend_skip_kept_alongside_degradation(self):
        """两类留痕同时出现时都保留（`|` 拼接），不得互相覆盖（#771）。"""
        status, _, _, _, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": [],
            "degraded_products": ["000001.OF"],
            "dividends_skipped": [{
                "product_code": "007169.OF", "ex_date": "2026-10-19",
                "div_cash": None, "reason": "金额缺失",
            }],
        })
        assert status == "success"
        assert "累计净值降级" in message and "分红公告跳过" in message

    def test_missing_keys_degrade_to_zero_without_crash(self):
        status, total, success, failed, _ = _derive_log_fields("nav_sync", {})
        assert (status, total, success, failed) == ("success", 0, 0, 0)

    def test_dividend_skip_product_level_without_ex_date(self):
        """#1066：产品级跳过（akshare 场内源未覆盖 / 场内代码缺后缀）无公告日期，
        标签只含 产品（原因），不输出 None/占位 @ 字段。"""
        status, _, _, _, message = _derive_log_fields("nav_sync", {
            "synced_count": 1, "products_count": 1, "failed_products": [],
            "dividends_skipped": [{
                "product_code": "563020.SH",
                "reason": "akshare 场内分红源暂未覆盖，未建事件",
            }],
        })
        assert status == "success"
        assert "分红公告跳过" in message
        assert "563020.SH（akshare 场内分红源暂未覆盖，未建事件）" in message

    def test_dividend_degraded_shows_in_terminal_state_without_failing(self):
        """#887 PR2 S2：explicit 配置回退待定（建了 pending 但未按配置落地）→ 终态留痕，不算失败。

        与 dividends_skipped「不建事件」语义分立。删掉 _derive_log_fields 的 degraded 拼接段，
        本用例单独翻红（不靠 dividends_skipped 用例自证）。#1066 起段名收敛为通用「分红回退待定」。
        """
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": [],
            "dividends_degraded": [{
                "product_code": "007169.OF", "ex_date": "2026-10-19",
                "portfolio_code": "PF1", "platform_code": "PL1",
                "config_method": "reinvest_dividend", "reason": "reinvest_nav_lag_window",
            }],
        })
        assert (status, total, success, failed) == ("success", 3, 3, 0)
        assert total == success + failed
        assert "分红回退待定" in message
        assert "007169.OF@2026-10-19" in message
        assert "PF1#PL1" in message
        assert "reinvest_dividend" in message and "reinvest_nav_lag_window" in message

    def test_dividend_degraded_alongside_skip_and_accum(self):
        """四类非失败留痕（累计净值降级/分红跳过/分红回退/分红检测取数失败）同时出现都保留。"""
        status, _, _, _, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": [],
            "degraded_products": ["000001.OF"],
            "dividends_skipped": [{
                "product_code": "007169.OF", "ex_date": "2026-10-19",
                "div_cash": None, "reason": "金额缺失",
            }],
            "dividends_degraded": [{
                "product_code": "000002.OF", "ex_date": "2026-10-20",
                "portfolio_code": "PF1", "platform_code": "PL1",
                "config_method": "cash_dividend", "reason": "pay_date_missing",
            }],
            "dividends_fetch_failed": [{
                "product_code": "563020.SH", "market": "CN_EXCHANGE",
                "reason": "fund_div boom",
            }],
        })
        assert status == "success"
        assert (
            "累计净值降级" in message and "分红公告跳过" in message
            and "分红回退待定" in message and "分红检测取数失败" in message
        )

    def test_dividend_fetch_failed_shows_in_terminal_state_without_failing(self):
        """#1066 Q4：取数异常（源级错误）落终态 error_message，不改 status/records。"""
        status, total, success, failed, message = _derive_log_fields("nav_sync", {
            "synced_count": 12, "products_count": 3, "failed_products": [],
            "dividends_fetch_failed": [{
                "product_code": "563020.SH", "market": "CN_EXCHANGE",
                "reason": "fund_div boom",
            }],
        })
        assert (status, total, success, failed) == ("success", 3, 3, 0)
        assert "分红检测取数失败" in message
        assert "563020.SH[CN_EXCHANGE]（fund_div boom）" in message

    def test_dividend_fetch_failed_survives_long_preceding_segments(self):
        """#1125 L2 Suggestion 2：取数失败段前置在 error_message 段首——长前段在
        ERROR_MESSAGE_MAX 截断下不得把它整体挤出（旧顺序先拼累计净值降级等段）。"""
        status, _, _, _, message = _derive_log_fields("nav_sync", {
            "synced_count": 14, "products_count": 14, "failed_products": [],
            "degraded_products": ["A" * 600, "B" * 600],
            "dividends_skipped": [{
                "product_code": "007169.OF", "market": "CN_OTC", "ex_date": "2026-10-19",
                "div_cash": None, "reason": "金额缺失",
            }],
            "dividends_fetch_failed": [{
                "product_code": "563020.SH", "market": "CN_EXCHANGE",
                "reason": "fund_div boom",
            }],
        })
        assert status == "success"
        assert message.startswith("分红检测取数失败: 563020.SH[CN_EXCHANGE]（fund_div boom）")
        assert len(message) == ERROR_MESSAGE_MAX
        assert "分红公告跳过" not in message  # 被截断的是后段，不是取数失败段

    def test_dividend_fetch_failed_dual_market_labels_distinct(self):
        """#1125 复审 S1：同 code 双市场取数失败，摘要以 产品[市场] 区分，不再出现两条同码文本。"""
        status, _, _, _, message = _derive_log_fields("nav_sync", {
            "synced_count": 2, "products_count": 2, "failed_products": [],
            "dividends_fetch_failed": [
                {"product_code": "LOF461.SZ", "market": "CN_OTC",
                 "reason": "获取基金分红信息失败: timeout"},
                {"product_code": "LOF461.SZ", "market": "CN_EXCHANGE",
                 "reason": "获取基金分红信息失败: timeout"},
            ],
        })
        assert status == "success"
        assert "LOF461.SZ[CN_OTC]（获取基金分红信息失败: timeout）" in message
        assert "LOF461.SZ[CN_EXCHANGE]（获取基金分红信息失败: timeout）" in message


class TestSnapshotGenerateDerivation:
    """snapshot_generate：#305 语义 + records 归一口径"""

    def test_clean_run(self):
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "snapshots_generated": 5, "portfolios_processed": 2,
            "warnings": [], "auto_confirm_failed": [],
        })
        assert (status, total, success, failed, message) == ("success", 2, 2, 0, None)

    def test_warnings_only_keeps_success_status(self):
        """仅有 warnings → status=success，error_message 以 warnings: 开头"""
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": [{"type": "negative_cash"}],
            "auto_confirm_failed": [],
        })
        assert status == "success"
        assert message == "warnings: negative_cash"
        assert (total, success, failed) == (1, 1, 0)

    def test_auto_confirm_skipped_warning_carries_identity(self):
        """#771 复审 S：skip 条目落终态须能定位到组合与事件，不能只剩重复的 type 名。
        其余 warning 类型无稳定身份字段，保持只落 type（不连带变形）。"""
        _, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1,
            "warnings": [
                {"type": "auto_confirm_skipped", "portfolio_code": "P1", "event_id": 7},
                {"type": "negative_cash", "portfolio_code": "P2"},
            ],
            "auto_confirm_failed": [],
        })
        assert message == "warnings: auto_confirm_skipped(P1#7); negative_cash"

    def test_auto_confirm_skipped_warning_missing_identity_degrades_to_placeholder(self):
        """身份字段缺席时落 `?` 占位而非静默退回裸 type——占位本身就是「产生端漏带」的信号。"""
        _, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1,
            "warnings": [{"type": "auto_confirm_skipped"}],
            "auto_confirm_failed": [],
        })
        assert message == "warnings: auto_confirm_skipped(?#?)"

    def test_calendar_exhausted_warning_is_success_not_failed(self):
        """#591：组合贴日历末尾被跳过 → 只落 warnings，任务记 success（不是 partial/failed）。"""
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 0,
            "warnings": [{"type": "calendar_exhausted", "portfolio_code": "P1"}],
            "auto_confirm_failed": [],
        })
        assert status == "success"
        assert failed == 0
        assert "calendar_exhausted" in message

    def test_auto_confirm_failed_is_partial_success_with_codes(self):
        """#305：有 auto_confirm_failed → partial_success，error_message 含逐条 code: error。
        #715 复核：records_failed 按唯一组合计——两条失败分属两个组合 P1/P2 → failed=2。"""
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 3,
            "warnings": [],
            "auto_confirm_failed": [
                {"code": "MISSING_NAV", "error": "缺净值", "portfolio_code": "P1"},
                {"code": "NEGATIVE_CASH", "error": "负现金", "portfolio_code": "P2"},
            ],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (3, 1, 2)
        assert 0 <= failed <= total and total == success + failed
        assert message == "MISSING_NAV: 缺净值; NEGATIVE_CASH: 负现金"

    def test_same_portfolio_many_auto_confirm_failed_counts_once(self):
        """#715 复核 Blocker 反例①：同一组合多日回补产生 50 条 auto_confirm_failed，
        按事件求和会算出 success=-49；按唯一组合计 → failed=1、success 非负、守恒。"""
        many = [{"code": "MISSING_NAV", "error": "x" * 100, "portfolio_code": "P1"}
                for _ in range(50)]
        status, total, success, failed, _ = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": [], "auto_confirm_failed": many,
        })
        assert status == "partial_success"
        assert (total, success, failed) == (1, 0, 1)
        assert 0 <= failed <= total and total == success + failed

    def test_same_portfolio_in_both_failure_lists_counts_once(self):
        """#715 复核 Blocker 反例②：同一组合既有 auto_confirm_failed 又有 failed_portfolios，
        按事件求和会算出 success=-1；按唯一组合去重 → failed=1、success 非负、守恒。
        error_message 两段明细都保留（去重只改计数，不吞明细）。"""
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1,
            "warnings": [],
            "auto_confirm_failed": [{"code": "NEGATIVE_CASH", "error": "负现金", "portfolio_code": "P1"}],
            "failed_portfolios": [
                {"portfolio_code": "P1", "date": "2025-09-02", "code": "MISSING_NAV", "error": "缺净值"},
            ],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (1, 0, 1)
        assert 0 <= failed <= total and total == success + failed
        assert message == "快照生成失败: P1@2025-09-02 MISSING_NAV: 缺净值 | NEGATIVE_CASH: 负现金"

    def test_failed_never_exceeds_total_on_malformed_input(self):
        """守恒兜底：组合身份越界（distinct code 多于 portfolios_processed）时 failed 钳到 total，
        success 不为负。真实运行器数据不会触发（失败组合必属已处理组合），此为纯函数边界防线。"""
        status, total, success, failed, _ = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1,
            "warnings": [],
            "failed_portfolios": [
                {"portfolio_code": "P1", "date": "d", "code": "C", "error": "e"},
                {"portfolio_code": "P2", "date": "d", "code": "C", "error": "e"},
                {"portfolio_code": "P3", "date": "d", "code": "C", "error": "e"},
            ],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (1, 0, 1)
        assert 0 <= failed <= total and total == success + failed

    def test_failed_and_warnings_are_joined(self):
        """两者并存时 warnings 追加在同一行（原 router 分支语义）"""
        status, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": [{"type": "negative_cash"}],
            "auto_confirm_failed": [{"code": "MISSING_NAV", "error": "缺净值"}],
        })
        assert status == "partial_success"
        assert message == "MISSING_NAV: 缺净值 | warnings: negative_cash"

    def test_missing_keys_in_failed_items_use_placeholders(self):
        status, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": [{}], "auto_confirm_failed": [{}],
        })
        assert status == "partial_success"
        assert message == "UNKNOWN:  | warnings: unknown"

    def test_error_message_truncated_to_1000(self):
        """沿用 #305 的 1000 字符截断（列是 Text，但读侧契约按此口径）"""
        many = [{"code": "MISSING_NAV", "error": "x" * 100} for _ in range(50)]
        _, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": [], "auto_confirm_failed": many,
        })
        assert len(message) == ERROR_MESSAGE_MAX == 1000

    def test_warnings_only_message_truncated_to_1000(self):
        many = [{"type": "t" * 50} for _ in range(50)]
        _, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": many, "auto_confirm_failed": [],
        })
        assert message.startswith("warnings: ")
        assert len(message) == ERROR_MESSAGE_MAX

    def test_negative_total_guard(self):
        """分组数缺失时降级为 0，不产生负的 success（读数会误导排查）"""
        status, total, success, failed, _ = _derive_log_fields("snapshot_generate", {
            "warnings": [], "auto_confirm_failed": [],
        })
        assert (status, total, success, failed) == ("success", 0, 0, 0)

    def test_failed_portfolios_is_partial_success_with_detail(self):
        """#715：fail-fast 中断回补的组合计入 records_failed → partial_success，
        error_message 带 组合@日期 与错误码，运维据此定位「当日快照未成功」。"""
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 2,
            "warnings": [], "auto_confirm_failed": [],
            "failed_portfolios": [
                {"portfolio_code": "P1", "date": "2025-09-02",
                 "code": "MISSING_NAV", "error": "缺净值"},
            ],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (2, 1, 1)
        assert message == "快照生成失败: P1@2025-09-02 MISSING_NAV: 缺净值"

    def test_failed_portfolios_and_auto_confirm_failed_are_both_counted(self):
        """两类失败分属不同组合（P1 fail-fast、P2 自动确认失败）：records_failed 各计一次，
        error_message 分段（快照失败段在前）。"""
        status, total, success, failed, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 3,
            "warnings": [],
            "auto_confirm_failed": [{"code": "NEGATIVE_CASH", "error": "负现金", "portfolio_code": "P2"}],
            "failed_portfolios": [
                {"portfolio_code": "P1", "date": "2025-09-02",
                 "code": "MISSING_NAV", "error": "缺净值"},
            ],
        })
        assert status == "partial_success"
        assert (total, success, failed) == (3, 1, 2)
        assert 0 <= failed <= total and total == success + failed
        assert message == "快照生成失败: P1@2025-09-02 MISSING_NAV: 缺净值 | NEGATIVE_CASH: 负现金"

    def test_failed_portfolios_message_truncated_to_1000(self):
        many = [
            {"portfolio_code": "P" * 20, "date": "2025-09-02",
             "code": "MISSING_NAV", "error": "x" * 100}
            for _ in range(50)
        ]
        _, _, _, _, message = _derive_log_fields("snapshot_generate", {
            "portfolios_processed": 1, "warnings": [], "auto_confirm_failed": [],
            "failed_portfolios": many,
        })
        assert len(message) == ERROR_MESSAGE_MAX


class TestRunnerAttachesPortfolioCodeForDedup:
    """串联守门（#715 复审 Suggestion 1）：Blocker 2 的「按唯一组合去重计数」依赖 runner
    在 `_generate_snapshots_for_date` 里给每条 `auto_confirm_failed` 附 `portfolio_code`
    （task_runner.py 附件行），而计数逻辑在 `_derive_log_fields`——两处之间此前没有用例
    串起来：删掉附件行时上面所有纯函数用例仍全绿，`records_failed` 会静默退化为 0
    （终态写着 partial_success 却报 0 失败，比负数更难发现）。本用例真跑 runner，钉住契约。
    """

    def test_multi_day_backfill_one_portfolio_counts_once(self, test_db, monkeypatch):
        """一个组合在多日回补里产生多条 auto_confirm_failed（真实条目**不带**组合身份）：
        runner 须为每条补上 portfolio_code，去重后 (total, success, failed) == (1, 0, 1)。
        删掉附件行 → 条目缺 portfolio_code → failed 退化为 0 → 本用例红。"""
        from decimal import Decimal

        from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
        from app.models.trading_calendar import TradingCalendar
        from app.services import snapshot_service
        from app.services.task_runner import _generate_snapshots_for_date
        from tests.factories import create_portfolio

        # 从种子日历取连续 4 个交易日 d0<d1<d2<d3：最新快照落在 d0、target=d3，
        # 回补循环覆盖 d1/d2/d3 三天（next_trading_day 沿开放日链推进，与日历间隔无关）。
        open_days = [
            row.calendar_date
            for row in test_db.query(TradingCalendar)
            .filter_by(is_open=True)
            .order_by(TradingCalendar.calendar_date)
            .limit(4)
            .all()
        ]
        d0, d3 = open_days[0], open_days[3]

        create_portfolio(
            test_db, code="P_DEDUP", name="去重组合",
            status="active", auto_snapshot_enabled=True,
        )
        test_db.add(PortfolioValueSnapshot(
            portfolio_code="P_DEDUP", snapshot_date=d0,
            total_value=Decimal("10000"), total_shares=Decimal("10000"),
            unit_price=Decimal("1.0000"),
        ))
        test_db.commit()

        # 生成 no-op 成功；自动确认每天回一条**不带 portfolio_code** 的失败条目
        # （还原真实 auto_confirm_after_snapshot 的形态：只带 subscription/event 粒度字段）。
        monkeypatch.setattr(
            snapshot_service, "generate_daily_snapshots",
            lambda db, portfolio_code, target_date: {"warnings": []},
        )
        monkeypatch.setattr(
            snapshot_service, "auto_confirm_after_snapshot",
            lambda db, portfolio_code, snapshot_date: [
                {"action": "auto_confirm_failed", "code": "NEGATIVE_CASH",
                 "error": "负现金", "id": 1, "sub_type": "subscribe"},
            ],
        )

        outcome = _generate_snapshots_for_date(test_db, d3)

        # d1/d2/d3 三天各一条失败，同属一个组合
        assert len(outcome["auto_confirm_failed"]) == 3
        assert outcome["portfolios_processed"] == 1
        # 契约本体：runner 为每条补上 portfolio_code（删附件行即缺，下面归一会退化为 0 失败）
        assert all(
            r.get("portfolio_code") == "P_DEDUP" for r in outcome["auto_confirm_failed"]
        )
        # 归一：一个组合 → total=1；三条失败同组合去重 → failed=1、success=0、守恒
        status, total, success, failed, _ = _derive_log_fields("snapshot_generate", outcome)
        assert status == "partial_success"
        assert (total, success, failed) == (1, 0, 1)
        assert 0 <= failed <= total and total == success + failed


class TestOtherTaskDerivation:
    """trading_calendar_sync / log_cleanup：failed 留 None（未度量）"""

    def test_calendar_sync_counts_synced_days(self):
        status, total, success, failed, message = _derive_log_fields(
            "trading_calendar_sync", {"synced_count": 365, "year": 2026}
        )
        assert (status, total, success, failed, message) == ("success", 365, 365, None, None)

    def test_log_cleanup_sums_deleted_rows(self):
        status, total, success, failed, message = _derive_log_fields("log_cleanup", {
            "login_logs": 3, "audit_logs": 4, "nav_sync_details": 5,
            "task_logs": 2, "error_logs": 1,
        })
        # 5 类删除量求和 = 15；failed 未度量故为 None，不是 0
        assert (status, total, success, failed, message) == ("success", 15, 15, None, None)

    def test_log_cleanup_ignores_non_int_values(self):
        _, total, success, _, _ = _derive_log_fields(
            "log_cleanup", {"login_logs": 2, "note": "oops"}
        )
        assert (total, success) == (2, 2)
