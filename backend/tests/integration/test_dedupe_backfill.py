"""#997 D1-A 历史 dedupe_key 回填的集成测试。

直接构造 ORM 历史行（包括 REST 已不允许的半取消/缺腿形态），验证：
固定 ID 基线、dry-run/apply、批次提交、整组重复留 NULL、取消/子记录/
现金异常、已有 key 不覆盖，以及同基线重跑无 UPDATE。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  # 注册全部模型到 Base.metadata
from app.models.base import Base
from app.models.share_change_event import ShareChangeEvent
from app.models.subscription import Subscription
from app.models.trade import Trade
from app.services.dedupe_guard import (
    share_event_dedupe_hash,
    subscription_dedupe_hash,
)


def _load_script_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "backfill_dedupe_keys.py"
    spec = importlib.util.spec_from_file_location("backfill_dedupe_keys_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


backfill = _load_script_module()

PORT = "E2E_PORT"
INVESTOR = "ADMIN"
PLAT_A = "MYCF"
PLAT_B = "HBZQ"
PRODUCT = "000300.OF"
MARKET = "CN_OTC"
DAY = date(2026, 11, 16)
OTHER_DAY = date(2026, 11, 17)


# ---------------------------------------------------------------------------
# 构造器：均 flush，保证 id 与基线可见
# ---------------------------------------------------------------------------


def _subscription(
    db,
    *,
    # 历史行默认显式 NULL（部署前未托管）；冲突用例传入已托管 key 时原样保留。
    amount="1000",
    apply_date=DAY,
    status="pending",
    sub_type="subscribe",
    platform=PLAT_A,
    investor=INVESTOR,
    dedupe_key=None,
    allow_duplicate=False,
):
    # allow_duplicate=True 表示部署后新请求的逃生口行，必须保持 NULL；
    # 它与“历史尚未回填”的 NULL 来源不同，只靠固定 ID 基线区分。
    if allow_duplicate:
        assert dedupe_key is None
    row = Subscription(
        portfolio_code=PORT,
        investor_code=investor,
        platform_code=platform,
        sub_type=sub_type,
        amount=Decimal(amount) if amount is not None else None,
        shares=Decimal("10") if sub_type == "redeem" else None,
        apply_date=apply_date,
        status=status,
        dedupe_key=dedupe_key,
    )
    db.add(row)
    db.flush()
    return row


def _event(
    db,
    *,
    # 与 _subscription 相同：默认是待回填历史 NULL，而非主服务新写入的 key。
    event_type="cash_dividend",
    ex_date=DAY,
    platform=PLAT_A,
    status="pending",
    parent_event_id=None,
    shares_change=None,
    cash_change=None,
    dedupe_key=None,
    allow_duplicate=False,
):
    if allow_duplicate:
        assert dedupe_key is None
    row = ShareChangeEvent(
        portfolio_code=PORT,
        product_code=PRODUCT,
        market=MARKET,
        event_type=event_type,
        ex_date=ex_date,
        entitlement_date=ex_date,
        platform_code=platform,
        parent_event_id=parent_event_id,
        event_source="manual",
        shares_change=Decimal(shares_change) if shares_change is not None else None,
        cash_change=Decimal(cash_change) if cash_change is not None else None,
        status=status,
        dedupe_key=dedupe_key,
    )
    db.add(row)
    db.flush()
    return row


def _cash_group(
    db,
    group,
    *,
    # sell/buy 默认均为历史 NULL；已有 key 用例通过 sell_key/buy_key 显式保留。
    amount="1000",
    transfer_date=DAY,
    sell_status="confirmed",
    buy_status="confirmed",
    from_platform=PLAT_A,
    to_platform=PLAT_B,
    sell_key=None,
    buy_key=None,
    sell_product="CASH",
    buy_product="CASH",
    allow_duplicate=False,
):
    if allow_duplicate:
        assert sell_key is None and buy_key is None
    common = {
        "portfolio_code": PORT,
        "product_code": "CASH",
        "market": "",
        "transfer_group": group,
        "amount": Decimal(amount),
        "trade_date": transfer_date,
        "confirm_date": transfer_date,
    }
    sell = Trade(
        **{**common, "product_code": sell_product},
        platform_code=from_platform,
        trade_type="sell",
        status=sell_status,
        dedupe_key=sell_key,
    )
    buy = Trade(
        **{**common, "product_code": buy_product},
        platform_code=to_platform,
        trade_type="buy",
        status=buy_status,
        dedupe_key=buy_key,
    )
    db.add_all([sell, buy])
    db.flush()
    return sell, buy


def _baseline(db) -> dict[str, int]:
    db.flush()
    return backfill.current_max_baseline(db)


def _ids(rows) -> list[int]:
    return [row.id for row in rows]


def _row_ids(report, table, field="ids") -> list[int]:
    return [row_id for group in report["tables"][table]["duplicates"] for row_id in group[field]]


def _count_update_statements(engine, operation):
    statements: list[str] = []

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("UPDATE"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        result = operation()
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)
    return result, statements


# ---------------------------------------------------------------------------
# 核心 D1-A + dry-run/apply + 幂等
# ---------------------------------------------------------------------------


def test_dry_run_then_apply_d1a_groups_and_idempotent_rerun(test_db, test_engine):
    # 申赎：一个唯一组、一个两条活跃重复组、一个取消行。
    sub_unique = _subscription(test_db, amount="100")
    sub_dup = [_subscription(test_db, amount="200"), _subscription(test_db, amount="200")]
    sub_cancelled = _subscription(test_db, amount="300", status="cancelled")

    # 事件：分红三型归一族；子记录和 cancelled 不参与。
    event_unique = _event(test_db, event_type="share_split", platform=None)
    event_dup = [
        _event(test_db, event_type="cash_dividend"),
        _event(test_db, event_type="reinvest_dividend"),
    ]
    event_child = _event(
        test_db, event_type="cash_dividend", parent_event_id=event_unique.id
    )
    event_cancelled = _event(test_db, event_type="bonus_share", status="cancelled")

    # 现金：一个唯一组、两个同键活跃组、一个双腿取消组。
    cash_unique = _cash_group(test_db, "ct_unique", amount="100")
    cash_dup = [
        _cash_group(test_db, "ct_dup_a", amount="200"),
        _cash_group(test_db, "ct_dup_b", amount="200"),
    ]
    cash_cancelled = _cash_group(
        test_db,
        "ct_cancelled",
        amount="300",
        sell_status="cancelled",
        buy_status="cancelled",
    )
    baseline = _baseline(test_db)

    dry = backfill.run_backfill(test_db, baseline, dry_run=True, batch_size=2)
    assert dry["dry_run"] is True
    assert dry["baseline"] == baseline
    assert dry["totals"]["written"] == 0
    assert dry["totals"]["writable"] == 3
    assert dry["totals"]["would_write"] == 3
    assert dry["totals"]["duplicate_groups"] == 3
    assert dry["totals"]["duplicate_rows"] == 6
    assert dry["totals"]["cancelled"] == 3  # 三个表各一条/组
    assert dry["totals"]["child_rows"] == 1
    assert dry["totals"]["errors"] == 0
    assert dry["totals"]["structural_anomalies"] == 0
    assert dry["post_check"]["ok"] is True
    assert dry["tables"]["subscription"]["planned_batches"] == 1
    assert dry["tables"]["share_change_event"]["planned_batches"] == 1
    assert dry["tables"]["trade"]["planned_batches"] == 1

    test_db.expire_all()
    assert all(row.dedupe_key is None for row in test_db.query(Subscription).all())
    assert all(row.dedupe_key is None for row in test_db.query(ShareChangeEvent).all())
    assert all(row.dedupe_key is None for row in test_db.query(Trade).all())

    applied = backfill.run_backfill(
        test_db, baseline, dry_run=False, batch_size=2
    )
    assert applied["status"] == "completed", applied["error_details"][0].get("traceback")
    assert applied["totals"]["written"] == 3
    # 每表独立分批：三张表各 1 条。测试 Session 由外部 Connection 托管，
    # 脚本不得替测试夹具 commit，因此记录 3 个批次检查点而非真实 COMMIT。
    assert applied["totals"]["batches"] == 3
    assert applied["totals"]["flush_batches"] == 3
    assert applied["totals"]["committed_batches"] == 0
    assert applied["totals"]["duplicate_groups"] == 3
    assert applied["post_check"]["ok"] is True

    expected_sub = subscription_dedupe_hash(
        portfolio_code=PORT,
        investor_code=INVESTOR,
        platform_code=PLAT_A,
        sub_type="subscribe",
        apply_date=DAY,
        amount=Decimal("100.0000"),
    )
    expected_event = share_event_dedupe_hash(
        portfolio_code=PORT,
        product_code=PRODUCT,
        market=MARKET,
        event_type="share_split",
        ex_date=DAY,
        platform_code=None,
    )
    assert test_db.get(Subscription, sub_unique.id).dedupe_key == expected_sub
    assert test_db.get(ShareChangeEvent, event_unique.id).dedupe_key == expected_event
    assert test_db.get(Trade, cash_unique[0].id).dedupe_key
    assert test_db.get(Trade, cash_unique[1].id).dedupe_key is None

    for row in sub_dup:
        assert test_db.get(Subscription, row.id).dedupe_key is None
    for row in event_dup:
        assert test_db.get(ShareChangeEvent, row.id).dedupe_key is None
    for sell, buy in cash_dup:
        assert test_db.get(Trade, sell.id).dedupe_key is None
        assert test_db.get(Trade, buy.id).dedupe_key is None
    assert test_db.get(Subscription, sub_cancelled.id).dedupe_key is None
    assert test_db.get(ShareChangeEvent, event_child.id).dedupe_key is None
    assert test_db.get(ShareChangeEvent, event_cancelled.id).dedupe_key is None
    assert all(
        test_db.get(Trade, row_id).dedupe_key is None
        for sell, buy in [cash_cancelled]
        for row_id in (sell.id, buy.id)
    )

    assert set(_row_ids(applied, "subscription")) == set(_ids(sub_dup))
    assert set(_row_ids(applied, "share_change_event")) == set(_ids(event_dup))
    assert set(_row_ids(applied, "trade")) == {sell.id for sell, _ in cash_dup}
    cash_detail = applied["tables"]["trade"]["duplicates"][0]
    assert set(cash_detail["transfer_groups"]) == {"ct_dup_a", "ct_dup_b"}
    assert set(cash_detail["groups"]) == {"ct_dup_a", "ct_dup_b"}
    assert len(cash_detail["records"]) == 2
    assert {record["transfer_group"] for record in cash_detail["records"]} == {
        "ct_dup_a",
        "ct_dup_b",
    }

    def _rerun():
        return backfill.run_backfill(test_db, baseline, dry_run=False, batch_size=2)

    rerun, updates = _count_update_statements(test_engine, _rerun)
    assert updates == []
    assert rerun["totals"]["written"] == 0
    assert rerun["totals"]["batches"] == 0
    assert rerun["totals"]["flush_batches"] == 0
    assert rerun["totals"]["writable"] == 0
    assert rerun["totals"]["existing_keys"] == 3
    # 重复 NULL 组每次仍完整报告，不能因重跑而静默消失。
    assert rerun["totals"]["duplicate_groups"] == 3
    assert rerun["totals"]["duplicate_rows"] == 6
    assert rerun["post_check"]["ok"] is True


def test_batch_size_one_commits_each_row(test_db):
    rows = [_subscription(test_db, amount=str(100 + i)) for i in range(3)]
    baseline = _baseline(test_db)
    report = backfill.run_backfill(
        test_db, baseline, dry_run=False, batch_size=1
    )
    assert report["tables"]["subscription"]["written"] == 3
    assert report["tables"]["subscription"]["batches"] == 3
    assert report["tables"]["subscription"]["flush_batches"] == 3
    assert report["tables"]["subscription"]["committed_batches"] == 0
    assert report["tables"]["subscription"]["planned_batches"] == 3
    assert all(test_db.get(Subscription, row.id).dedupe_key for row in rows)


# ---------------------------------------------------------------------------
# 固定基线
# ---------------------------------------------------------------------------


def test_standalone_session_commits_batches_and_persists(tmp_path):
    """独立 Engine Session（CLI 形态）必须真实按批 COMMIT。"""
    engine = create_engine(f"sqlite:///{tmp_path / 'backfill-standalone.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    db = SessionFactory()
    try:
        rows = [
            _subscription(db, amount=str(1200 + i), dedupe_key=None)
            for i in range(3)
        ]
        baseline = backfill.current_max_baseline(db)
        db.commit()
        row_ids = [row.id for row in rows]

        report = backfill.run_backfill(
            db, baseline, dry_run=False, batch_size=1
        )
        assert report["tables"]["subscription"]["written"] == 3
        assert report["tables"]["subscription"]["batches"] == 3
        assert report["tables"]["subscription"]["committed_batches"] == 3
        assert report["tables"]["subscription"]["flush_batches"] == 0
    finally:
        db.close()

    verifier = SessionFactory()
    try:
        persisted = [verifier.get(Subscription, row_id) for row_id in row_ids]
        assert all(row.dedupe_key for row in persisted)
    finally:
        verifier.close()
        engine.dispose()


def test_fixed_baseline_excludes_new_allow_duplicate_rows(test_db):
    old_sub = _subscription(test_db, amount="700")
    old_event = _event(test_db, event_type="share_split", platform=None)
    old_cash = _cash_group(test_db, "ct_old", amount="700")
    baseline = _baseline(test_db)

    # 模拟部署后新请求以 allow_duplicate=true 写入：没有来源标记列，
    # 只能依靠“ID > 固定基线”排除，不能在重跑时补 key。
    new_sub = _subscription(test_db, amount="700", allow_duplicate=True)
    new_event = _event(
        test_db, event_type="share_split", platform=None, allow_duplicate=True
    )
    new_cash = _cash_group(
        test_db, "ct_new", amount="700", allow_duplicate=True
    )
    _baseline(test_db)  # 只 flush，不改变已固定的 baseline

    report = backfill.run_backfill(test_db, baseline, dry_run=False)
    assert report["totals"]["written"] == 3
    assert report["tables"]["subscription"]["duplicate_groups"] == 0
    assert report["tables"]["share_change_event"]["duplicate_groups"] == 0
    assert report["tables"]["trade"]["duplicate_groups"] == 0

    assert test_db.get(Subscription, old_sub.id).dedupe_key is not None
    assert test_db.get(ShareChangeEvent, old_event.id).dedupe_key is not None
    assert test_db.get(Trade, old_cash[0].id).dedupe_key is not None
    assert test_db.get(Subscription, new_sub.id).dedupe_key is None
    assert test_db.get(ShareChangeEvent, new_event.id).dedupe_key is None
    assert test_db.get(Trade, new_cash[0].id).dedupe_key is None


def test_explicit_three_baselines_are_inclusive_and_required(test_db):
    first = _subscription(test_db, amount="801")
    second = _subscription(test_db, amount="802")
    cutoff = first.id

    values = backfill.resolve_baseline(
        test_db,
        subscription_before_id=cutoff,
        share_event_before_id=0,
        trade_before_id=0,
    )
    assert values == {
        "subscription": cutoff,
        "share_change_event": 0,
        "trade": 0,
    }
    report = backfill.run_backfill(test_db, values, dry_run=True)
    assert report["tables"]["subscription"]["scanned"] == 1
    assert report["tables"]["subscription"]["writable"] == 1
    assert report["tables"]["share_change_event"]["scanned"] == 0
    assert report["tables"]["trade"]["scanned"] == 0
    assert second.id > cutoff

    with pytest.raises(backfill.BaselineError):
        backfill.resolve_baseline(test_db, before_id=None)
    # 共同 --before-id 本身即可补齐未单独指定的表；显式三参只在没有共同值时必填。
    assert backfill.resolve_baseline(test_db, before_id=10) == {
        "subscription": 10,
        "share_change_event": 10,
        "trade": 10,
    }
    with pytest.raises(backfill.BaselineError):
        backfill.resolve_baseline(
            test_db,
            before_id=None,
            subscription_before_id=10,
            share_event_before_id=None,
            trade_before_id=None,
        )
    with pytest.raises(backfill.BaselineError):
        backfill.normalize_baseline(
            {"subscription": 1, "share_change_event": 2}  # 缺 trade
        )
    for invalid in (None, -1, "not-an-int", True):
        with pytest.raises(backfill.BaselineError):
            backfill.normalize_baseline(
                {
                    "subscription": invalid,
                    "share_change_event": 0,
                    "trade": 0,
                }
            )


def test_common_before_id_can_be_overridden_per_table(test_db):
    sub = _subscription(test_db, amount="810")
    event = _event(test_db)
    baseline = _baseline(test_db)
    resolved = backfill.resolve_baseline(
        test_db,
        before_id=0,
        subscription_before_id=sub.id,
        share_event_before_id=event.id,
        trade_before_id=baseline["trade"],
    )
    assert resolved["subscription"] == sub.id
    assert resolved["share_change_event"] == event.id
    assert resolved["trade"] == baseline["trade"]

    max_baseline = backfill.resolve_baseline(test_db, use_max_id=True)
    assert max_baseline == baseline
    with pytest.raises(backfill.BaselineError):
        backfill.resolve_baseline(test_db, use_max_id=True, before_id=1)

    direct = backfill.run_backfill(test_db, before_id=0, dry_run=True)
    assert direct["baseline"] == {
        "subscription": 0,
        "share_change_event": 0,
        "trade": 0,
    }
    assert backfill._parse_before_id_values(["1", "2", "3"]) == [1, 2, 3]
    assert backfill._parse_before_id_values(["1,2,3"]) == [1, 2, 3]
    assert backfill.normalize_baseline([1, 2, 3]) == {
        "subscription": 1,
        "share_change_event": 2,
        "trade": 3,
    }
    with pytest.raises(backfill.BaselineError):
        backfill._parse_before_id_values(["1", "2"])


def test_baseline_file_accepts_report_and_nested_tables(tmp_path):
    report_path = tmp_path / "backfill-report.json"
    report_path.write_text(
        '{"baseline": {"subscription": 4, "share_change_event": 5, "trade": 6}}',
        encoding="utf-8",
    )
    loaded = backfill._load_baseline_file(str(report_path))
    assert backfill.normalize_baseline(loaded) == {
        "subscription": 4,
        "share_change_event": 5,
        "trade": 6,
    }

    full_report = {
        "tables": {
            "subscription": {"before_id": 7},
            "share_change_event": {"before_id": 8},
            "trade": {"before_id": 9},
        }
    }
    report_path.write_text(json.dumps(full_report), encoding="utf-8")
    assert backfill.normalize_baseline(
        backfill._load_baseline_file(str(report_path))
    ) == {"subscription": 7, "share_change_event": 8, "trade": 9}


# ---------------------------------------------------------------------------
# 已有 key / 冲突 / 错误
# ---------------------------------------------------------------------------


def test_existing_keys_and_hash_owners_are_never_overwritten(test_db):
    wrong = _subscription(test_db, amount="900", dedupe_key="existing-not-replaced")

    target = _subscription(test_db, amount="901")
    baseline = _baseline(test_db)
    target_hash = subscription_dedupe_hash(
        portfolio_code=PORT,
        investor_code=INVESTOR,
        platform_code=PLAT_A,
        sub_type="subscribe",
        apply_date=DAY,
        amount=Decimal("901.0000"),
    )
    # 基线外已有另一行持有目标 hash；模拟部署后新写入的同键活跃行。
    owner = _subscription(test_db, amount="901", dedupe_key=target_hash)
    already_hash = subscription_dedupe_hash(
        portfolio_code=PORT,
        investor_code=INVESTOR,
        platform_code=PLAT_A,
        sub_type="subscribe",
        apply_date=DAY,
        amount=Decimal("902.0000"),
    )
    already = _subscription(test_db, amount="902", dedupe_key=already_hash)

    report = backfill.run_backfill(test_db, baseline, dry_run=False)
    assert test_db.get(Subscription, wrong.id).dedupe_key == "existing-not-replaced"
    assert test_db.get(Subscription, target.id).dedupe_key is None
    assert test_db.get(Subscription, owner.id).dedupe_key == target_hash
    assert test_db.get(Subscription, already.id).dedupe_key == already_hash
    assert report["tables"]["subscription"]["existing_keys"] == 0
    # wrong 在基线内；already 在基线后（其 hash 在取基线之后构造）。
    conflicts = report["tables"]["subscription"]["conflicts"]
    assert {item["reason"] for item in conflicts} == {
        "row_has_different_existing_key",
        "hash_already_owned",
    }
    owned = next(item for item in conflicts if item["reason"] == "hash_already_owned")
    assert owned["id"] == target.id
    assert owned["existing_key_owner_ids"] == [owner.id]
    assert report["totals"]["written"] == 0


def test_correct_existing_key_counts_as_existing_and_is_untouched(test_db):
    expected = subscription_dedupe_hash(
        portfolio_code=PORT,
        investor_code=INVESTOR,
        platform_code=PLAT_A,
        sub_type="subscribe",
        apply_date=DAY,
        amount=Decimal("910.0000"),
    )
    row = _subscription(test_db, amount="910", dedupe_key=expected)
    baseline = _baseline(test_db)
    report = backfill.run_backfill(test_db, baseline, dry_run=False)
    assert report["tables"]["subscription"]["existing_keys"] == 1
    assert report["totals"]["written"] == 0
    assert test_db.get(Subscription, row.id).dedupe_key == expected


def test_normalization_error_is_reported_without_stopping_other_tables(test_db):
    bad = _subscription(test_db, amount="1", sub_type="unknown")
    good_event = _event(test_db, event_type="share_split", platform=None)
    baseline = _baseline(test_db)
    report = backfill.run_backfill(test_db, baseline, dry_run=False)
    assert report["status"] == "completed_with_errors"
    assert report["totals"]["errors"] == 1
    assert report["error_details"][0]["table"] == "subscription"
    assert report["error_details"][0]["id"] == bad.id
    assert test_db.get(Subscription, bad.id).dedupe_key is None
    assert test_db.get(ShareChangeEvent, good_event.id).dedupe_key is not None
    assert report["totals"]["written"] == 1


# ---------------------------------------------------------------------------
# 取消、子记录与现金结构异常
# ---------------------------------------------------------------------------


def test_cancelled_child_and_cash_anomalies_are_reported(test_db):
    cancelled_sub = _subscription(test_db, amount="1000", status="cancelled")
    cancelled_parent = _event(
        test_db, event_type="share_merge", platform=None, status="cancelled"
    )
    child = _event(
        test_db,
        event_type="cash_dividend",
        parent_event_id=cancelled_parent.id,
        status="confirmed",
    )

    both_cancelled = _cash_group(
        test_db,
        "ct_both_cancel",
        sell_status="cancelled",
        buy_status="cancelled",
    )
    half_cancelled = _cash_group(
        test_db,
        "ct_half_cancel",
        sell_status="cancelled",
        buy_status="confirmed",
    )
    mismatch = _cash_group(test_db, "ct_amount_mismatch", amount="1000")
    # 直接改 buy 金额，构造历史异常；不能经过业务校验。
    mismatch[1].amount = Decimal("999.0000")
    test_db.flush()

    incomplete_sell = Trade(
        portfolio_code=PORT,
        platform_code=PLAT_A,
        product_code="CASH",
        market="",
        trade_type="sell",
        transfer_group="ct_incomplete",
        amount=Decimal("1000"),
        trade_date=DAY,
        status="confirmed",
        dedupe_key=None,
    )
    rebal_leg = Trade(
        portfolio_code=PORT,
        platform_code=PLAT_A,
        product_code="CASH",
        market="",
        trade_type="buy",
        transfer_group="rebal_ignore_me",
        amount=Decimal("1000"),
        trade_date=DAY,
        status="confirmed",
        dedupe_key=None,
    )
    test_db.add_all([incomplete_sell, rebal_leg])
    test_db.flush()
    baseline = _baseline(test_db)

    report = backfill.run_backfill(test_db, baseline, dry_run=False)
    tables = report["tables"]
    assert tables["subscription"]["cancelled"] == 1
    assert tables["share_change_event"]["cancelled"] == 1
    assert tables["share_change_event"]["child_rows"] == 1
    assert tables["trade"]["cancelled"] == 1
    assert tables["trade"]["cancelled_rows"] == 2
    assert tables["trade"]["ignored_rows"] == 1
    assert tables["trade"]["structural_anomalies"] == 3
    assert tables["trade"]["errors"] == 0

    reasons = {item["reason"] for item in tables["trade"]["anomaly_details"]}
    assert reasons == {"half_cancelled", "amount_mismatch", "incomplete_or_extra_legs"}
    half = next(
        item for item in tables["trade"]["anomaly_details"]
        if item["reason"] == "half_cancelled"
    )
    assert half["transfer_group"] == "ct_half_cancel"
    assert set(half["ids"]) == {half_cancelled[0].id, half_cancelled[1].id}

    assert test_db.get(Subscription, cancelled_sub.id).dedupe_key is None
    assert test_db.get(ShareChangeEvent, cancelled_parent.id).dedupe_key is None
    assert test_db.get(ShareChangeEvent, child.id).dedupe_key is None
    assert all(
        test_db.get(Trade, row_id).dedupe_key is None
        for pair in (both_cancelled, half_cancelled, mismatch)
        for leg in pair
        for row_id in (leg.id,)
    )
    assert test_db.get(Trade, incomplete_sell.id).dedupe_key is None
    assert test_db.get(Trade, rebal_leg.id).dedupe_key is None
    assert report["totals"]["written"] == 0


def test_half_cancelled_group_joining_same_key_blocks_whole_duplicate_group(test_db):
    normal = _cash_group(test_db, "ct_normal", amount="1000")
    half = _cash_group(
        test_db,
        "ct_half_same_key",
        amount="1000",
        sell_status="cancelled",
        buy_status="confirmed",
    )
    baseline = _baseline(test_db)

    report = backfill.run_backfill(test_db, baseline, dry_run=False)

    assert report["tables"]["trade"]["duplicate_groups"] == 1
    assert report["tables"]["trade"]["duplicate_rows"] == 2
    duplicate = report["tables"]["trade"]["duplicates"][0]
    assert set(duplicate["transfer_groups"]) == {"ct_normal", "ct_half_same_key"}
    assert set(duplicate["ids"]) == {normal[0].id, half[0].id}
    assert test_db.get(Trade, normal[0].id).dedupe_key is None
    assert test_db.get(Trade, half[0].id).dedupe_key is None
    assert report["totals"]["written"] == 0


def test_half_cancelled_with_existing_buy_key_still_joins_duplicate_group(test_db):
    normal = _cash_group(test_db, "ct_normal_buy_key", amount="1000")
    half = _cash_group(
        test_db,
        "ct_half_buy_key",
        amount="1000",
        sell_status="cancelled",
        buy_status="confirmed",
    )
    half[1].dedupe_key = "unexpected-existing-buy-key"
    test_db.commit()
    baseline = _baseline(test_db)

    report = backfill.run_backfill(test_db, baseline, dry_run=False)

    assert report["tables"]["trade"]["duplicate_groups"] == 1
    duplicate = report["tables"]["trade"]["duplicates"][0]
    assert set(duplicate["transfer_groups"]) == {
        "ct_normal_buy_key", "ct_half_buy_key"
    }
    assert test_db.get(Trade, normal[0].id).dedupe_key is None
    assert test_db.get(Trade, half[0].id).dedupe_key is None
    assert test_db.get(Trade, half[1].id).dedupe_key == "unexpected-existing-buy-key"
    assert any(
        item["reason"] == "unexpected_existing_key_on_buy"
        for item in report["conflicts"]
    )
    assert report["totals"]["written"] == 0


def test_planned_hash_is_not_written_after_source_amount_changes(test_db):
    row = _subscription(test_db, amount="100")
    table_report = backfill._empty_table_report(row.id)
    with test_db.no_autoflush:
        entries = backfill._subscription_entries(test_db, row.id, table_report)
        writes = backfill._plan_table(
            test_db, "subscription", entries, table_report, batch_size=500
        )
    assert len(writes) == 1

    # 模拟扫描/规划后、条件 UPDATE 前另一请求修改自然键源字段。
    row.amount = Decimal("999")
    test_db.flush()
    backfill._execute_writes(
        test_db,
        "subscription",
        row.id,
        writes,
        table_report,
        dry_run=False,
        batch_size=500,
    )

    assert table_report["written"] == 0
    assert table_report["conflicts"][0]["reason"] == "conditional_update_missed"
    test_db.expire_all()
    current = test_db.get(Subscription, row.id)
    assert current.amount == Decimal("999.0000")
    assert current.dedupe_key is None


def test_dry_run_does_not_autoflush_uncommitted_orm_changes(test_db, test_engine):
    row = _subscription(test_db, amount="100")
    baseline = _baseline(test_db)
    row.amount = Decimal("200")  # 故意不 flush

    report, statements = _count_update_statements(
        test_engine,
        lambda: backfill.run_backfill(test_db, baseline, dry_run=True),
    )

    assert report["dry_run"] is True
    assert statements == []
    assert row.amount == Decimal("200")


def test_duplicate_null_group_reports_external_key_owner(test_db):
    duplicates = [_subscription(test_db, amount="100") for _ in range(2)]
    baseline = _baseline(test_db)
    target_hash = subscription_dedupe_hash(
        portfolio_code=PORT,
        investor_code=INVESTOR,
        platform_code=PLAT_A,
        sub_type="subscribe",
        apply_date=DAY,
        amount=Decimal("100.0000"),
    )
    owner = _subscription(test_db, amount="100", dedupe_key=target_hash)

    report = backfill.run_backfill(test_db, baseline, dry_run=False)

    assert all(test_db.get(Subscription, row.id).dedupe_key is None for row in duplicates)
    conflict = next(
        item for item in report["conflicts"]
        if item["reason"] == "duplicate_hash_already_owned_outside_group"
    )
    assert conflict["existing_key_owner_ids"] == [owner.id]
    assert set(conflict["duplicate_ids"]) == {row.id for row in duplicates}


def test_cross_portfolio_group_reports_single_portfolio_mismatch(test_db):
    from tests.factories import create_portfolio

    other = create_portfolio(test_db, code="DKL_OTHER_PORT", status="active")
    sell, buy = _cash_group(test_db, "ct_cross_portfolio")
    buy.portfolio_code = other.code
    test_db.flush()
    baseline = _baseline(test_db)

    report = backfill.run_backfill(test_db, baseline, dry_run=False)

    anomalies = [
        item for item in report["anomaly_details"]
        if item["reason"] == "portfolio_mismatch"
    ]
    assert len(anomalies) == 1
    assert set(anomalies[0]["ids"]) == {sell.id, buy.id}
    assert report["tables"]["trade"]["structural_anomalies"] == 1


def test_update_error_with_disappeared_savepoint_keeps_original_error(
    test_db, monkeypatch
):
    row = _subscription(test_db, amount="100")
    table_report = backfill._empty_table_report(row.id)
    with test_db.no_autoflush:
        entries = backfill._subscription_entries(test_db, row.id, table_report)
        writes = backfill._plan_table(
            test_db, "subscription", entries, table_report, batch_size=500
        )
    assert len(writes) == 1

    created_savepoints = []
    original_begin_nested = test_db.begin_nested

    def begin_nested():
        savepoint = original_begin_nested()
        created_savepoints.append(savepoint)
        return savepoint

    def fail_update(*args, **kwargs):
        raise OperationalError(
            "UPDATE subscription SET dedupe_key=...",
            {},
            Exception(1213, "Deadlock found when trying to get lock"),
        )

    monkeypatch.setattr(test_db, "begin_nested", begin_nested)
    # 模拟 MySQL 1213 已回滚整笔事务：原 savepoint 不再是当前事务。
    monkeypatch.setattr(test_db, "get_nested_transaction", lambda: None)
    monkeypatch.setattr(test_db, "execute", fail_update)

    backfill._execute_writes(
        test_db,
        "subscription",
        row.id,
        writes,
        table_report,
        dry_run=False,
        batch_size=500,
    )

    assert len(created_savepoints) == 1
    # 旧实现会对已消失的保存点再发 ROLLBACK，并可能以 1305 掩盖 1213。
    assert created_savepoints[0].is_active is True
    assert table_report["write_aborted"] is True
    assert table_report["unprocessed_writes"] == 0
    assert table_report["errors"] == 1
    assert table_report["error_details"][0]["reason"] == "update_failed"
    assert "1213" in table_report["error_details"][0]["error"]
    created_savepoints[0].rollback()
