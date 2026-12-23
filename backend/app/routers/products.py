from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session
from typing import Literal, Optional
from app.constants.return_periods import SummaryReturnPeriod
from app.database import begin_consistent_read_snapshot, get_db
from app.models.product import Product
from app.schemas.product import (
    ProductCreate,
    ProductUpdate,
    ProductResponse,
    PaginatedProductResponse,
    BatchDataSourceRequest,
    BatchDataSourceAccepted,
    BatchProductTagsRequest,
    BatchProductTagsResponse,
    ProductMarketSummary,
)
from app.dependencies import get_current_user, get_current_admin
from app.services import product_service
from app.services.data_source_switch_job import submit_data_source_switch_job
from app.services.market_data_service import ConflictError
from app.services.null_guard import reject_explicit_nulls

router = APIRouter()


@router.get("", response_model=PaginatedProductResponse)
def get_products(
    product_type: Optional[str] = None,
    market: Optional[str] = None,
    keyword: Optional[str] = None,
    data_source: Optional[str] = None,
    data_source_status: Optional[str] = None,
    # 属性等值筛选（issue #238）：0/False 是合法值，必须判 is not None
    confirm_days: Optional[int] = None,
    nav_lag_days: Optional[int] = None,
    is_qdii: Optional[bool] = None,
    # issue #856：停用筛选（False 是合法值，判 is not None）；不传则全量含停用
    is_active: Optional[bool] = None,
    # 维度筛选（issue #128）
    asset_class_code: Optional[str] = None,
    region_code: Optional[str] = None,
    style_code: Optional[str] = None,
    size_code: Optional[str] = None,
    segment_code: Optional[str] = None,
    # issue #327：默认排除虚拟产品（product_type ∈ VIRTUAL_PRODUCT_TYPES，不可交易），
    # 产品管理页等需查看全部的场景显式传 include_virtual=true；
    # 与其余过滤为 AND 关系（如 product_type=CASH 且默认排除时结果为空）
    include_virtual: bool = False,
    include_metrics: bool = False,
    return_period: SummaryReturnPeriod = "y1",
    sort: Literal["created", "return_desc", "return_asc"] = "created",
    page: Optional[int] = 1,
    page_size: Optional[int] = 20,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if sort != "created":
        begin_consistent_read_snapshot(db)
    query = db.query(Product)
    if not include_virtual:
        query = query.filter(Product.product_type.notin_(product_service.VIRTUAL_PRODUCT_TYPES))
    if product_type:
        query = query.filter(Product.product_type == product_type)
    if market:
        query = query.filter(Product.market == market)
    if keyword:
        # code/name/hk_sale_code 模糊 OR 匹配（issue #155；#705 增 6 位销售码，
        # 使「968050」能搜到库内 10 位码产品）：用户输入的 %/_/ 须转义字面化
        kw = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(or_(
            Product.code.ilike(f"%{kw}%", escape="\\"),
            Product.name.ilike(f"%{kw}%", escape="\\"),
            Product.hk_sale_code.ilike(f"%{kw}%", escape="\\"),
        ))
    if data_source:
        query = query.filter(Product.data_source == data_source)
    if data_source_status:
        query = query.filter(Product.data_source_status == data_source_status)
    if confirm_days is not None:
        query = query.filter(Product.confirm_days == confirm_days)
    if nav_lag_days is not None:
        query = query.filter(Product.nav_lag_days == nav_lag_days)
    if is_qdii is not None:
        query = query.filter(Product.is_qdii == is_qdii)
    if is_active is not None:
        query = query.filter(Product.is_active == is_active)
    if asset_class_code:
        query = query.filter(Product.asset_class_code == asset_class_code)
    if region_code:
        query = query.filter(Product.region_code == region_code)
    if style_code:
        query = query.filter(Product.style_code == style_code)
    if size_code:
        query = query.filter(Product.size_code == size_code)
    if segment_code:
        query = query.filter(Product.segment_code == segment_code)
    total = query.count()
    items, summaries = product_service.get_product_page(
        db, query, page=page, page_size=page_size, include_metrics=include_metrics,
        sort=sort, return_period=return_period,
    )
    responses = []
    for product in items:
        response = ProductResponse.model_validate(product)
        if include_metrics:
            response.market_summary = ProductMarketSummary.model_validate(
                summaries[(product.code, product.market)]
            )
        responses.append(response)
    return PaginatedProductResponse(
        items=responses,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ProductResponse)
def create_product(
    product: ProductCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    new_product = product_service.create_product(
        db,
        code=product.code,
        market=product.market,
        name=product.name,
        product_type=product.product_type,
        asset_class_code=product.asset_class_code,
        region_code=product.region_code,
        style_code=product.style_code,
        size_code=product.size_code,
        segment_code=product.segment_code,
        is_qdii=product.is_qdii,
        nav_lag_days=product.nav_lag_days,
        # #231/#236/#241：仅显式传入才下发（pydantic 默认值不可分辨「未传/显式 null」；
        # 显式 null 穿透到 service 由 validate_confirm_days 拒绝，统一 422 形状）
        **({"confirm_days": product.confirm_days} if "confirm_days" in product.model_fields_set else {}),
        data_source=product.data_source,
        sync_history=bool(product.sync_history),
    )
    db.commit()
    db.refresh(new_product)
    return new_product


@router.post("/batch-data-source", response_model=BatchDataSourceAccepted)
def batch_set_data_source(
    payload: BatchDataSourceRequest,
    current_user=Depends(get_current_admin),
):
    """批量切换数据源（#882，admin）：整批预校验 + 源级快检 fail-fast 零写入，
    通过后落异步 job 立即返回 job_id；逐产品探测/写入/台账在后台执行体。
    终态经 GET /api/sync-jobs/{job_id}，逐产品结果经 /{job_id}/details。"""
    # 显式 null 收口（#579 方向）：顶层 null → INVALID_PARAM；条目内 null 由 service 同码拒绝
    reject_explicit_nulls(payload.model_dump(exclude_unset=True))
    products = [[e.code, e.market] for e in (payload.products or [])]
    try:
        # 任务记录的事务归投递入口自持会话（#592），本端点不注入请求会话
        job_id = submit_data_source_switch_job(products, payload.data_source, triggered_by="manual")
    except ConflictError:
        raise HTTPException(status_code=409, detail="已有批量切换任务在运行中")
    return {"job_id": job_id, "status": "pending", "message": "任务已提交"}


@router.post("/batch-tags", response_model=BatchProductTagsResponse)
def batch_set_product_tags(
    payload: BatchProductTagsRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    result = product_service.batch_update_product_tags(
        db,
        products=[(entry.code, entry.market) for entry in (payload.products or [])],
        tags=payload.tags.model_dump(exclude_unset=True) if payload.tags is not None else {},
    )
    db.commit()
    return result


@router.get("/{code}/{market}", response_model=ProductResponse)
def get_product(
    code: str,
    market: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    product = db.query(Product).filter(
        Product.code == code,
        Product.market == market
    ).first()
    if not product:
        raise HTTPException(status_code=404, detail=f"产品 {code}({market}) 不存在")
    return product


@router.get("/{code}", response_model=ProductResponse)
def get_product_auto_market(
    code: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """不带 market 的产品详情（#83）：唯一市场自动补全；
    LOF 一码多市场抛 MARKET_AMBIGUOUS，交全局 BusinessError handler 返回 422。"""
    _, market = product_service.resolve_product_market(db, code)
    product = db.query(Product).filter(
        Product.code == code,
        Product.market == market
    ).first()
    if not product:
        raise HTTPException(status_code=404, detail=f"产品 {code}({market}) 不存在")
    return product


@router.put("/{code}/{market}", response_model=ProductResponse)
def update_product(
    code: str,
    market: str,
    product: ProductUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    updates = product.dict(exclude_unset=True)
    db_product = product_service.update_product(db, code=code, market=market, updates=updates)
    db.commit()
    db.refresh(db_product)
    return db_product


@router.delete("/{code}/{market}")
def delete_product(
    code: str,
    market: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    product = db.query(Product).filter(
        Product.code == code,
        Product.market == market
    ).first()
    if not product:
        raise HTTPException(status_code=404, detail=f"产品 {code}({market}) 不存在")

    # #906：删除逻辑下沉 service——统一引用校验（PRODUCT_HAS_DEPENDENT_DATA 409）
    # + 审计 + IntegrityError 兜底；404 回显形状由本层保持（locale 守门钉住）。
    product_service.delete_product(db, code=code, market=market)
    db.commit()
    return {"message": f"产品 {code}({market}) 删除成功"}
