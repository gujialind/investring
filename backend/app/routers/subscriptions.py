from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import date
from decimal import Decimal
from app.database import get_db
from app.models.subscription import Subscription
from app.models.portfolio import Portfolio
from app.models.investor import Investor
from app.models.platform import Platform
from app.services.subscription_service import (
    calculate_subscription_confirm_preview,
    confirm_single_subscription,
    unconfirm_single_subscription,
    create_subscription as create_subscription_service,
    update_subscription as update_subscription_service,
    cancel_subscription as cancel_subscription_service,
    delete_subscription as delete_subscription_service,
    list_subscriptions,
)
from app.schemas.subscription import (
    SubscriptionCreate,
    SubscriptionUpdate,
    SubscriptionResponse,
    PaginatedSubscriptionResponse,
    SubscriptionPreviewResult,
    SubscriptionPreviewResponse,
)
from app.dependencies import get_current_user, get_current_admin
from app.utils.db_retry import retry_on_deadlock

router = APIRouter()


@router.get("", response_model=PaginatedSubscriptionResponse)
def get_subscriptions(
    portfolio_code: Optional[str] = None,
    investor_code: Optional[str] = None,
    status: Optional[str] = None,
    sub_type: Optional[str] = None,
    platform_code: Optional[str] = None,
    apply_date_start: Optional[date] = None,
    apply_date_end: Optional[date] = None,
    confirm_date_start: Optional[date] = None,
    confirm_date_end: Optional[date] = None,
    page: Optional[int] = 1,
    page_size: Optional[int] = 20,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_user),
):
    # viewer 只能查看自己的记录（权限归适配层，过滤归 service）
    if current_user.role != "admin":
        investor_code = current_user.code
    items, total = list_subscriptions(
        db,
        portfolio_code=portfolio_code,
        investor_code=investor_code,
        status=status,
        sub_type=sub_type,
        platform_code=platform_code,
        apply_date_start=apply_date_start,
        apply_date_end=apply_date_end,
        confirm_date_start=confirm_date_start,
        confirm_date_end=confirm_date_end,
        page=page,
        page_size=page_size,
    )
    return PaginatedSubscriptionResponse(
        items=[SubscriptionResponse.model_validate(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=SubscriptionResponse)
def create_subscription(
    subscription: SubscriptionCreate,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    def unit_of_work():
        new_sub = create_subscription_service(
            db,
            portfolio_code=subscription.portfolio_code,
            investor_code=subscription.investor_code,
            platform_code=subscription.platform_code,
            sub_type=subscription.sub_type,
            apply_date=subscription.apply_date,
            amount=subscription.amount,
            shares=subscription.shares,
            notes=subscription.notes,
            allow_duplicate=subscription.allow_duplicate,
        )
        db.commit()
        db.refresh(new_sub)
        return new_sub

    # #997：1213 可能发生在唯一键插入或 commit；重试必须覆盖整个工作单元。
    return retry_on_deadlock(db, unit_of_work, operation="create_subscription")


# 注意：必须注册在 GET /{id} 之前，避免路径 "preview" 被 /{id} 吞掉
@router.get("/{id}/preview", response_model=SubscriptionPreviewResponse)
def preview_subscription_confirm(
    id: int,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    """确认前预览：返回真实确认将写入的净值/份额/金额/确认日，不落库（与 confirm 共用计算实现）"""
    subscription = db.query(Subscription).filter(Subscription.id == id).first()
    if not subscription:
        raise HTTPException(status_code=404, detail="申赎记录不存在")

    preview = calculate_subscription_confirm_preview(db, subscription)
    preview.pop("portfolio", None)  # ORM 对象仅供 confirm 复用，不进响应 schema
    return SubscriptionPreviewResponse(
        subscription=SubscriptionResponse.from_orm(subscription),
        preview=SubscriptionPreviewResult(**preview),
    )


@router.get("/{id}", response_model=SubscriptionResponse)
def get_subscription(
    id: int,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_user),
):
    subscription = db.query(Subscription).filter(Subscription.id == id).first()
    if not subscription:
        raise HTTPException(status_code=404, detail="申赎记录不存在")
    if current_user.role != "admin" and subscription.investor_code != current_user.code:
        raise HTTPException(status_code=403, detail="无权查看该申赎记录")
    return subscription



@router.post("/{id}/confirm")
def confirm_subscription(
    id: int,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    subscription = db.query(Subscription).filter(Subscription.id == id).with_for_update().first()
    if not subscription:
        raise HTTPException(status_code=404, detail="申赎记录不存在")

    confirm_single_subscription(db, subscription)

    db.commit()
    db.refresh(subscription)
    resp = SubscriptionResponse.from_orm(subscription)
    return {
        "message": "申赎记录确认成功",
        "id": resp.id,
        "portfolio_code": resp.portfolio_code,
        "sub_type": resp.sub_type,
        "amount": resp.amount,
        "shares": resp.shares,
        "unit_price": resp.unit_price,
        "status": resp.status,
        "confirm_date": resp.confirm_date,
        "subscription": resp,
    }


@router.post("/{id}/cancel")
def cancel_subscription(
    id: int,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    subscription = db.query(Subscription).filter(Subscription.id == id).with_for_update().first()
    if not subscription:
        raise HTTPException(status_code=404, detail="申赎记录不存在")

    cancel_subscription_service(db, subscription)
    db.commit()
    return {"message": "申赎记录取消成功"}


@router.post("/{id}/unconfirm")
def unconfirm_subscription(
    id: int,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    subscription = db.query(Subscription).filter(Subscription.id == id).with_for_update().first()
    if not subscription:
        raise HTTPException(status_code=404, detail="申赎记录不存在")

    unconfirm_single_subscription(db, subscription)

    db.commit()
    return {"message": "申赎记录取消确认成功"}


@router.put("/{id}", response_model=SubscriptionResponse)
def update_subscription(
    id: int,
    subscription: SubscriptionUpdate,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    def unit_of_work():
        # 与 cancel/confirm 一致：锁定后刷新，避免 PUT 用读取时的 pending 旧状态
        # 覆盖并发取消并把已释放的 dedupe_key 重新写回（#997）。
        # #1166：锁读必须在重试工作单元内——整事务回滚后外部先读的 ORM 对象
        # 已失效，重放只能重读。
        db_subscription = (
            db.query(Subscription)
            .filter(Subscription.id == id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if not db_subscription:
            raise HTTPException(status_code=404, detail="申赎记录不存在")

        # 业务校验单一实现于 service 层（issue #202：apply_date 编辑支持）
        # updates 每轮重建：service 会就地量化金额/份额并补 confirm_date。
        update_subscription_service(
            db, db_subscription, subscription.dict(exclude_unset=True)
        )

        db.commit()
        db.refresh(db_subscription)
        return db_subscription

    # #1166：交叉换键并发时 PRIMARY 与 uq_subscription_dedupe_key 锁序反转会
    # 1213；整事务被服务端回滚后整段重放（含取锁读与 commit）。
    return retry_on_deadlock(db, unit_of_work, operation="update_subscription")


@router.delete("/{id}")
def delete_subscription(
    id: int,
    db: Session = Depends(get_db),
    current_user: Investor = Depends(get_current_admin),
):
    subscription = db.query(Subscription).filter(Subscription.id == id).first()
    if not subscription:
        raise HTTPException(status_code=404, detail="申赎记录不存在")

    delete_subscription_service(db, subscription)
    db.commit()
    return {"message": "申赎记录删除成功"}
