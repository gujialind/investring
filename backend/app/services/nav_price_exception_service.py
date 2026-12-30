"""产品级非披露日取价例外（#1198）。

例外键是**名义取价日**；只有 `confirmed` 行影响取价，消费方是
`snapshot_service._resolve_snapshot_nav_price`。本服务只做登记与状态流转，不读快照、
不写 `price_record`。

状态流转：`candidate → confirmed`（人工确认）、`candidate → rejected`、
`confirmed → revoked`。`confirmed` 之外的状态都可再次确认——唯一键是
`(product_code, market, price_date)`，不提供删除，故 `rejected` / `revoked` 若不允许
回到 `confirmed` 会成为死路（无法重新登记同一日）。

候选自动发现（PR2）：`register_candidates` 消费 `snapshot_service` 的结构化缺价明细，
幂等登记 `candidate` 行；`discover_candidates` 是显式扫描入口。**自动发现从不写
`confirmed`**——候选必须人工确认后才影响取价。

service 层只抛领域异常，不 commit。
"""
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app import context
from app.constants.audit_actions import (
    ACTION_CONFIRM,
    ACTION_CREATE,
    ACTION_REJECT,
    ACTION_REVOKE,
    RESOURCE_NAV_PRICE_EXCEPTION,
)
from app.models.nav_price_exception import NavPriceException
from app.models.product import Product
from app.services.audit_service import record_audit
from app.services.exceptions import BusinessError, NotFoundError

TREATMENT_CARRY_FORWARD = "carry_forward"
VALID_TREATMENTS = {TREATMENT_CARRY_FORWARD}

STATUS_CANDIDATE = "candidate"
STATUS_CONFIRMED = "confirmed"
STATUS_REJECTED = "rejected"
STATUS_REVOKED = "revoked"
VALID_STATUSES = {STATUS_CANDIDATE, STATUS_CONFIRMED, STATUS_REJECTED, STATUS_REVOKED}

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"

SOURCE_REF_MAX = 500

_STATUS_LABELS = {
    STATUS_CANDIDATE: "候选",
    STATUS_CONFIRMED: "已确认",
    STATUS_REJECTED: "已驳回",
    STATUS_REVOKED: "已撤销",
}


def _audit_payload(row: NavPriceException) -> dict:
    return {
        "product_code": row.product_code,
        "market": row.market,
        "price_date": row.price_date.isoformat(),
        "treatment": row.treatment,
        "status": row.status,
        "source": row.source,
        "reason": row.reason,
        "source_ref": row.source_ref,
    }


def _resource_name(row: NavPriceException) -> str:
    return f"{row.product_code}({row.market}) {row.price_date.isoformat()}"


def _require_reason(reason: Optional[str]) -> str:
    cleaned = (reason or "").strip()
    if not cleaned:
        raise BusinessError(code="INVALID_PARAM", message="例外依据不能为空")
    return cleaned


def _require_source_ref(source_ref: Optional[str]) -> Optional[str]:
    cleaned = (source_ref or "").strip() or None
    if cleaned is not None and len(cleaned) > SOURCE_REF_MAX:
        raise BusinessError(
            code="INVALID_PARAM",
            message=f"依据出处不能超过 {SOURCE_REF_MAX} 个字符",
        )
    return cleaned


def _require_product(db: Session, product_code: str, market: str) -> None:
    exists = db.query(Product.code).filter(
        Product.code == product_code,
        Product.market == market,
    ).first()
    if not exists:
        raise NotFoundError("NOT_FOUND", f"产品 {product_code} ({market}) 不存在")


def _require_status(row: NavPriceException, allowed: set, action: str) -> None:
    if row.status in allowed:
        return
    label = _STATUS_LABELS.get(row.status, row.status)
    if row.status == STATUS_CONFIRMED and action == "确认":
        message = "取价例外已是已确认状态，无需重复确认"
    else:
        message = f"取价例外当前为「{label}」状态，不可{action}"
    raise BusinessError(code="INVALID_STATUS", message=message)


def get_confirmed(
    db: Session, product_code: str, market: str, price_date: date
) -> Optional[NavPriceException]:
    """取价解析消费入口：只返回已确认且 treatment 可生效的例外，其余一律 None。

    `treatment` 必须一并过滤：解析层对任何 `confirmed` 行都按「沿用最近已入库净值」处理，
    若只判 status，PR2 自动发现写入的未知 treatment 会被静默当成沿用放行。
    """
    return db.query(NavPriceException).filter(
        NavPriceException.product_code == product_code,
        NavPriceException.market == market,
        NavPriceException.price_date == price_date,
        NavPriceException.status == STATUS_CONFIRMED,
        NavPriceException.treatment == TREATMENT_CARRY_FORWARD,
    ).first()


def list_confirmed_dates(
    db: Session, product_code: str, market: str, start_date: date, end_date: date
) -> Set[date]:
    """覆盖盘点消费入口（#1198 PR3）：区间内已确认且 treatment 可生效的名义取价日。

    与 `get_confirmed` 同判据（status + treatment 双过滤），只是把单日等值换成区间：
    「哪些日期允许沿用」只有这一处定义，盘点与取价解析不得各判一次。
    """
    return {
        row[0]
        for row in db.query(NavPriceException.price_date).filter(
            NavPriceException.product_code == product_code,
            NavPriceException.market == market,
            NavPriceException.price_date >= start_date,
            NavPriceException.price_date <= end_date,
            NavPriceException.status == STATUS_CONFIRMED,
            NavPriceException.treatment == TREATMENT_CARRY_FORWARD,
        ).all()
    }


def get_by_id(db: Session, exception_id: int) -> NavPriceException:
    row = db.query(NavPriceException).filter(NavPriceException.id == exception_id).first()
    if not row:
        raise NotFoundError("NOT_FOUND", f"取价例外 {exception_id} 不存在")
    return row


def list_exceptions(
    db: Session,
    *,
    status: Optional[str] = None,
    product_code: Optional[str] = None,
    market: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> Tuple[List[NavPriceException], int]:
    if status is not None and status not in VALID_STATUSES:
        raise BusinessError(
            code="INVALID_PARAM",
            message=f"status 仅支持 {'、'.join(sorted(VALID_STATUSES))}",
        )
    query = db.query(NavPriceException)
    if status is not None:
        query = query.filter(NavPriceException.status == status)
    if product_code is not None:
        query = query.filter(NavPriceException.product_code == product_code)
    if market is not None:
        query = query.filter(NavPriceException.market == market)
    total = query.count()
    items = (
        query.order_by(NavPriceException.price_date.desc(), NavPriceException.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return items, total


def create_manual(
    db: Session,
    *,
    product_code: str,
    market: str,
    price_date: date,
    reason: str,
    source_ref: Optional[str] = None,
) -> NavPriceException:
    """人工直接登记（`source=manual`、`status=confirmed`）。

    同一键已存在即拒绝（`ALREADY_EXISTS`）：候选走 confirm、已撤销/已驳回走 confirm
    重新生效，不在这里隐式复活，避免脚本重放悄悄改状态。
    """
    _require_product(db, product_code, market)
    cleaned_reason = _require_reason(reason)
    cleaned_ref = _require_source_ref(source_ref)

    existing = db.query(NavPriceException).filter(
        NavPriceException.product_code == product_code,
        NavPriceException.market == market,
        NavPriceException.price_date == price_date,
    ).first()
    if existing:
        raise BusinessError(
            code="ALREADY_EXISTS",
            message=(
                f"取价例外 {product_code}({market}) {price_date.isoformat()} 已存在"
                f"（id={existing.id}，状态={_STATUS_LABELS.get(existing.status, existing.status)}），"
                f"请改用确认或撤销"
            ),
            http_status=400,
            details={"existing_id": existing.id, "existing_status": existing.status},
        )

    row = NavPriceException(
        product_code=product_code,
        market=market,
        price_date=price_date,
        treatment=TREATMENT_CARRY_FORWARD,
        status=STATUS_CONFIRMED,
        source=SOURCE_MANUAL,
        reason=cleaned_reason,
        source_ref=cleaned_ref,
        created_by=context.get_actor(),
        confirmed_by=context.get_actor(),
        confirmed_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        action=ACTION_CREATE,
        resource_type=RESOURCE_NAV_PRICE_EXCEPTION,
        resource_id=str(row.id),
        resource_name=_resource_name(row),
        new_value=_audit_payload(row),
    )
    return row


def confirm(
    db: Session,
    exception_id: int,
    *,
    reason: str,
    source_ref: Optional[str] = None,
) -> NavPriceException:
    """人工确认生效：`candidate` 正常确认；`rejected` / `revoked` 为重新登记同一日。

    `source_ref` 三态：**省略**（None）保留原值；**显式空串**归一为不填即清空
    （`_require_source_ref`）；**显式 null** 由 router 的 `reject_explicit_nulls` 拒 422。
    """
    row = get_by_id(db, exception_id)
    _require_status(row, {STATUS_CANDIDATE, STATUS_REJECTED, STATUS_REVOKED}, "确认")
    cleaned_reason = _require_reason(reason)

    old_value = _audit_payload(row)
    row.status = STATUS_CONFIRMED
    row.reason = cleaned_reason
    if source_ref is not None:
        row.source_ref = _require_source_ref(source_ref)
    row.confirmed_by = context.get_actor()
    row.confirmed_at = datetime.now()
    db.flush()
    record_audit(
        db,
        action=ACTION_CONFIRM,
        resource_type=RESOURCE_NAV_PRICE_EXCEPTION,
        resource_id=str(row.id),
        resource_name=_resource_name(row),
        old_value=old_value,
        new_value=_audit_payload(row),
    )
    return row


def reject(db: Session, exception_id: int) -> NavPriceException:
    row = get_by_id(db, exception_id)
    _require_status(row, {STATUS_CANDIDATE}, "驳回")

    old_value = _audit_payload(row)
    row.status = STATUS_REJECTED
    db.flush()
    record_audit(
        db,
        action=ACTION_REJECT,
        resource_type=RESOURCE_NAV_PRICE_EXCEPTION,
        resource_id=str(row.id),
        resource_name=_resource_name(row),
        old_value=old_value,
        new_value=_audit_payload(row),
    )
    return row


def revoke(db: Session, exception_id: int) -> NavPriceException:
    """撤销已确认例外。撤销后需重算受影响快照才会回到严格取价（调用方负责）。"""
    row = get_by_id(db, exception_id)
    _require_status(row, {STATUS_CONFIRMED}, "撤销")

    old_value = _audit_payload(row)
    row.status = STATUS_REVOKED
    db.flush()
    record_audit(
        db,
        action=ACTION_REVOKE,
        resource_type=RESOURCE_NAV_PRICE_EXCEPTION,
        resource_id=str(row.id),
        resource_name=_resource_name(row),
        old_value=old_value,
        new_value=_audit_payload(row),
    )
    return row


def _candidate_evidence(detail: Dict[str, Any]) -> Dict[str, Any]:
    """把结构化缺价明细收成候选证据：待办展示所需的组合/日期/最近可用净值 + 本地证据。"""
    return {
        "portfolio_code": detail.get("portfolio_code"),
        "target_date": detail.get("target_date"),
        "nav_rule": detail.get("nav_rule"),
        "reason": detail.get("reason"),
        "prior_price_date": detail.get("prior_price_date"),
        "prior_unit_price": detail.get("prior_unit_price"),
        **(detail.get("evidence") or {}),
    }


def register_candidates(
    db: Session, details: List[Dict[str, Any]]
) -> Tuple[List[NavPriceException], List[Dict[str, Any]]]:
    """把结构化缺价明细幂等登记为候选例外（#1198 PR2）。

    同一 `(product_code, market, 名义取价日)` 已有行（**任何状态**）即跳过，不新增也不
    覆盖——`confirmed` / `rejected` / `revoked` 是人工结论，自动发现不得改写；驳回后同一
    键因此不再重复产出候选。`product_missing`（悬空产品码，#906）不是非披露日形态，不产出
    候选。

    返回 `(created, skipped)`；skipped 条目带既有行 id 与状态，供调用方与用户核对幂等结果。
    """
    created: List[NavPriceException] = []
    skipped: List[Dict[str, Any]] = []
    for detail in details:
        if detail.get("reason") == "product_missing":
            continue
        product_code = detail["product_code"]
        market = detail["market"]
        price_date = date.fromisoformat(detail["nominal_date"])

        existing = db.query(NavPriceException).filter(
            NavPriceException.product_code == product_code,
            NavPriceException.market == market,
            NavPriceException.price_date == price_date,
        ).first()
        if existing:
            skipped.append({
                "exception_id": existing.id,
                "product_code": product_code,
                "market": market,
                "price_date": price_date.isoformat(),
                "status": existing.status,
            })
            continue

        row = NavPriceException(
            product_code=product_code,
            market=market,
            price_date=price_date,
            treatment=TREATMENT_CARRY_FORWARD,
            status=STATUS_CANDIDATE,
            source=SOURCE_AUTO,
            evidence=_candidate_evidence(detail),
            created_by=context.get_actor(),
        )
        db.add(row)
        db.flush()
        record_audit(
            db,
            action=ACTION_CREATE,
            resource_type=RESOURCE_NAV_PRICE_EXCEPTION,
            resource_id=str(row.id),
            resource_name=_resource_name(row),
            new_value=_audit_payload(row),
        )
        created.append(row)
    return created, skipped


def discover_candidates(
    db: Session,
    *,
    portfolio_code: str,
    target_date: date,
    recheck_upstream: bool = False,
) -> Dict[str, Any]:
    """显式扫描入口（#1198 PR2）：按组合 + 日期找出缺价明细并幂等登记候选。

    扫描走 `snapshot_service.collect_missing_nav_details`（校验侧单点，只读、不写库），
    不另立产品集合口径。`recheck_upstream=True` 时对每条明细补一次上游复查——外部请求
    只在显式入口提供，自动快照任务不发（限频与上游故障会连带拖垮任务）。
    """
    from app.models.portfolio import Portfolio
    from app.services.data_source_probe import recheck_nav_on_date
    from app.services.snapshot_service import collect_missing_nav_details

    if not db.query(Portfolio.code).filter(Portfolio.code == portfolio_code).first():
        raise NotFoundError("NOT_FOUND", f"组合 {portfolio_code} 不存在")

    details = collect_missing_nav_details(db, portfolio_code, target_date)
    if recheck_upstream:
        for detail in details:
            if detail.get("reason") == "product_missing":
                continue
            product = db.query(Product).filter(
                Product.code == detail["product_code"],
                Product.market == detail["market"],
            ).first()
            if product is None:
                continue
            detail["evidence"]["upstream_recheck"] = recheck_nav_on_date(
                product.code,
                product.market,
                product.data_source,
                date.fromisoformat(detail["nominal_date"]),
            )

    created, skipped = register_candidates(db, details)
    return {"scanned": len(details), "created": created, "skipped": skipped}
