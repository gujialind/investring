from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_admin, get_current_user
from app.schemas.nav_price_exception import (
    NavPriceExceptionConfirm,
    NavPriceExceptionCreate,
    NavPriceExceptionDiscoverRequest,
    NavPriceExceptionDiscoverResponse,
    NavPriceExceptionResponse,
    NavPriceExceptionSkipped,
    PaginatedNavPriceExceptionResponse,
)
from app.services import nav_price_exception_service
from app.services.null_guard import reject_explicit_nulls

router = APIRouter()


@router.get("", response_model=PaginatedNavPriceExceptionResponse)
def list_nav_price_exceptions(
    status: Optional[str] = None,
    product_code: Optional[str] = None,
    market: Optional[str] = None,
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页条数"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    items, total = nav_price_exception_service.list_exceptions(
        db, status=status, product_code=product_code, market=market,
        page=page, page_size=page_size,
    )
    return PaginatedNavPriceExceptionResponse(
        items=[NavPriceExceptionResponse.model_validate(i) for i in items],
        total=total, page=page, page_size=page_size,
    )


@router.post("", response_model=NavPriceExceptionResponse)
def create_nav_price_exception(
    payload: NavPriceExceptionCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """人工登记产品级非披露日例外（登记即生效）。权限：仅 admin。"""
    row = nav_price_exception_service.create_manual(
        db,
        product_code=payload.product_code,
        market=payload.market,
        price_date=payload.price_date,
        reason=payload.reason,
        source_ref=payload.source_ref,
    )
    db.commit()
    db.refresh(row)
    return row


@router.post("/discover", response_model=NavPriceExceptionDiscoverResponse)
def discover_nav_price_exceptions(
    payload: NavPriceExceptionDiscoverRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """显式扫描候选例外并幂等登记（不确认、不生效）。权限：仅 admin。"""
    result = nav_price_exception_service.discover_candidates(
        db,
        portfolio_code=payload.portfolio_code,
        target_date=payload.target_date,
        recheck_upstream=payload.recheck_upstream,
    )
    db.commit()
    return NavPriceExceptionDiscoverResponse(
        scanned=result["scanned"],
        created=[NavPriceExceptionResponse.model_validate(r) for r in result["created"]],
        skipped=[NavPriceExceptionSkipped(**s) for s in result["skipped"]],
    )


@router.post("/{exception_id}/confirm", response_model=NavPriceExceptionResponse)
def confirm_nav_price_exception(
    exception_id: int,
    payload: NavPriceExceptionConfirm,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """人工确认例外生效（候选确认，或已驳回/已撤销的重新登记）。权限：仅 admin。"""
    updates = payload.model_dump(exclude_unset=True)
    reject_explicit_nulls(updates)
    row = nav_price_exception_service.confirm(db, exception_id, **updates)
    db.commit()
    db.refresh(row)
    return row


@router.post("/{exception_id}/reject", response_model=NavPriceExceptionResponse)
def reject_nav_price_exception(
    exception_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """驳回候选例外（判为数据源问题，不沿用）。权限：仅 admin。"""
    row = nav_price_exception_service.reject(db, exception_id)
    db.commit()
    db.refresh(row)
    return row


@router.post("/{exception_id}/revoke", response_model=NavPriceExceptionResponse)
def revoke_nav_price_exception(
    exception_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """撤销已确认例外；撤销后需重算受影响快照才回到严格取价。权限：仅 admin。"""
    row = nav_price_exception_service.revoke(db, exception_id)
    db.commit()
    db.refresh(row)
    return row
