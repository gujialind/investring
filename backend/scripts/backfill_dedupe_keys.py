#!/usr/bin/env python3
"""#997 D1-A：回填历史录入记录的 ``dedupe_key``。

安全边界
--------
* **固定基线**：只处理 ``id <= before_id`` 的历史行。三个表的基线都必须是
  非负整数（空表用 0），绝不把 None 解释成“扫描全表”。首次盘点可用
  ``--max-id`` 显式取得当前各表 max(id)，之后 dry-run/apply 都应复用报告中
  的 ``baseline``（``--baseline report.json``）。
* **D1-A**：同一自然键存在多个活跃候选时，整组保持 NULL，并在
  ``duplicates`` 中列出全部 ID、状态及 transfer_group；不选“最早一条”，
  不合并、取消或删除业务行。
* **不覆盖已有 key**：行上已有非空 key 时保持原值；候选哈希已被基线外或
  其他行占用时也不写入。更新语句额外带 ``dedupe_key IS NULL`` 条件。
* 申赎只处理 pending/confirmed；份额事件只处理顶层 pending/confirmed；
  现金转移按完整组处理，只有 sell 腿写 key。两腿均 cancelled 才跳过，
  半取消/缺腿/多腿/金额或平台结构不一致均报告为异常。
* apply 在独立 Session 中按 batch-size 提交；若调用方传入由外部
  Connection 托管的 Session（测试/嵌入式事务），则只记录批次检查点，
  不替调用方 commit。dry-run 不执行 UPDATE、不 commit。

报告始终是 stdout 上的单个 JSON 对象，不包含 DSN、用户名或令牌。
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping, Sequence

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import func, select, update  # noqa: E402
from sqlalchemy.engine import Connection  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.constants.share_change_events import ACTIVE_SHARE_EVENT_STATUSES  # noqa: E402
from app.models.share_change_event import ShareChangeEvent  # noqa: E402
from app.models.subscription import Subscription  # noqa: E402
from app.models.trade import Trade  # noqa: E402
from app.services.dedupe_guard import (  # noqa: E402
    compute_cash_transfer_dedupe_key,
    compute_share_event_dedupe_key,
    compute_subscription_dedupe_key,
    hash_dedupe_key,
    is_dedupe_unique_violation,
)
from app.utils.quantize import quantize_amount  # noqa: E402


TABLE_MODELS = {
    "subscription": Subscription,
    "share_change_event": ShareChangeEvent,
    "trade": Trade,
}
TABLE_NAMES = tuple(TABLE_MODELS)
BASELINE_ALIASES = {
    "subscription": "subscription",
    "subscriptions": "subscription",
    "subscription_before_id": "subscription",
    "subscription_max_id": "subscription",
    "share_change_event": "share_change_event",
    "share_change_events": "share_change_event",
    "share_event": "share_change_event",
    "share_event_before_id": "share_change_event",
    "share_event_max_id": "share_change_event",
    "share_change_event_before_id": "share_change_event",
    "share_change_event_max_id": "share_change_event",
    "event": "share_change_event",
    "event_before_id": "share_change_event",
    "trade": "trade",
    "trades": "trade",
    "cash": "trade",
    "cash_transfer": "trade",
    "trade_before_id": "trade",
    "trade_max_id": "trade",
}
ACTIVE_STATUSES = frozenset({"pending", "confirmed"})
DEDUPE_INDEXES = {
    "subscription": "uq_subscription_dedupe_key",
    "share_change_event": "uq_share_change_event_dedupe_key",
    "trade": "uq_trade_dedupe_key",
}
DEFAULT_BATCH_SIZE = 500


class BaselineError(ValueError):
    """基线缺失或非法；调用方必须拒绝运行，而不是退回全表 NULL 扫描。"""


# ---------------------------------------------------------------------------
# 基线与报告骨架
# ---------------------------------------------------------------------------


def _non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise BaselineError(f"{name} 必须是非负整数，不能是 bool")
    if isinstance(value, float) and not math.isfinite(value):
        raise BaselineError(f"{name} 必须是有限整数，实际为 {value!r}")
    try:
        if isinstance(value, (float, Decimal)) and value != int(value):
            raise BaselineError(f"{name} 必须是整数，不能截断小数: {value!r}")
        parsed = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BaselineError(f"{name} 必须是非负整数，实际为 {value!r}") from exc
    if parsed < 0:
        raise BaselineError(f"{name} 必须 >= 0，实际为 {parsed}")
    return parsed


def normalize_baseline(values: Mapping[str, Any] | Sequence[Any] | None) -> dict[str, int]:
    """校验并规范化三表基线；缺任一表都失败，None/空串绝不视为无上限。

    除 ``{"subscription": 123}`` 外，也接受盘点报告常见的嵌套形态
    ``{"subscription": {"before_id": 123}}``（或 ``max_id``），以及按
    subscription/share_change_event/trade 排列的三值序列。
    """
    if isinstance(values, Sequence) and not isinstance(values, (str, bytes, bytearray)):
        if len(values) != 3:
            raise BaselineError("三表基线序列必须恰好包含 3 个 ID")
        values = dict(zip(TABLE_NAMES, values, strict=True))
    if not isinstance(values, Mapping):
        raise BaselineError("必须提供包含三个表的 before-id 基线")
    # 直接传入此前完整报告时也能恢复基线；文件加载器另有同样的解包逻辑。
    if isinstance(values.get("baseline"), Mapping):
        values = values["baseline"]
    elif isinstance(values.get("before_ids"), Mapping):
        values = values["before_ids"]
    elif isinstance(values.get("max_ids"), Mapping):
        values = values["max_ids"]
    elif isinstance(values.get("tables"), Mapping) and all(
        name in values["tables"] for name in TABLE_NAMES
    ):
        values = values["tables"]
    common = values.get("before_id", values.get("max_id"))
    normalized: dict[str, int] = {}
    for key, value in values.items():
        canonical = BASELINE_ALIASES.get(str(key))
        if canonical is None:
            continue
        if isinstance(value, Mapping):
            for nested_key in ("before_id", "max_id", "id"):
                if nested_key in value:
                    value = value[nested_key]
                    break
            else:
                raise BaselineError(f"{key} 的基线对象缺少 before_id/max_id")
        parsed = _non_negative_int(value, str(key))
        if canonical in normalized and normalized[canonical] != parsed:
            raise BaselineError(f"{key} 与前面的同表基线冲突: {parsed} != {normalized[canonical]}")
        normalized[canonical] = parsed
    if common is not None:
        common_value = _non_negative_int(common, "before_id")
        for name in TABLE_NAMES:
            normalized.setdefault(name, common_value)
    missing = [name for name in TABLE_NAMES if name not in normalized]
    if missing:
        raise BaselineError(
            "缺少基线: " + ", ".join(missing)
            + "；请用 --max-id 或显式提供三个 before-id，禁止默认全表扫描"
        )
    return {name: normalized[name] for name in TABLE_NAMES}


def current_max_baseline(db: Session) -> dict[str, int]:
    """显式取得当前三表 max(id)；空表返回 0 而非 None。"""
    result: dict[str, int] = {}
    for name, model in TABLE_MODELS.items():
        with db.no_autoflush:
            value = db.scalar(select(func.max(model.id)))
        result[name] = int(value or 0)
    return result


# 语义化别名，便于盘点脚本/测试复用。
resolve_baseline_from_db = current_max_baseline


def resolve_baseline(
    db: Session,
    *,
    before_id: int | None = None,
    subscription_before_id: int | None = None,
    share_event_before_id: int | None = None,
    trade_before_id: int | None = None,
    use_max_id: bool = False,
) -> dict[str, int]:
    """解析 CLI/API 基线。

    * ``use_max_id=True``：取当前各表 max(id)；
    * ``before_id``：作为三表共同上限，显式单表参数可覆盖它；
    * 无共同值时，必须给齐三个单表值。
    """
    if use_max_id:
        if any(
            value is not None
            for value in (
                before_id,
                subscription_before_id,
                share_event_before_id,
                trade_before_id,
            )
        ):
            raise BaselineError("--max-id 不能与其他 before-id 参数混用")
        return current_max_baseline(db)

    overrides = {
        "subscription": subscription_before_id,
        "share_change_event": share_event_before_id,
        "trade": trade_before_id,
    }
    if before_id is None and any(value is None for value in overrides.values()):
        raise BaselineError(
            "必须提供 --before-id，或同时提供 --subscription-before-id、"
            "--share-event-before-id、--trade-before-id"
        )
    values = {
        name: overrides[name] if overrides[name] is not None else before_id
        for name in TABLE_NAMES
    }
    return normalize_baseline(values)


def _empty_table_report(before_id: int) -> dict[str, Any]:
    return {
        "before_id": before_id,
        "baseline_rows": 0,
        "scanned": 0,
        "scanned_rows": 0,
        "scanned_groups": 0,
        "writable": 0,
        "would_write": 0,
        "planned_writes": 0,
        "written": 0,
        "updated": 0,
        "unprocessed_writes": 0,
        "write_aborted": False,
        "duplicate_groups": 0,
        "duplicate_rows": 0,
        "duplicates": [],
        "cancelled": 0,
        "cancelled_rows": 0,
        "child_rows": 0,
        "ignored_rows": 0,
        "ignored_groups": 0,
        "out_of_baseline": 0,
        "structural_anomalies": 0,
        "anomalies": 0,
        "anomaly_details": [],
        "invalid_rows": 0,
        "existing_keys": 0,
        "existing_key_conflicts": 0,
        "conflicts": [],
        "errors": 0,
        "error_details": [],
        "batches": 0,
        "committed_batches": 0,
        "flush_batches": 0,
        "planned_batches": 0,
    }


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _json_key(natural_key: Sequence[Any]) -> list[Any]:
    return [_json_value(value) for value in natural_key]


def _record(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": entry["id"],
        "status": entry.get("status"),
        "transfer_group": entry.get("transfer_group"),
        "dedupe_key": entry.get("existing_key"),
    }


def _add_error(report: dict[str, Any], *, reason: str, entry=None, **extra) -> None:
    report["errors"] += 1
    detail = {"reason": reason, **extra}
    if entry is not None:
        detail.update(
            {
                "id": entry.get("id"),
                "transfer_group": entry.get("transfer_group"),
            }
        )
    report["error_details"].append(detail)


def _add_anomaly(report: dict[str, Any], *, reason: str, **detail) -> None:
    report["structural_anomalies"] += 1
    report["anomalies"] = report["structural_anomalies"]
    report["anomaly_details"].append({"reason": reason, **detail})


def _add_conflict(report: dict[str, Any], entry: Mapping[str, Any], reason: str, **extra) -> None:
    report["existing_key_conflicts"] += 1
    report["conflicts"].append(
        {
            "id": entry["id"],
            "ids": [entry["id"]],
            "hash": entry["hash"],
            "natural_key": _json_key(entry["natural_key"]),
            "transfer_group": entry.get("transfer_group"),
            "reason": reason,
            **extra,
        }
    )


# ---------------------------------------------------------------------------
# 三类记录扫描与自然键分组
# ---------------------------------------------------------------------------


def _subscription_entries(db: Session, before_id: int, report: dict) -> list[dict]:
    rows = db.execute(
        select(
            Subscription.id,
            Subscription.portfolio_code,
            Subscription.investor_code,
            Subscription.platform_code,
            Subscription.sub_type,
            Subscription.apply_date,
            Subscription.amount,
            Subscription.shares,
            Subscription.status,
            Subscription.dedupe_key,
        )
        .where(Subscription.id <= before_id)
        .order_by(Subscription.id.asc())
    ).all()
    report["baseline_rows"] = len(rows)
    report["scanned"] = len(rows)
    report["scanned_rows"] = len(rows)

    entries: list[dict] = []
    for row in rows:
        if row.status == "cancelled":
            report["cancelled"] += 1
            report["cancelled_rows"] += 1
            continue
        if row.status not in ACTIVE_STATUSES:
            report["invalid_rows"] += 1
            _add_error(report, reason="unsupported_status", id=row.id, status=row.status)
            continue
        if not row.portfolio_code or not row.investor_code or not row.platform_code:
            report["invalid_rows"] += 1
            _add_error(report, reason="missing_required_natural_key_field", id=row.id)
            continue
        try:
            natural_key = compute_subscription_dedupe_key(
                portfolio_code=row.portfolio_code,
                investor_code=row.investor_code,
                platform_code=row.platform_code,
                sub_type=row.sub_type,
                apply_date=row.apply_date,
                amount=row.amount,
                shares=row.shares,
            )
            key = hash_dedupe_key("sub", natural_key)
        except (TypeError, ValueError, ArithmeticError) as exc:
            report["invalid_rows"] += 1
            _add_error(
                report,
                reason="normalize_failed",
                id=row.id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            continue
        entries.append(
            {
                "id": row.id,
                "status": row.status,
                "existing_key": row.dedupe_key,
                "natural_key": natural_key,
                "hash": key,
                "transfer_group": None,
                "source_values": {
                    "portfolio_code": row.portfolio_code,
                    "investor_code": row.investor_code,
                    "platform_code": row.platform_code,
                    "sub_type": row.sub_type,
                    "apply_date": row.apply_date,
                    "amount": row.amount,
                    "shares": row.shares,
                },
            }
        )
    return entries


def _share_event_entries(db: Session, before_id: int, report: dict) -> list[dict]:
    rows = db.execute(
        select(
            ShareChangeEvent.id,
            ShareChangeEvent.portfolio_code,
            ShareChangeEvent.product_code,
            ShareChangeEvent.market,
            ShareChangeEvent.event_type,
            ShareChangeEvent.ex_date,
            ShareChangeEvent.platform_code,
            ShareChangeEvent.shares_change,
            ShareChangeEvent.cash_change,
            ShareChangeEvent.parent_event_id,
            ShareChangeEvent.status,
            ShareChangeEvent.dedupe_key,
        )
        .where(ShareChangeEvent.id <= before_id)
        .order_by(ShareChangeEvent.id.asc())
    ).all()
    report["baseline_rows"] = len(rows)
    report["scanned"] = len(rows)
    report["scanned_rows"] = len(rows)

    entries: list[dict] = []
    for row in rows:
        # 子记录无论状态如何都不参与；先于 cancelled 分类，保证两个口径互斥。
        if row.parent_event_id is not None:
            report["child_rows"] += 1
            continue
        if row.status == "cancelled":
            report["cancelled"] += 1
            report["cancelled_rows"] += 1
            continue
        if row.status not in ACTIVE_SHARE_EVENT_STATUSES:
            report["invalid_rows"] += 1
            _add_error(report, reason="unsupported_status", id=row.id, status=row.status)
            continue
        if not row.portfolio_code or not row.product_code or not row.market:
            report["invalid_rows"] += 1
            _add_error(report, reason="missing_required_natural_key_field", id=row.id)
            continue
        try:
            natural_key = compute_share_event_dedupe_key(
                portfolio_code=row.portfolio_code,
                product_code=row.product_code,
                market=row.market,
                event_type=row.event_type,
                ex_date=row.ex_date,
                platform_code=row.platform_code,
                shares_change=row.shares_change,
                cash_change=row.cash_change,
            )
            key = hash_dedupe_key("sce", natural_key)
        except (TypeError, ValueError, ArithmeticError) as exc:
            report["invalid_rows"] += 1
            _add_error(
                report,
                reason="normalize_failed",
                id=row.id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            continue
        entries.append(
            {
                "id": row.id,
                "status": row.status,
                "existing_key": row.dedupe_key,
                "natural_key": natural_key,
                "hash": key,
                "transfer_group": None,
                "parent_event_id": row.parent_event_id,
                "source_values": {
                    "portfolio_code": row.portfolio_code,
                    "product_code": row.product_code,
                    "market": row.market,
                    "event_type": row.event_type,
                    "ex_date": row.ex_date,
                    "platform_code": row.platform_code,
                    "shares_change": row.shares_change,
                    "cash_change": row.cash_change,
                    "parent_event_id": row.parent_event_id,
                },
            }
        )
    return entries


def _trade_rows_for_groups(db: Session, group_ids: Sequence[str]) -> list[Any]:
    rows: list[Any] = []
    # IN 参数分批，避免异常大组列表超过 MySQL/ SQLite 的参数上限。
    for start in range(0, len(group_ids), DEFAULT_BATCH_SIZE):
        chunk = group_ids[start : start + DEFAULT_BATCH_SIZE]
        rows.extend(
            db.execute(
                select(
                    Trade.id,
                    Trade.portfolio_code,
                    Trade.platform_code,
                    Trade.product_code,
                    Trade.market,
                    Trade.trade_type,
                    Trade.transfer_group,
                    Trade.amount,
                    Trade.trade_date,
                    Trade.status,
                    Trade.dedupe_key,
                )
                .where(Trade.transfer_group.in_(chunk))
                .order_by(Trade.id.asc())
            ).all()
        )
    return rows


def _cash_transfer_entries(db: Session, before_id: int, report: dict) -> list[dict]:
    """按 transfer_group 找齐完整现金组；返回每组 sell 腿对应的候选。"""
    baseline_rows = db.execute(
        select(
            Trade.id,
            Trade.portfolio_code,
            Trade.transfer_group,
            Trade.product_code,
        )
        .where(
            Trade.id <= before_id,
            Trade.product_code == "CASH",
            Trade.transfer_group.isnot(None),
        )
        .order_by(Trade.id.asc())
    ).all()

    report["baseline_rows"] = len(baseline_rows)
    by_group: dict[str, list[Any]] = defaultdict(list)
    ignored_groups: set[str] = set()
    for row in baseline_rows:
        group = row.transfer_group
        if group.startswith(("rebal_", "sub_")):
            report["ignored_rows"] += 1
            ignored_groups.add(group)
            continue
        by_group[group].append(row)

    report["ignored_groups"] = len(ignored_groups)
    report["scanned_groups"] = len(by_group)
    report["scanned"] = len(baseline_rows)
    report["scanned_rows"] = len(baseline_rows)
    if not by_group:
        return []

    group_ids = sorted(by_group)
    all_rows = _trade_rows_for_groups(db, group_ids)
    legs_by_group: dict[str, list[Any]] = defaultdict(list)
    for row in all_rows:
        legs_by_group[row.transfer_group].append(row)

    # 组腿只按 transfer_group 汇总；跨 portfolio_code 的两腿也进入同一组，
    # 由下面的 portfolio_mismatch 报告全部关联 ID。
    entries: list[dict] = []
    for group in sorted(by_group):
        legs = sorted(legs_by_group.get(group, []), key=lambda row: row.id)
        ids = [row.id for row in legs]
        baseline_ids = [row.id for row in by_group[group]]

        if len(legs) != 2:
            _add_anomaly(
                report,
                reason="incomplete_or_extra_legs",
                transfer_group=group,
                ids=ids,
                baseline_ids=baseline_ids,
                leg_count=len(legs),
            )
            continue
        sells = [row for row in legs if row.trade_type == "sell"]
        buys = [row for row in legs if row.trade_type == "buy"]
        if (
            len(sells) != 1
            or len(buys) != 1
            or any(row.product_code != "CASH" or row.market != "" for row in legs)
        ):
            _add_anomaly(
                report,
                reason="invalid_leg_structure",
                transfer_group=group,
                ids=ids,
                sell_ids=[row.id for row in sells],
                buy_ids=[row.id for row in buys],
                products=[row.product_code for row in legs],
                markets=[row.market for row in legs],
            )
            continue
        sell, buy = sells[0], buys[0]

        # 基线只圈定目标 sell；若 buy 在基线之后才出现，仍按完整组验证，
        # 但不因为 buy 超出基线而误判缺腿。
        if sell.id > before_id:
            report["out_of_baseline"] += 1
            continue

        # 状态优先于其他字段检查：双腿 cancelled 永远只是取消跳过；
        # 半取消必须单独报告，不能被金额/日期异常掩盖。
        if sell.status == "cancelled" and buy.status == "cancelled":
            report["cancelled"] += 1
            report["cancelled_rows"] += 2
            continue
        half_cancelled = sell.status == "cancelled" or buy.status == "cancelled"
        if half_cancelled:
            _add_anomaly(
                report,
                reason="half_cancelled",
                transfer_group=group,
                ids=ids,
                sell_id=sell.id,
                buy_id=buy.id,
                sell_status=sell.status,
                buy_status=buy.status,
            )
        if not half_cancelled and (
            sell.status not in ACTIVE_STATUSES or buy.status not in ACTIVE_STATUSES
        ):
            report["invalid_rows"] += 1
            _add_error(
                report,
                reason="unsupported_status",
                transfer_group=group,
                ids=ids,
                sell_status=sell.status,
                buy_status=buy.status,
            )
            continue

        if not sell.platform_code or not buy.platform_code:
            _add_anomaly(
                report,
                reason="missing_platform",
                transfer_group=group,
                ids=ids,
                sell_id=sell.id,
                buy_id=buy.id,
                from_platform=sell.platform_code,
                to_platform=buy.platform_code,
            )
            continue
        if sell.portfolio_code != buy.portfolio_code:
            _add_anomaly(
                report,
                reason="portfolio_mismatch",
                transfer_group=group,
                ids=ids,
                sell_portfolio=sell.portfolio_code,
                buy_portfolio=buy.portfolio_code,
            )
            continue
        if sell.trade_date != buy.trade_date:
            _add_anomaly(
                report,
                reason="trade_date_mismatch",
                transfer_group=group,
                ids=ids,
                sell_trade_date=sell.trade_date.isoformat() if sell.trade_date else None,
                buy_trade_date=buy.trade_date.isoformat() if buy.trade_date else None,
            )
            continue
        try:
            if sell.trade_date is None:
                raise ValueError("sell.trade_date is NULL")
            sell_amount = sell.amount if sell.amount is not None else Decimal("0")
            buy_amount = buy.amount if buy.amount is not None else Decimal("0")
            if quantize_amount(buy_amount) != quantize_amount(sell_amount):
                _add_anomaly(
                    report,
                    reason="amount_mismatch",
                    transfer_group=group,
                    ids=ids,
                    sell_amount=_json_value(sell_amount),
                    buy_amount=_json_value(buy_amount),
                )
                continue
            natural_key = compute_cash_transfer_dedupe_key(
                portfolio_code=sell.portfolio_code,
                from_platform=sell.platform_code or "",
                to_platform=buy.platform_code or "",
                transfer_date=sell.trade_date,
                amount=sell_amount,
            )
            key = hash_dedupe_key("ct", natural_key)
        except (TypeError, ValueError, ArithmeticError) as exc:
            report["invalid_rows"] += 1
            _add_error(
                report,
                reason="normalize_failed",
                transfer_group=group,
                ids=ids,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            continue

        buy_key_blocked = buy.dedupe_key is not None
        if buy_key_blocked:
            # 正常模型只有 sell 写 key。异常 buy key 不覆盖，但该组仍须作为
            # 同自然键候选参与 D1-A 重复分组；只禁止本组 sell 被回填。
            _add_conflict(
                report,
                {
                    "id": sell.id,
                    "hash": key,
                    "natural_key": natural_key,
                    "transfer_group": group,
                },
                "unexpected_existing_key_on_buy",
                buy_id=buy.id,
                buy_existing_key=buy.dedupe_key,
                ids=[sell.id, buy.id],
            )

        entries.append(
            {
                "id": sell.id,
                "status": sell.status,
                "existing_key": sell.dedupe_key,
                "natural_key": natural_key,
                "hash": key,
                "transfer_group": group,
                "buy_id": buy.id,
                "leg_ids": ids,
                "sell_status": sell.status,
                "buy_status": buy.status,
                "writable": not half_cancelled and not buy_key_blocked,
                "blocker_reported": buy_key_blocked,
                "source_values": {
                    "sell": {
                        "portfolio_code": sell.portfolio_code,
                        "platform_code": sell.platform_code,
                        "product_code": sell.product_code,
                        "market": sell.market,
                        "trade_type": sell.trade_type,
                        "transfer_group": sell.transfer_group,
                        "amount": sell.amount,
                        "trade_date": sell.trade_date,
                        "status": sell.status,
                    },
                    "buy": {
                        "id": buy.id,
                        "portfolio_code": buy.portfolio_code,
                        "platform_code": buy.platform_code,
                        "product_code": buy.product_code,
                        "market": buy.market,
                        "trade_type": buy.trade_type,
                        "transfer_group": buy.transfer_group,
                        "amount": buy.amount,
                        "trade_date": buy.trade_date,
                        "status": buy.status,
                    },
                },
            }
        )
    return entries


# ---------------------------------------------------------------------------
# 重复分组、全局 key 冲突与条件写入
# ---------------------------------------------------------------------------


def _group_duplicates(
    entries: Sequence[dict], report: dict
) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for entry in entries:
        grouped[entry["hash"]].append(entry)

    singletons: dict[str, list[dict]] = {}
    duplicates: dict[str, list[dict]] = {}
    for key, rows in grouped.items():
        if len(rows) == 1:
            singletons[key] = rows
            continue
        duplicates[key] = rows
        # 现金按“转移组”算活跃候选：同组只有一个 sell，因此 rows 长度即组数。
        report["duplicate_groups"] += 1
        report["duplicate_rows"] += len(rows)
        detail = {
            "hash": key,
            "natural_key": _json_key(rows[0]["natural_key"]),
            "ids": [row["id"] for row in rows],
            "sell_ids": [row["id"] for row in rows],
            "records": [_record(row) for row in rows],
        }
        groups = sorted(
            {row["transfer_group"] for row in rows if row.get("transfer_group")}
        )
        if groups:
            detail["transfer_groups"] = groups
            detail["groups"] = groups
            detail["buy_ids"] = [row["buy_id"] for row in rows if row.get("buy_id")]
            detail["leg_ids"] = [
                row_id for row in rows for row_id in row.get("leg_ids", [])
            ]
            detail["all_ids"] = detail["leg_ids"]
        else:
            detail["all_ids"] = detail["ids"]
        report["duplicates"].append(detail)

        # 唯一索引允许“一条已有非空 key + 多条 NULL”并存。D1-A 不会清除
        # 已有 key（脚本只更新 NULL 行），但必须把这种组内保留状态报出来。
        for row in rows:
            if row["existing_key"] is not None:
                _add_conflict(
                    report,
                    row,
                    "duplicate_group_existing_key_not_overwritten",
                    duplicate_ids=[candidate["id"] for candidate in rows],
                    transfer_groups=sorted(groups) if groups else [],
                )
    return singletons, duplicates


def _existing_key_owners(
    db: Session, model, hashes: Sequence[str]
) -> dict[str, list[int]]:
    owners: dict[str, list[int]] = defaultdict(list)
    unique_hashes = sorted(set(hashes))
    for start in range(0, len(unique_hashes), DEFAULT_BATCH_SIZE):
        chunk = unique_hashes[start : start + DEFAULT_BATCH_SIZE]
        rows = db.execute(
            select(model.id, model.dedupe_key).where(model.dedupe_key.in_(chunk))
        ).all()
        for row in rows:
            owners[row.dedupe_key].append(row.id)
    return owners


def _plan_table(
    db: Session,
    table: str,
    entries: Sequence[dict],
    report: dict,
    *,
    batch_size: int,
) -> list[dict]:
    singletons, duplicates = _group_duplicates(entries, report)
    model = TABLE_MODELS[table]
    writes: list[dict] = []

    # 先处理行上已有 key 的情况，再对 NULL 候选查全表 key 占用（含基线外）。
    null_singletons: list[dict] = []
    for rows in singletons.values():
        entry = rows[0]
        if entry["existing_key"] is not None:
            if entry["existing_key"] == entry["hash"]:
                report["existing_keys"] += 1
            else:
                _add_conflict(report, entry, "row_has_different_existing_key")
            continue
        null_singletons.append(entry)

    hashes_to_check = [entry["hash"] for entry in null_singletons]
    hashes_to_check.extend(
        key for key, rows in duplicates.items()
        if any(row["existing_key"] is None for row in rows)
    )
    owners = _existing_key_owners(db, model, hashes_to_check)
    for entry in null_singletons:
        owner_ids = sorted(owners.get(entry["hash"], []))
        if owner_ids:
            _add_conflict(
                report,
                entry,
                "hash_already_owned",
                existing_key_owner_ids=owner_ids,
            )
            continue
        if entry.get("writable", True):
            writes.append(entry)
        elif not entry.get("blocker_reported", False):
            _add_conflict(report, entry, "half_cancelled_group_not_writable")

    for key, rows in duplicates.items():
        owner_ids = sorted(owners.get(key, []))
        if not owner_ids:
            continue
        null_ids = [row["id"] for row in rows if row["existing_key"] is None]
        candidate_ids = {row["id"] for row in rows}
        outside_owner_ids = [oid for oid in owner_ids if oid not in candidate_ids]
        if not null_ids or not outside_owner_ids:
            continue
        _add_conflict(
            report,
            rows[0],
            "duplicate_hash_already_owned_outside_group",
            duplicate_ids=[row["id"] for row in rows],
            null_candidate_ids=null_ids,
            existing_key_owner_ids=outside_owner_ids,
        )

    report["writable"] = len(writes)
    report["would_write"] = len(writes)
    report["planned_writes"] = len(writes)
    report["planned_batches"] = math.ceil(len(writes) / batch_size)
    return writes


def _commit_or_checkpoint_batch(db: Session, report: dict) -> None:
    """独立脚本按批 commit；外部 Connection 事务只做批次检查点。

    调用方传入已有 ``Connection``（常见于集成测试或嵌入式运维事务）时，
    事务所有权属于调用方。此时 ``Session.commit()`` 可能释放外层 SAVEPOINT，
    破坏测试隔离或调用方的整体回滚边界，因此绝不能替调用方提交。
    """
    report["batches"] += 1
    if isinstance(db.get_bind(), Connection):
        report["flush_batches"] += 1
        return
    db.commit()
    report["committed_batches"] += 1


def _value_unchanged(column, expected: Any):
    """生成 NULL 安全的源字段原值条件，防止规划后的并发修改写入旧哈希。"""
    return column.is_(None) if expected is None else column == expected


def _source_conditions(model, values: Mapping[str, Any]):
    return [
        _value_unchanged(getattr(model, field), expected)
        for field, expected in values.items()
        if hasattr(model, field)
    ]


def _execute_writes(
    db: Session,
    table: str,
    before_id: int,
    writes: Sequence[dict],
    report: dict,
    *,
    dry_run: bool,
    batch_size: int,
) -> None:
    if dry_run or not writes:
        return

    model = TABLE_MODELS[table]
    pending = 0
    for position, entry in enumerate(writes):
        conditions = [
            model.id == entry["id"],
            model.id <= before_id,
            model.dedupe_key.is_(None),
            model.status.in_(ACTIVE_STATUSES),
        ]
        if table == "share_change_event":
            conditions.extend(_source_conditions(model, entry["source_values"]))
        elif table == "trade":
            conditions.extend(_source_conditions(model, entry["source_values"]["sell"]))
            buy_values = entry["source_values"]["buy"]
            # 同组 buy 的平台、金额、日期或状态若已变化，本次旧 sell 哈希失效。
            # 不直接在 UPDATE 的 EXISTS 子查询中读目标表：MySQL 会抛 1093。
            # 两层派生表让 MySQL 将其作为临时结果物化；SQLite 语义不变。
            from app.models.trade import Trade as BuyTrade

            buy_conditions = [BuyTrade.id == buy_values["id"]]
            buy_conditions.extend(_source_conditions(BuyTrade, buy_values))
            buy_inner = select(BuyTrade.id).where(*buy_conditions).subquery()
            buy_derived = select(buy_inner.c.id).subquery()
            conditions.append(select(buy_derived.c.id).exists())
        else:
            conditions.extend(_source_conditions(model, entry["source_values"]))
        statement = (
            update(model)
            .where(*conditions)
            .values(dedupe_key=entry["hash"])
            .execution_options(synchronize_session=False)
        )
        # 每行 savepoint：意外唯一冲突只回滚该行，不污染整批/整表事务。
        # 显式提交而不用 ``with db.begin_nested()``：部分调用方（含 pytest
        # 事务夹具）会在 after_transaction_end 中立即开启新 savepoint，
        # 上下文管理器退出时会把这个新事务误判为“已关闭的旧事务”。
        # begin_nested() 会先 autoflush 调用方既有脏对象；本脚本只执行
        # Core 条件 UPDATE，不能让无关待写行在这里 flush 并把 Session
        # 拖入 IntegrityError/PendingRollback。
        with db.no_autoflush:
            savepoint = db.begin_nested()
        try:
            result = db.execute(statement, execution_options={"autoflush": False})
            savepoint.commit()
        except IntegrityError as exc:
            if db.get_nested_transaction() is savepoint:
                savepoint.rollback()
            if is_dedupe_unique_violation(exc, DEDUPE_INDEXES[table]):
                _add_conflict(
                    report,
                    entry,
                    "concurrent_unique_violation",
                    error_type=type(exc).__name__,
                )
            else:
                _add_error(
                    report,
                    reason="update_integrity_error",
                    entry=entry,
                    error_type=type(exc).__name__,
                    error=str(exc.orig if exc.orig is not None else exc),
                )
                report["write_aborted"] = True
                report["unprocessed_writes"] = len(writes) - position - 1
                break
            continue
        except Exception as exc:
            if db.get_nested_transaction() is savepoint:
                savepoint.rollback()
            _add_error(
                report,
                reason="update_failed",
                entry=entry,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            # 连接/事务状态可能已不可靠：停止该表后续写入，其他表仍可独立盘点。
            report["write_aborted"] = True
            report["unprocessed_writes"] = len(writes) - position - 1
            break

        if result.rowcount != 1:
            _add_conflict(
                report,
                entry,
                "conditional_update_missed",
                expected_rowcount=1,
                actual_rowcount=result.rowcount,
            )
            continue

        report["written"] += result.rowcount
        report["updated"] = report["written"]
        pending += 1
        if pending >= batch_size:
            _commit_or_checkpoint_batch(db, report)
            pending = 0

    if pending:
        _commit_or_checkpoint_batch(db, report)
    # 调用方若持有 ORM 对象，避免 identity map 继续暴露旧的 NULL。
    db.expire_all()


def _duplicate_non_null_key_check(db: Session) -> dict[str, Any]:
    """回填后检查全表非空 key 重复；唯一索引存在时通常恒为 0。"""
    result: dict[str, Any] = {}
    total_groups = 0
    for table, model in TABLE_MODELS.items():
        rows = db.execute(
            select(model.dedupe_key, func.count(model.id))
            .where(model.dedupe_key.isnot(None))
            .group_by(model.dedupe_key)
            .having(func.count(model.id) > 1)
            .order_by(model.dedupe_key.asc())
        ).all()
        groups = [{"hash": row[0], "count": int(row[1])} for row in rows]
        result[table] = {
            "duplicate_groups": len(groups),
            "duplicate_rows": sum(item["count"] for item in groups),
            "groups": groups,
        }
        total_groups += len(groups)
    return {
        "duplicate_non_null_key_groups": total_groups,
        "tables": result,
        "ok": total_groups == 0,
    }


# ---------------------------------------------------------------------------
# 主入口与 CLI
# ---------------------------------------------------------------------------


def run_backfill(
    db: Session,
    before_ids: Mapping[str, Any] | None = None,
    *,
    before_id: int | None = None,
    subscription_before_id: int | None = None,
    share_event_before_id: int | None = None,
    trade_before_id: int | None = None,
    dry_run: bool = True,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """执行一次回填并返回可 JSON 序列化的报告。

    可传 ``before_ids``（三表映射），也可用 ``before_id`` / 三个单表参数；
    两者不能混用。截止 ID **包含**在基线内，缺失时拒绝执行。
    调用方持有 session 生命周期；apply 的批次 commit 与既有脚本边界一致。
    """
    explicit = (
        before_id,
        subscription_before_id,
        share_event_before_id,
        trade_before_id,
    )
    if before_ids is not None:
        if any(value is not None for value in explicit):
            raise BaselineError("before_ids 不能与单个 before-id 参数混用")
        baseline = normalize_baseline(before_ids)
    else:
        baseline = resolve_baseline(
            db,
            before_id=before_id,
            subscription_before_id=subscription_before_id,
            share_event_before_id=share_event_before_id,
            trade_before_id=trade_before_id,
        )
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ValueError("batch_size 必须是正整数")

    report: dict[str, Any] = {
        "status": "completed",
        "dry_run": bool(dry_run),
        "mode": "dry-run" if dry_run else "apply",
        "batch_size": batch_size,
        "baseline": baseline,
        # 同值别名，方便只认 before_ids 的盘点工具消费。
        "before_ids": dict(baseline),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_sha": _code_sha(),
        "count_unit": {
            "subscription": "scanned/cancelled/duplicate_rows/written = rows",
            "share_change_event": (
                "scanned/baseline_rows = all baseline rows incl. children; "
                "duplicate_rows/written = top-level rows; child_rows excluded separately"
            ),
            "trade": (
                "scanned/baseline_rows/cancelled_rows = CASH leg rows; "
                "scanned_groups/duplicate_groups = transfer groups; "
                "duplicate_rows/writable/written = candidate sell rows/groups"
            ),
        },
        "tables": {},
    }

    scanners = {
        "subscription": _subscription_entries,
        "share_change_event": _share_event_entries,
        "trade": _cash_transfer_entries,
    }
    for table in TABLE_NAMES:
        table_report = _empty_table_report(baseline[table])
        # 盘点是只读操作：不得因为调用方 Session 里有未 flush 的 ORM 脏对象
        # 而执行额外 INSERT/UPDATE（dry-run 也必须遵守这一边界）。
        with db.no_autoflush:
            entries = scanners[table](db, baseline[table], table_report)
            writes = _plan_table(
                db, table, entries, table_report, batch_size=batch_size
            )
        _execute_writes(
            db,
            table,
            baseline[table],
            writes,
            table_report,
            dry_run=dry_run,
            batch_size=batch_size,
        )
        # 计划数与实际写入分开：dry-run 时 written=0；apply 成功后两者相等，
        # 发生条件更新丢失/唯一冲突时 written 小于 writable。
        table_report["would_write"] = table_report["writable"]
        table_report["planned_writes"] = table_report["writable"]
        report["tables"][table] = table_report

    totals: dict[str, int] = {}
    total_fields = (
        "baseline_rows",
        "scanned",
        "scanned_rows",
        "scanned_groups",
        "writable",
        "would_write",
        "planned_writes",
        "written",
        "updated",
        "unprocessed_writes",
        "duplicate_groups",
        "duplicate_rows",
        "cancelled",
        "cancelled_rows",
        "child_rows",
        "ignored_rows",
        "ignored_groups",
        "out_of_baseline",
        "structural_anomalies",
        "anomalies",
        "invalid_rows",
        "existing_keys",
        "existing_key_conflicts",
        "errors",
        "batches",
        "committed_batches",
        "flush_batches",
        "planned_batches",
    )
    for field in total_fields:
        totals[field] = sum(report["tables"][table][field] for table in TABLE_NAMES)
    report["totals"] = totals
    report["summary"] = {
        "baseline": dict(baseline),
        "dry_run": report["dry_run"],
        "batch_size": batch_size,
        **totals,
        "scanned": totals["scanned_rows"],
        "child_records": totals["child_rows"],
        "anomaly_count": totals["structural_anomalies"],
        "conflict_count": totals["existing_key_conflicts"],
    }
    # 顶层同名计数供只读盘点脚本直接读取；tables.<name> 保留分明细。
    for field, value in totals.items():
        report.setdefault(field, value)
    report["child_records"] = totals["child_rows"]
    report["child_skipped"] = totals["child_rows"]
    report["cancelled_skipped"] = totals["cancelled"]
    report["duplicate_skipped"] = totals["duplicate_rows"]
    report["anomalies"] = totals["structural_anomalies"]
    report["anomaly_count"] = totals["structural_anomalies"]
    report["structural_anomaly_count"] = totals["structural_anomalies"]
    report["conflict_count"] = totals["existing_key_conflicts"]
    report["error_count"] = totals["errors"]
    report["committed_batches"] = totals["committed_batches"]
    aborted_tables = [
        table for table in TABLE_NAMES if report["tables"][table]["write_aborted"]
    ]
    report["write_aborted_tables"] = aborted_tables
    report["summary"]["write_aborted_tables"] = aborted_tables

    report["duplicates"] = [
        {"table": table, **detail}
        for table in TABLE_NAMES
        for detail in report["tables"][table]["duplicates"]
    ]
    report["conflicts"] = [
        {"table": table, **detail}
        for table in TABLE_NAMES
        for detail in report["tables"][table]["conflicts"]
    ]
    report["anomaly_details"] = [
        {"table": table, **detail}
        for table in TABLE_NAMES
        for detail in report["tables"][table]["anomaly_details"]
    ]
    report["error_details"] = [
        {"table": table, **detail}
        for table in TABLE_NAMES
        for detail in report["tables"][table]["error_details"]
    ]
    with db.no_autoflush:
        report["post_check"] = _duplicate_non_null_key_check(db)
    if totals["errors"]:
        report["status"] = "completed_with_errors"
    elif (
        totals["structural_anomalies"]
        or totals["existing_key_conflicts"]
        or report["post_check"]["duplicate_non_null_key_groups"]
    ):
        report["status"] = "completed_with_warnings"
    return report


# 明确的 API 别名。
backfill = run_backfill
backfill_dedupe_keys = run_backfill


def _code_sha() -> str | None:
    env_sha = os.environ.get("GITHUB_SHA")
    if env_sha:
        return env_sha
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=BACKEND_DIR.parent,
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _load_baseline_file(path: str) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError(f"无法读取基线报告 {path}: {exc}") from exc
    if isinstance(payload, Mapping) and isinstance(payload.get("baseline"), Mapping):
        return dict(payload["baseline"])
    if isinstance(payload, Mapping) and isinstance(payload.get("before_ids"), Mapping):
        return dict(payload["before_ids"])
    if isinstance(payload, Mapping) and isinstance(payload.get("max_ids"), Mapping):
        return dict(payload["max_ids"])
    if isinstance(payload, Mapping) and isinstance(payload.get("tables"), Mapping):
        tables = payload["tables"]
        # 完整运行报告的 tables.<name>.before_id/max_id 也可直接作为基线。
        if all(name in tables for name in TABLE_NAMES):
            return dict(tables)
    if isinstance(payload, Mapping):
        return dict(payload)
    raise BaselineError("基线报告必须是 JSON 对象")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="#997 D1-A 历史 dedupe_key 回填（默认 dry-run，不覆盖已有 key）"
    )
    parser.add_argument(
        "--before-id",
        nargs="+",
        metavar="ID",
        help=(
            "固定包含式基线：1 个值作为三表共同上限；或按 "
            "subscription/share_change_event/trade 顺序给 3 个值；"
            "也接受逗号分隔的 3 个值"
        ),
    )
    parser.add_argument(
        "--subscription-before-id",
        "--subscription-max-id",
        "--sub-before-id",
        "--before-id-subscription",
        dest="subscription_before_id",
        type=int,
        help="subscription 表包含式 ID 上限",
    )
    parser.add_argument(
        "--share-event-before-id",
        "--share-event-max-id",
        "--event-before-id",
        "--before-id-share-event",
        "--before-id-share-change-event",
        "--before-id-event",
        dest="share_event_before_id",
        type=int,
        help="share_change_event 表包含式 ID 上限",
    )
    parser.add_argument(
        "--trade-before-id",
        "--trade-max-id",
        "--cash-before-id",
        "--before-id-trade",
        dest="trade_before_id",
        type=int,
        help="trade 表包含式 ID 上限（现金转移 sell 腿）",
    )
    parser.add_argument(
        "--max-id",
        action="store_true",
        help="显式快照当前三表 max(id)；仅建议首次盘点使用，之后复用报告基线",
    )
    parser.add_argument(
        "--baseline",
        "--baseline-report",
        dest="baseline_path",
        help="复用此前 JSON 报告中的 baseline/before_ids（推荐 dry-run 与 apply 固定同一基线）",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只扫描和报告（默认）")
    mode.add_argument("--apply", action="store_true", help="执行条件 UPDATE 并按批 commit")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"每批成功写入数上限，默认 {DEFAULT_BATCH_SIZE}",
    )
    parser.add_argument(
        "--report",
        "--output",
        dest="report_path",
        help="可选：同时把完整 JSON 报告写入该路径",
    )
    return parser


def _parse_before_id_values(values: Sequence[str] | None) -> list[int] | None:
    if values is None:
        return None
    if len(values) == 1 and "," in values[0]:
        values = [part.strip() for part in values[0].split(",") if part.strip()]
    if len(values) not in (1, 3):
        raise BaselineError("--before-id 需要 1 个共同值或按三表顺序给 3 个值")
    return [_non_negative_int(value, "--before-id") for value in values]


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.batch_size <= 0:
        parser.error("--batch-size 必须是正整数")

    before_values: list[int] | None = None
    try:
        before_values = _parse_before_id_values(args.before_id)
        if args.baseline_path:
            if (
                before_values is not None
                or any(
                    value is not None
                    for value in (
                        args.subscription_before_id,
                        args.share_event_before_id,
                        args.trade_before_id,
                    )
                )
                or args.max_id
            ):
                parser.error("--baseline 不能与其他基线参数混用")
            baseline = normalize_baseline(_load_baseline_file(args.baseline_path))
        elif not args.max_id and before_values is None and not all(
            value is not None
            for value in (
                args.subscription_before_id,
                args.share_event_before_id,
                args.trade_before_id,
            )
        ):
            parser.error(
                "必须提供固定基线：--before-id ID|SUB EVENT TRADE、"
                "三个单表参数、--max-id 或 --baseline report.json"
            )
    except BaselineError as exc:
        parser.error(str(exc))

    # 延迟导入，确保测试/调用方可先设置 TEST_DB_URL 再导入本模块。
    import logging

    from app.database import SessionLocal, engine

    # DEBUG 配置下 engine.echo=True 会在创建 engine 时重新打开 SQL INFO；
    # 必须在导入后同时关闭实例 echo，保证 CLI stdout 只有最后一个 JSON 报告。
    engine.echo = False
    engine.logger.echo = False
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

    db = SessionLocal()
    try:
        if not args.baseline_path:
            if before_values is not None and len(before_values) == 3 and any(
                value is not None
                for value in (
                    args.subscription_before_id,
                    args.share_event_before_id,
                    args.trade_before_id,
                )
            ):
                parser.error("三值 --before-id 不能再与单表 before-id 参数混用")
            if before_values is not None and len(before_values) == 3:
                baseline = dict(zip(TABLE_NAMES, before_values, strict=True))
            else:
                baseline = resolve_baseline(
                    db,
                    before_id=before_values[0] if before_values else None,
                    subscription_before_id=args.subscription_before_id,
                    share_event_before_id=args.share_event_before_id,
                    trade_before_id=args.trade_before_id,
                    use_max_id=args.max_id,
                )
        report = run_backfill(
            db,
            baseline,
            dry_run=not args.apply,
            batch_size=args.batch_size,
        )
    except BaselineError as exc:
        parser.error(str(exc))
    except Exception as exc:  # 致命错误也输出 JSON，且不打印连接串。
        db.rollback()
        report = {
            "status": "failed",
            "error": {
                "type": type(exc).__name__,
                "message": str(exc),
            },
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 1
    finally:
        db.close()

    payload = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    print(payload)
    if args.report_path:
        path = Path(args.report_path)
        path.write_text(payload + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
