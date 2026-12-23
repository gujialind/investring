from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from datetime import date
from decimal import Decimal
from app.constants.return_periods import HoldingReturnPeriod
from app.database import begin_consistent_read_snapshot, get_db
from app.models.asset_classification import AssetClassification
from app.models.platform import Platform
from app.models.portfolio_position import PortfolioPosition
from app.models.portfolio_value_snapshot import PortfolioValueSnapshot
from app.models.product import Product
from app.schemas.position import (
    PositionCreate,
    PositionUpdate,
    PositionResponse,
    PaginatedPositionResponse,
    CashPositionUpdate,
    CashReferenceResponse,
    HoldingProductAggregate,
    HoldingProductPlatformSlice,
    HoldingsByProductResponse,
    HoldingPlatformAggregate,
    HoldingsByPlatformResponse,
)
from app.services.holding_aggregation_service import (
    aggregate_holdings_by_platform,
    aggregate_holdings_by_product,
)
from app.services.position_service import (
    calculate_available_cash,
    calculate_available_shares,
    calculate_investor_available_shares,
    compute_derived_fields,
)
from app.dependencies import get_current_user, get_current_admin
from app.utils.product_code import display_code

router = APIRouter()


@router.get("", response_model=PaginatedPositionResponse)
def get_positions(
    portfolio_code: Optional[str] = None,
    snapshot_date: Optional[date] = None,
    page: Optional[int] = 1,
    page_size: Optional[int] = 20,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    query = db.query(PortfolioPosition)
    if portfolio_code:
        query = query.filter(PortfolioPosition.portfolio_code == portfolio_code)
    if snapshot_date:
        query = query.filter(PortfolioPosition.snapshot_date == snapshot_date)
    else:
        # 默认查询最新快照：每个组合的最新快照日（组合级，非产品级）
        # 按组合取 max(snapshot_date)，避免清仓/在途消除后回退到陈旧行（#105）
        subq = (
            db.query(
                PortfolioPosition.portfolio_code,
                func.max(PortfolioPosition.snapshot_date).label("max_date"),
            )
            .group_by(PortfolioPosition.portfolio_code)
            .subquery()
        )
        query = query.join(
            subq,
            (PortfolioPosition.portfolio_code == subq.c.portfolio_code)
            & (PortfolioPosition.snapshot_date == subq.c.max_date),
        )
    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()

    # 读侧派生字段（全部批量查询，防 N+1）：
    # 产品名称、五维度标签（code+name 成对）、盈亏/收益率、daily_profit（issue #99/#128）
    codes = {p.product_code for p in items}
    name_map = {}
    display_map = {}
    dims_by_product = {}
    qdii_map = {}
    nav_lag_map = {}
    dim_codes = set()
    if codes:
        for prod in db.query(
            Product.code, Product.market, Product.name, Product.is_qdii,
            Product.nav_lag_days, Product.hk_sale_code,
            Product.asset_class_code, Product.region_code, Product.style_code,
            Product.size_code, Product.segment_code,
        ).filter(Product.code.in_(codes)).all():
            name_map[(prod.code, prod.market)] = prod.name
            display_map[(prod.code, prod.market)] = display_code(
                prod.code, prod.market, prod.hk_sale_code
            )
            qdii_map[(prod.code, prod.market)] = prod.is_qdii
            nav_lag_map[(prod.code, prod.market)] = prod.nav_lag_days
            dims = (prod.asset_class_code, prod.region_code, prod.style_code,
                    prod.size_code, prod.segment_code)
            dims_by_product[(prod.code, prod.market)] = dims
            dim_codes.update(c for c in dims if c)

    # 维度值 code → 展示名（维度字典批量查询，issue #128）
    dim_name_by_code = {}
    if dim_codes:
        for ac_code, ac_name in db.query(
            AssetClassification.code, AssetClassification.name
        ).filter(AssetClassification.code.in_(dim_codes)).all():
            dim_name_by_code[ac_code] = ac_name

    # platform_name：平台编码 → 名称（批量 enrich，防 N+1，issue #106）
    platform_codes = {p.platform_code for p in items if p.platform_code}
    platform_name_map = {}
    if platform_codes:
        for plat in db.query(Platform.code, Platform.name).filter(
            Platform.code.in_(platform_codes)
        ).all():
            platform_name_map[plat.code] = plat.name

    # daily_profit / 现金累计收益 / 分红加回：共享一次流水聚合（issue #103，防三函数重复查询）
    derived = compute_derived_fields(db, items)
    daily_profits = derived["daily_profits"]
    cash_profits = derived["cash_profits"]
    event_addbacks = derived["event_addbacks"]

    enriched = []
    for p in items:
        row = PositionResponse.model_validate(p).model_dump()
        key = (p.portfolio_code, p.product_code, p.market, p.platform_code)
        row["product_name"] = name_map.get((p.product_code, p.market))
        row["display_code"] = display_map.get((p.product_code, p.market))
        row["is_qdii"] = qdii_map.get((p.product_code, p.market))
        row["nav_lag_days"] = nav_lag_map.get((p.product_code, p.market)) or 0
        dims = dims_by_product.get((p.product_code, p.market))
        if dims:
            for field, code in zip(
                ("asset_class", "region", "style", "size", "segment"), dims
            ):
                row[f"{field}_code"] = code
                row[f"{field}_name"] = dim_name_by_code.get(code) if code else None
        row["platform_name"] = platform_name_map.get(p.platform_code) if p.platform_code else None
        row["daily_profit"] = daily_profits.get(key)
        if p.shares is not None and p.cost_price is not None and p.market_value is not None:
            # 非现金行：市值 − 成本 + 累计分红加回（复权口径，路线 C）
            cost = float(p.shares) * float(p.cost_price)
            profit_loss = float(p.market_value) - cost + event_addbacks.get(key, 0.0)
            row["profit_loss"] = round(profit_loss, 4)
            row["profit_loss_percent"] = round(profit_loss / cost * 100, 4) if cost else None
        elif p.product_code == "CASH" and p.shares is None:
            # CASH 行：现金累计收益口径，≈0
            row["profit_loss"] = cash_profits.get(key)
        enriched.append(row)

    return PaginatedPositionResponse(
        items=[PositionResponse.model_validate(row) for row in enriched],
        total=total,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# #595 组合详情页双视图聚合（读侧，service 装配 Decimal，此处 shaping 为 float）
# 口径单一事实来源：holding_aggregation_service 模块 docstring
# ---------------------------------------------------------------------------


def _round4(value):
    """读侧展示舍入（同本文件持仓列表 profit_loss 惯例）；None 透传。"""
    return round(float(value), 4) if value is not None else None


def _shape_product_slice(item: dict) -> HoldingProductPlatformSlice:
    return HoldingProductPlatformSlice(
        platform_code=item["platform_code"],
        platform_name=item["platform_name"],
        market_value=_round4(item["market_value"]),
        shares=_round4(item["shares"]),
        cash_amount=_round4(item["cash_amount"]),
        holding_profit=_round4(item["holding_profit"]),
        cumulative_profit=_round4(item["cumulative_profit"]),
        daily_profit=_round4(item["daily_profit"]),
        ratio_in_product=_round4(item["ratio_in_product"]),
    )


def _shape_product_aggregate(item: dict) -> HoldingProductAggregate:
    return HoldingProductAggregate(
        product_code=item["product_code"],
        market=item["market"],
        product_name=item["product_name"],
        **{k: item.get(k) for k in (
            "asset_class_code", "asset_class_name", "region_code", "region_name",
            "style_code", "style_name", "size_code", "size_name",
            "segment_code", "segment_name",
        )},
        market_value=_round4(item["market_value"]),
        ratio=_round4(item["ratio"]),
        shares=_round4(item["shares"]),
        cash_amount=_round4(item["cash_amount"]),
        holding_profit=_round4(item["holding_profit"]),
        holding_profit_percent=_round4(item["holding_profit_percent"]),
        daily_profit=_round4(item["daily_profit"]),
        cumulative_profit=_round4(item["cumulative_profit"]),
        interval_return=_round4(item.get("interval_return")),
        return_reason=item.get("return_reason"),
        return_basis=item.get("return_basis"),
        return_as_of=item.get("return_as_of"),
        latest_value_date=item.get("latest_value_date"),
        daily_change_percent=_round4(item.get("daily_change_percent")),
        nav_lag_days=item.get("nav_lag_days"),
        platforms=[_shape_product_slice(s) for s in item["platforms"]],
    )


@router.get(
    "/portfolio/{portfolio_code}/holdings/by-product",
    response_model=HoldingsByProductResponse,
)
def get_holdings_by_product(
    portfolio_code: str,
    snapshot_date: Optional[date] = None,
    return_period: HoldingReturnPeriod = "y1",
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """按产品聚合的持仓视图：跨平台合计 + 平台分布 + 维度元数据。

    snapshot_date 缺省 = 组合级最新快照日；显式传入则该日无持仓/市值快照即
    404 NOT_FOUND（不校验交易日或未来日，同样落 404），响应 snapshot_date
    与入参一致（#672）。
    口径（过滤/在途/降级/部分和置 None）见 holding_aggregation_service 模块 docstring。
    """
    # #1169：首次 DB 查询前建立 RR 只读一致快照（MySQL；SQLite no-op），持仓行/
    # 派生字段/累计收益/行情聚合与缓存版本读共用同一快照，不与交错写入混合。
    begin_consistent_read_snapshot(db)
    result = aggregate_holdings_by_product(
        db, portfolio_code, snapshot_date, return_period=return_period
    )
    return HoldingsByProductResponse(
        portfolio_code=result["portfolio_code"],
        snapshot_date=result["snapshot_date"],
        total_market_value=_round4(result["total_market_value"]),
        in_transit_market_value=_round4(result["in_transit_market_value"]) or 0.0,
        return_period=result["return_period"],
        products=[_shape_product_aggregate(p) for p in result["products"]],
    )


@router.get(
    "/portfolio/{portfolio_code}/holdings/by-platform",
    response_model=HoldingsByPlatformResponse,
)
def get_holdings_by_platform(
    portfolio_code: str,
    snapshot_date: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """按平台聚合的持仓视图：市值/现金余额/产品数/收益合计。

    snapshot_date 缺省 = 组合级最新快照日；显式传入则该日无持仓/市值快照即
    404 NOT_FOUND（不校验交易日或未来日，同样落 404），响应 snapshot_date
    与入参一致（#672）。
    口径（过滤/在途/降级/部分和置 None）见 holding_aggregation_service 模块 docstring。
    """
    result = aggregate_holdings_by_platform(db, portfolio_code, snapshot_date)
    return HoldingsByPlatformResponse(
        portfolio_code=result["portfolio_code"],
        snapshot_date=result["snapshot_date"],
        total_market_value=_round4(result["total_market_value"]),
        platforms=[
            HoldingPlatformAggregate(
                platform_code=p["platform_code"],
                platform_name=p["platform_name"],
                platform_type=p["platform_type"],
                market_value=_round4(p["market_value"]),
                cash_balance=_round4(p["cash_balance"]),
                in_transit_market_value=_round4(p["in_transit_market_value"]) or 0.0,
                product_count=p["product_count"],
                holding_profit=_round4(p["holding_profit"]),
                cumulative_profit=_round4(p["cumulative_profit"]),
                ratio=_round4(p["ratio"]),
            )
            for p in result["platforms"]
        ],
    )


@router.post("", response_model=PositionResponse)
def create_position(
    position: PositionCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    # (g) 禁止直接操作 portfolio_position 表（快照为系统生成，不可手动创建）
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "error": "POSITION_TABLE_PROTECTED",
            "message": "持仓快照由系统自动生成，不可手动创建。如需修改现金持仓，请使用 /portfolio/{portfolio_code}/cash-position 端点",
        },
    )


@router.get("/{id}", response_model=PositionResponse)
def get_position(
    id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    position = db.query(PortfolioPosition).filter(PortfolioPosition.id == id).first()
    if not position:
        raise HTTPException(status_code=404, detail="持仓记录不存在")
    return position


@router.put("/{id}", response_model=PositionResponse)
def update_position(
    id: int,
    position: PositionUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    # (g) 禁止直接操作 portfolio_position 表
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "error": "POSITION_TABLE_PROTECTED",
            "message": "持仓快照由系统自动生成，不可手动修改。如需修改现金持仓，请使用 /portfolio/{portfolio_code}/cash-position 端点",
        },
    )


@router.delete("/{id}")
def delete_position(
    id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    # (g) 禁止直接操作 portfolio_position 表
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "error": "POSITION_TABLE_PROTECTED",
            "message": "持仓快照由系统自动生成，不可手动删除。如需删除快照，请使用 DELETE /snapshots/{portfolio_code}/{snapshot_date}",
        },
    )


@router.get("/portfolio/{portfolio_code}/available-cash")
def get_available_cash(
    portfolio_code: str,
    platform_code: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.models.portfolio import Portfolio

    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise HTTPException(status_code=404, detail=f"组合 {portfolio_code} 不存在")

    cash = calculate_available_cash(db, portfolio_code, platform_code, as_of_date=date.today())
    result = {"portfolio_code": portfolio_code, "available_cash": float(cash)}
    if platform_code:
        result["platform_code"] = platform_code
    return result


@router.get("/portfolio/{portfolio_code}/product/{product_code}/available-shares")
def get_available_shares(
    portfolio_code: str,
    product_code: str,
    market: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.models.portfolio import Portfolio

    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise HTTPException(status_code=404, detail=f"组合 {portfolio_code} 不存在")

    shares = calculate_available_shares(db, portfolio_code, product_code, market)
    return {
        "portfolio_code": portfolio_code,
        "product_code": product_code,
        "market": market,
        "available_shares": float(shares),
    }


@router.get("/portfolio/{portfolio_code}/investor/{investor_code}/available-shares")
def get_investor_available_shares(
    portfolio_code: str,
    investor_code: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.models.investor import Investor
    from app.models.portfolio import Portfolio

    portfolio = db.query(Portfolio).filter(Portfolio.code == portfolio_code).first()
    if not portfolio:
        raise HTTPException(status_code=404, detail=f"组合 {portfolio_code} 不存在")
    investor = db.query(Investor).filter(Investor.code == investor_code).first()
    if not investor:
        raise HTTPException(status_code=404, detail=f"投资人 {investor_code} 不存在")

    shares = calculate_investor_available_shares(db, portfolio_code, investor_code)
    return {
        "portfolio_code": portfolio_code,
        "investor_code": investor_code,
        "available_shares": float(shares),
    }


@router.post("/portfolio/{portfolio_code}/cash-position")
def update_cash_position(
    portfolio_code: str,
    request: CashPositionUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """
    更新非净值型资产（现金）金额
    
    权限：仅admin
    规则：
    - 必须在交易日进行
    - 必须指定平台代码
    - 金额闸门（issue #644）：0 <= cash_amount <= 99999999999.9999
      （manual_market_value 列 Numeric(15,4) 容量：15 位总数字减 4 位小数
      ⇒ 整数位 11 位；0 合法 = 清空当日现金）。可接受的最大值按分为
      99999999999.99——原值恰好等于列容量时量化到 2 位会进位超界、被第二道闸门拒绝。
      负值、非有限数或超上限拒绝 INVALID_AMOUNT
    - 写入 manual_market_value 表（按日期绝对替换），不再直接写 portfolio_position
    - 快照闸门（#976）：写入日 <= 最新快照日（更新已写入快照）时拒绝
      SNAPSHOT_DEPENDENCY（422），须先在快照管理删除该日及之后的快照
    - 响应保留 requires_snapshot_regen 字段（兼容），受上述闸门约束后恒为 false
    - 同日存在已确认现金交易时附 warnings 提示（issue #88，不阻断）
    """
    from app.services.position_service import update_cash_position as update_cash_service

    result = update_cash_service(
        db,
        portfolio_code=portfolio_code,
        platform_code=request.platform_code,
        amount=request.cash_amount,
        update_date=request.update_date,
        created_by=current_user.code if hasattr(current_user, 'code') else None,
    )
    db.commit()

    return {
        "success": True,
        "message": "可用现金更新已写入 manual_market_value",
        "portfolio_code": result["portfolio_code"],
        "platform_code": result["platform_code"],
        "cash_amount": result["cash_amount"],
        "update_date": result["update_date"].isoformat(),
        "requires_snapshot_regen": result["requires_snapshot_regen"],
        "warnings": result["warnings"],
    }


@router.get(
    "/portfolio/{portfolio_code}/cash-position/reference",
    response_model=CashReferenceResponse,
)
def get_cash_position_reference(
    portfolio_code: str,
    platform_code: str,
    value_date: date,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """
    该日可用现金（更新前）参照值（#976，只读）

    权限：仅admin
    规则：
    - 定义 = 截至 value_date、假设该 (组合, 平台, 日期) 的更新不存在时的可用现金；
      基线取严格早于 value_date 的最新快照日
    - 非交易日仍返回可用值，不返回 4xx；blocked_reason 优先级
      non_trading_day > snapshot_covered
    """
    from app.services.position_service import calculate_cash_reference

    return calculate_cash_reference(
        db,
        portfolio_code=portfolio_code,
        platform_code=platform_code,
        value_date=value_date,
    )


@router.get("/portfolio/{portfolio_code}/cash-position")
def list_cash_overrides(
    portfolio_code: str,
    platform_code: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """
    查询现金手动覆盖记录（manual_market_value，issue #88）

    权限：仅admin
    """
    from app.services.position_service import list_manual_cash_overrides

    items = list_manual_cash_overrides(
        db,
        portfolio_code,
        platform_code=platform_code,
        start_date=start_date,
        end_date=end_date,
    )
    return {"items": items, "total": len(items)}


@router.delete("/portfolio/{portfolio_code}/cash-position")
def delete_cash_override(
    portfolio_code: str,
    platform_code: str,
    update_date: date,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_admin),
):
    """
    删除（撤销）现金更新记录（issue #88 / #976）

    删除后该日该平台可用现金回退到更新前值；撤销 = 硬删除 + 审计，不可恢复。
    已写入快照的更新日（update_date <= 最新快照日）拒绝 SNAPSHOT_DEPENDENCY（422），
    须先在快照管理删除该日及之后的快照。

    权限：仅admin
    """
    from app.services.position_service import delete_manual_cash_override

    result = delete_manual_cash_override(
        db,
        portfolio_code=portfolio_code,
        platform_code=platform_code,
        value_date=update_date,
    )
    db.commit()

    return {
        "success": True,
        "message": f"已删除 {portfolio_code}/{platform_code} 在 {update_date} 的现金更新记录",
        "portfolio_code": result["portfolio_code"],
        "platform_code": result["platform_code"],
        "update_date": result["value_date"].isoformat(),
        "deleted_value": result["deleted_value"],
        "requires_snapshot_regen": result["requires_snapshot_regen"],
    }
