from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_
from datetime import date
from typing import Literal, Optional
from app.database import get_db
from app.models.share_change_event import ShareChangeEvent
from app.schemas.share_change_event import (
    ShareChangeEventCreate,
    ShareChangeEventUpdate,
    ShareChangeEventConfirmSelection,
    ShareChangeEventResponse,
    ShareChangeEventPreviewResponse,
    ShareChangeEventEntitlementResponse,
    PaginatedShareEventResponse,
)
from app.dependencies import get_current_user, get_current_admin
from app.utils.db_retry import retry_on_deadlock
from app.utils.quantize import quantize_shares
from app.services.exceptions import BusinessError
from app.services.product_service import build_product_label_maps
from app.services.share_change_event_service import (
    DividendSelection,
    create_share_change_event as create_event_service,
    update_share_change_event as update_event_service,
    confirm_share_change_event as confirm_event_service,
    compute_share_change_event_preview,
    cancel_share_change_event as cancel_event_service,
    unconfirm_share_change_event as unconfirm_event_service,
    delete_share_change_event as delete_event_service,
    get_entitlement_shares as get_entitlement_shares_service,
)

router = APIRouter()


@router.get("", response_model=PaginatedShareEventResponse)
def get_share_change_events(
    portfolio_code: Optional[str] = None,
    status: Optional[str] = None,
    event_type: Optional[str] = None,
    product_code: Optional[str] = None,
    products: Optional[str] = None,
    platform_code: Optional[str] = None,
    ex_date_start: Optional[date] = None,
    ex_date_end: Optional[date] = None,
    page: Optional[int] = 1,
    page_size: Optional[int] = 20,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # 筛选形态对齐调仓列表（#126/#155/#274）：日期闭区间；
    # products 为逗号分隔 `code|market` 复合多选，与 product_code 互斥
    if ex_date_start and ex_date_end and ex_date_start > ex_date_end:
        raise BusinessError(
            "INVALID_DATE_RANGE",
            f"ex_date_start ({ex_date_start}) 不能晚于 ex_date_end ({ex_date_end})",
            http_status=422,
        )
    product_pairs: list[tuple[str, str]] = []
    if products:
        for part in products.split(","):
            part = part.strip()
            if not part:
                continue
            code, _, mkt = part.partition("|")
            if code:
                product_pairs.append((code, mkt))
    if product_pairs and product_code:
        raise BusinessError(
            "PRODUCTS_PARAM_CONFLICT",
            "products 与 product_code 互斥，不能同时传参",
            http_status=422,
        )

    query = db.query(ShareChangeEvent)
    if portfolio_code:
        query = query.filter(ShareChangeEvent.portfolio_code == portfolio_code)
    if status:
        query = query.filter(ShareChangeEvent.status == status)
    if event_type:
        query = query.filter(ShareChangeEvent.event_type == event_type)
    if product_pairs:
        query = query.filter(or_(*(
            and_(ShareChangeEvent.product_code == code, ShareChangeEvent.market == mkt)
            for code, mkt in product_pairs
        )))
    if product_code:
        query = query.filter(ShareChangeEvent.product_code == product_code)
    if platform_code:
        query = query.filter(ShareChangeEvent.platform_code == platform_code)
    if ex_date_start:
        query = query.filter(ShareChangeEvent.ex_date >= ex_date_start)
    if ex_date_end:
        query = query.filter(ShareChangeEvent.ex_date <= ex_date_end)
    total = query.count()
    items = query.order_by(ShareChangeEvent.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    # 读侧派生 product_name（#342，同 trades #175 模式）与显示码（#705）：同批同键，
    # 单次查询内一起取
    pairs = {(e.product_code, e.market) for e in items}
    name_map, display_map = build_product_label_maps(db, pairs)
    enriched = [
        ShareChangeEventResponse.model_validate(e).model_copy(
            update={
                "product_name": name_map.get((e.product_code, e.market)),
                "display_code": display_map.get((e.product_code, e.market)),
            }
        ) for e in items
    ]
    return PaginatedShareEventResponse(items=enriched, total=total, page=page, page_size=page_size)


@router.post("", response_model=ShareChangeEventResponse)
def create_share_change_event(
    event: ShareChangeEventCreate,
    force_cover: bool = Query(False, description="平台覆盖不全时降为 warning（默认阻断）"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    def unit_of_work():
        new_event = create_event_service(
            db,
            portfolio_code=event.portfolio_code,
            event_type=event.event_type,
            ex_date=event.ex_date,
            entitlement_date=event.entitlement_date,
            cash_pay_date=event.cash_pay_date,
            share_confirm_date=event.share_confirm_date,
            product_code=event.product_code,
            market=event.market,
            platform_code=event.platform_code,
            entitlement_shares=event.entitlement_shares,
            shares_before=event.shares_before,
            shares_change=event.shares_change,
            shares_after=event.shares_after,
            cash_change=event.cash_change,
            cash_product_code=event.cash_product_code,
            div_cash=event.div_cash,
            reinvest_nav=event.reinvest_nav,
            ratio=event.ratio,
            event_source=event.event_source,
            tushare_event_id=event.tushare_event_id,
            notes=event.notes,
            force_cover=force_cover,
            allow_duplicate=event.allow_duplicate,
        )
        db.commit()
        db.refresh(new_event)
        return new_event

    return retry_on_deadlock(db, unit_of_work, operation="create_share_change_event")


# #999：单段静态路径必须注册在 GET /{id} 之前，否则会被整数路径参数吞掉并返回 422
@router.get("/entitlement-shares", response_model=ShareChangeEventEntitlementResponse)
def get_entitlement_shares(
    portfolio_code: str,
    product_code: str,
    market: str,
    entitlement_date: date,
    event_type: Optional[Literal[
        "cash_dividend",
        "reinvest_dividend",
        "dividend_pending",
        "share_split",
        "share_merge",
        "bonus_share",
        "forced_adjustment",
    ]] = None,
    platform_code: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """新建事件弹窗的登记日权益份额只读查询（#999）。

    - 仅按 entitlement_date 当天快照计算，不回退最近可用快照；
      合法未来日/非交易日无当天快照返回 200 + missing_snapshot（不 422）
    - viewer 可读；只读，不写库、不 commit/flush、不触发净值同步
    """
    result = get_entitlement_shares_service(
        db,
        portfolio_code=portfolio_code,
        product_code=product_code,
        market=market,
        entitlement_date=entitlement_date,
        platform_code=platform_code,
        event_type=event_type,
    )
    return ShareChangeEventEntitlementResponse(
        entitlement_date=result.entitlement_date,
        as_of=result.as_of,
        # 只读端点响应组装层按展示份额口径量化；共享 query 与确认/预览 adapter 保持原始 Decimal
        entitlement_shares=(
            float(quantize_shares(result.entitlement_shares))
            if result.entitlement_shares is not None
            else None
        ),
        snapshot_found=result.snapshot_found,
        position_found=result.position_found,
        source=result.source,
        missing_reason=result.missing_reason,
        position_count=result.position_count,
    )


# 注册顺序不承载正确性：Starlette 的 /{id} 只匹配单段路径，/{id}/preview 是
# 两段路径、不可能被吞；相邻放置仅为端点聚类可读（#460 评审订正原「必须注册在前」注释）
@router.get("/{id}/preview", response_model=ShareChangeEventPreviewResponse)
def preview_share_change_event(
    id: int,
    event_type: Optional[Literal["cash_dividend", "reinvest_dividend"]] = None,
    cash_pay_date: Optional[date] = None,
    share_confirm_date: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """确认前预览：返回真实确认将写入的份额/现金变动，不落库（与 confirm 共用计算实现）。

    - 仅 pending 状态可预览，否则 422 INVALID_STATUS（与 confirm 同码同消息）
    - 权益登记日无持仓快照 → 422 MISSING_POSITION_SNAPSHOT；
      forced_adjustment 无对应持仓行 → 422 POSITION_NOT_FOUND（#278）
    - 只读：不改事件状态、不写库、不产审计
    """
    event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).first()
    if not event:
        raise HTTPException(status_code=404, detail="份额变动事件不存在")
    if event_type is None and (cash_pay_date is not None or share_confirm_date is not None):
        raise BusinessError("INVALID_PARAM", "预览分红到账日期时须同时指定分红方式 event_type")
    selection = DividendSelection(event_type, cash_pay_date, share_confirm_date) if event_type else None
    preview = compute_share_change_event_preview(db, event, selection=selection)
    return ShareChangeEventPreviewResponse(preview=preview)


@router.get("/{id}", response_model=ShareChangeEventResponse)
def get_share_change_event(
    id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).first()
    if not event:
        raise HTTPException(status_code=404, detail="份额变动事件不存在")
    return event


@router.post("/{id}/confirm")
def confirm_share_change_event(
    id: int,
    selection: Optional[ShareChangeEventConfirmSelection] = None,
    sync_nav: bool = False,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """确认份额变动事件。

    - reinvest_dividend 取除息日数据源净值折算份额并回写 reinvest_nav（#744）；
      净值未同步 → 422 MISSING_NAV，手填净值与数据源不一致 → 422 PRICE_NAV_MISMATCH
    - sync_nav=true：命中 MISSING_NAV 时自动回填净值并重试一次（会访问外部数据源）
    """
    event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).populate_existing().with_for_update().first()
    if not event:
        raise HTTPException(status_code=404, detail="份额变动事件不存在")
    candidate = DividendSelection(**selection.model_dump()) if selection is not None else None
    confirm_event_service(db, event, sync_nav=sync_nav, selection=candidate)
    db.commit()
    db.refresh(event)
    return {"message": "份额变动事件确认成功", "event": ShareChangeEventResponse.from_orm(event)}


@router.post("/{id}/cancel")
def cancel_share_change_event(
    id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).with_for_update().first()
    if not event:
        raise HTTPException(status_code=404, detail="份额变动事件不存在")
    cancel_event_service(db, event)
    db.commit()
    return {"message": "份额变动事件取消成功"}


@router.post("/{id}/unconfirm")
def unconfirm_share_change_event(
    id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """取消确认份额变动事件。

    - 仅 confirmed 状态可 unconfirm，否则 422 INVALID_STATUS
    - 快照保护：ex_date 及之后已有快照则拒绝 422 SNAPSHOT_DEPENDENCY
    - 基金级父记录（platform_code 为空）：级联删除所有子记录后置 pending
    - 平台级记录（platform_code 非空）：直接置 pending
    - 子记录（parent_event_id 非空）单独 unconfirm 拒绝：422 CANNOT_UNCONFIRM_CHILD
    """
    event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).with_for_update().first()
    if not event:
        raise HTTPException(status_code=404, detail="份额变动事件不存在")
    unconfirm_event_service(db, event)
    db.commit()
    db.refresh(event)
    return {"message": "份额变动事件取消确认成功", "event": ShareChangeEventResponse.from_orm(event)}


@router.put("/{id}", response_model=ShareChangeEventResponse)
def update_share_change_event(
    id: int,
    event: ShareChangeEventUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    def unit_of_work():
        # #1166：锁读与 commit 都在重试工作单元内——整事务回滚后外部先读的
        # ORM 对象已失效，重放只能重读。
        db_event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).populate_existing().with_for_update().first()
        if not db_event:
            raise HTTPException(status_code=404, detail="份额变动事件不存在")

        # confirmed 阻断、日期重校验均在 service 单点实现（REST/CLI 共用）
        update_event_service(db, db_event, event.dict(exclude_unset=True))

        db.commit()
        db.refresh(db_event)
        return db_event

    # #1166：交叉换键并发时 PRIMARY 与 uq_share_change_event_dedupe_key 锁序
    # 反转会 1213；整事务被服务端回滚后整段重放（含取锁读与 commit）。
    return retry_on_deadlock(db, unit_of_work, operation="update_share_change_event")


@router.delete("/{id}")
def delete_share_change_event(
    id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    event = db.query(ShareChangeEvent).filter(ShareChangeEvent.id == id).first()
    if not event:
        raise HTTPException(status_code=404, detail="份额变动事件不存在")

    delete_event_service(db, event)
    db.commit()
    return {"message": "份额变动事件删除成功"}
