"""
产品管理服务

confirm_days 计算（单一实现）与产品 CRUD，从路由层提取供 REST 与 CLI 共用。
service 层只抛领域异常，不 commit。
"""
import logging
from typing import Optional, Tuple

from sqlalchemy import and_, func, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants.asset_dimensions import RULE_DIMENSIONS, RULE_REQUIRED
from app.constants.audit_actions import ACTION_DELETE, ACTION_UPDATE, RESOURCE_PRODUCT
from app.models.asset_classification import (
    AssetClassification,
    AssetClassDimensionRule,
    AssetDimensionApplicability,
)
from app.models.base import Base
from app.models.manual_market_value import ManualMarketValue
from app.models.portfolio_position import PortfolioPosition
from app.models.price_record import PriceRecord
from app.models.product import Product
from app.models.share_change_event import ShareChangeEvent
from app.models.trade import Trade
from app.services.audit_service import record_audit
from app.services.exceptions import BusinessError, NotFoundError
from app.services.null_guard import reject_explicit_nulls
from app.utils.product_code import HK_MUTUAL_MARKET, display_code

logger = logging.getLogger(__name__)

# issue #232：product_type 合法枚举（create/update 共用校验）；
# market 枚举仅 update 守卫使用（create 不校验 market）
VALID_PRODUCT_TYPES = ("ETF", "OEF", "LOF", "CASH", "IN_TRANSIT")
VALID_MARKETS = ("CN_EXCHANGE", "CN_OTC", "HK_MUTUAL")
# 系统虚拟产品（部署期种子），product_type/market 为系统语义，禁止纠错修改
SYSTEM_PRODUCT_CODES = ("CASH", "IN_TRANSIT_BUY", "IN_TRANSIT_SELL", "IN_TRANSIT_DIVIDEND")
# issue #327：虚拟产品（不可交易）的 product_type 判定口径，产品列表默认按此排除
VIRTUAL_PRODUCT_TYPES = ("CASH", "IN_TRANSIT")

# 维度字段 → 字典 dimension（issue #128）
DIMENSION_FIELDS = ("asset_class_code", "region_code", "style_code", "size_code", "segment_code")
_DIMENSION_OF_FIELD = {
    "asset_class_code": "asset_class",
    "region_code": "region",
    "style_code": "style",
    "size_code": "size",
    "segment_code": "segment",
}
_FIELD_OF_DIMENSION = {v: k for k, v in _DIMENSION_OF_FIELD.items()}
# 规则化维度（asset_class 自身不参与规则校验）
_RULE_FIELD_OF_DIMENSION = {
    dimension: _FIELD_OF_DIMENSION[dimension] for dimension in RULE_DIMENSIONS
}
# create 路径 confirm_days 哨兵（#231/#236/#241）：区分「未传（推导）」与「显式
# null（拒绝）」——pydantic 默认值使两者在解析后不可分辨，router 仅显式传入时下发
UNSET_CONFIRM_DAYS = object()


def validate_dimension_tags(
    db: Session, dims: dict, *, changed_fields: Optional[set] = None,
) -> None:
    """校验五维度标签（create 传入值 / update 合并值），四层叠加、只收紧不放松：

    1. 每个非 NULL code 必须存在于维度字典且 dimension 匹配字段；
    2. is_active 软失效（#135）：create（changed_fields=None）所有非 NULL 值须
       active；update 仅校验 changed_fields 中实际变化字段的新值——存量引用的
       停用值不阻断对其他字段的编辑；
    3. 维度级规则（#135 矩阵落库，读 asset_class_dimension_rule）：required 缺失
       / forbidden（无规则行）有值 → 422；asset_class 为 NULL（虚拟产品）时其余
       维度必须全 NULL；大类无规则行 = 现金型全 forbidden（新建大类默认态）；
    4. 值级适用校验（#135，读 asset_dimension_applicability）：非 asset_class
       维度值必须关联产品的 asset_class，details 带 applicable_asset_classes。
    非法组合抛 INVALID_DIMENSION_TAGS（422）。
    """
    # 1+2. 存在性 / dimension 匹配 / active
    for field in DIMENSION_FIELDS:
        code = dims.get(field)
        if code is None:
            continue
        ac = db.query(AssetClassification).filter(AssetClassification.code == code).first()
        if not ac or ac.dimension != _DIMENSION_OF_FIELD[field]:
            raise BusinessError(
                "INVALID_DIMENSION_TAGS",
                f"维度值 {code} 不存在或不属于 {_DIMENSION_OF_FIELD[field]} 维度",
                details={"field": field, "code": code},
            )
        if not ac.is_active and (changed_fields is None or field in changed_fields):
            raise BusinessError(
                "INVALID_DIMENSION_TAGS",
                f"维度值 {code} 已停用",
                details={"field": field, "code": code},
            )

    asset = dims.get("asset_class_code")
    if asset is None:
        extra = [f for f in DIMENSION_FIELDS if f != "asset_class_code" and dims.get(f)]
        if extra:
            raise BusinessError(
                "INVALID_DIMENSION_TAGS",
                "未指定 asset_class 时其余维度必须为空",
                details={"fields": extra},
            )
        return

    # 3. 维度级规则（矩阵落库，DB 为运行期事实来源；无规则行的大类 = 现金型全 forbidden）
    rule_rows = db.query(AssetClassDimensionRule).filter(
        AssetClassDimensionRule.asset_class_code == asset
    ).all()
    rules = {row.dimension: row.rule for row in rule_rows}
    missing = [
        field for dimension, field in _RULE_FIELD_OF_DIMENSION.items()
        if rules.get(dimension) == RULE_REQUIRED and not dims.get(field)
    ]
    if missing:
        raise BusinessError(
            "INVALID_DIMENSION_TAGS",
            f"{asset} 缺少必填维度：{', '.join(missing)}",
            details={"asset_class_code": asset, "missing": missing},
        )
    present = [
        field for dimension, field in _RULE_FIELD_OF_DIMENSION.items()
        if rules.get(dimension) is None and dims.get(field)
    ]
    if present:
        raise BusinessError(
            "INVALID_DIMENSION_TAGS",
            f"{asset} 不允许维度：{', '.join(present)}",
            details={"asset_class_code": asset, "forbidden": present},
        )

    # 4. 值级适用校验：所选维度值必须关联该产品的 asset_class
    allowed = {
        row.dimension_value_code
        for row in db.query(AssetDimensionApplicability).filter(
            AssetDimensionApplicability.asset_class_code == asset
        )
    }
    for field in DIMENSION_FIELDS:
        if field == "asset_class_code":
            continue
        code = dims.get(field)
        if code and code not in allowed:
            applicable = [
                row.asset_class_code
                for row in db.query(AssetDimensionApplicability).filter(
                    AssetDimensionApplicability.dimension_value_code == code
                )
            ]
            raise BusinessError(
                "INVALID_DIMENSION_TAGS",
                f"维度值 {code} 不适用于 {asset}",
                details={
                    "field": field, "code": code,
                    "applicable_asset_classes": applicable,
                },
            )


def batch_update_product_tags(db: Session, *, products: list, tags: dict) -> dict:
    if not products or len(products) > 50:
        raise BusinessError("INVALID_PARAM", "请选择 1 至 50 只产品")
    if not tags or set(tags) - set(DIMENSION_FIELDS):
        raise BusinessError("INVALID_PARAM", "请仅提交需要修改的分类字段")

    keys = []
    for code, market in products:
        if not code or not code.strip() or not market or not market.strip():
            raise BusinessError("INVALID_PARAM", "每只产品必须指定代码和市场")
        keys.append((code, market))
    if len(set(keys)) != len(keys):
        raise BusinessError("INVALID_PARAM", "产品清单不能重复")

    rows = db.query(Product).filter(
        tuple_(Product.code, Product.market).in_(keys)
    ).order_by(Product.code, Product.market).with_for_update().all()
    by_key = {(p.code, p.market): p for p in rows}
    changes = []
    for code, market in keys:
        product = by_key.get((code, market))
        if product is None:
            raise BusinessError("INVALID_PARAM", f"产品 {code}({market}) 不存在")
        if product.product_type in VIRTUAL_PRODUCT_TYPES:
            raise BusinessError("INVALID_PARAM", f"系统虚拟产品 {code}({market}) 不支持批量修改分类")
        merged = {field: tags.get(field, getattr(product, field)) for field in DIMENSION_FIELDS}
        changed = {field for field in tags if tags[field] != getattr(product, field)}
        try:
            validate_dimension_tags(db, merged, changed_fields=changed)
        except BusinessError as exc:
            raise BusinessError(
                exc.code,
                f"产品 {code}({market})：{exc.message}",
                http_status=exc.http_status,
                details={**(exc.details or {}), "product_code": code, "market": market},
            ) from exc
        if changed:
            changes.append((product, {field: getattr(product, field) for field in changed},
                            {field: merged[field] for field in changed}))

    for product, old_value, new_value in changes:
        for field, value in new_value.items():
            setattr(product, field, value)
        record_audit(
            db,
            action=ACTION_UPDATE,
            resource_type=RESOURCE_PRODUCT,
            resource_id=f"{product.code}({product.market})",
            resource_name=product.name,
            old_value=old_value,
            new_value=new_value,
        )
    return {
        "updated_count": len(changes),
        "unchanged_count": len(keys) - len(changes),
        "message": f"已修改 {len(changes)} 只产品分类，{len(keys) - len(changes)} 只未变化",
    }


def bump_summary_version(db: Session) -> None:
    """推进产品列表收益摘要的共享缓存版本（#1077）。

    产品写入口（create/update/delete，含市场迁移复制行情与 product_type 切换）在
    成功 return 前调用；只在当前事务执行版本 UPDATE/兜底 INSERT，不 commit——提交权
    仍在 router/调用方，保证版本推进与产品写入原子落盘。局部 import 避免服务环依赖。
    """
    from app.services.read_model_version_service import bump_version

    bump_version(db)


def get_product_page(db: Session, query, *, page: int, page_size: int,
                     include_metrics: bool, sort: str, return_period: str):
    from app.services.market_data_service import get_product_market_summaries
    from app.services.product_summary_cache import get_cached_product_summaries

    summaries = {}
    if sort == "created":
        items = query.order_by(
            Product.created_at.desc(), Product.code.asc(), Product.market.asc()
        ).offset((page - 1) * page_size).limit(page_size).all()
        if include_metrics:
            summaries = get_product_market_summaries(db, items)
    else:
        items = query.all()
        # #1077：收益排序的全量聚合摘要经 service 层结果缓存包装（开关关闭时完全旁路，
        # 直调聚合函数）；排序/分页/L247 返回逻辑保持不变。
        summaries = get_cached_product_summaries(db, items)

        def sort_key(product):
            value = summaries[(product.code, product.market)]["interval_returns"][return_period]
            return (value is None, 0 if value is None else (-value if sort == "return_desc" else value),
                    product.code, product.market)

        items.sort(key=sort_key)
        items = items[(page - 1) * page_size:page * page_size]
    return items, summaries if include_metrics else {}


def calculate_confirm_days(market: Optional[str], is_qdii: bool) -> int:
    """确认天数默认值推导器（缺省路径单一实现，issue #228）：
    - CN_EXCHANGE: 0（场内当天）
    - CN_OTC 且非 QDII: 1（T+1）
    - CN_OTC 且 QDII: 2（T+2）
    - 其他: 1

    调用点：create_product 创建时**未显式传** confirm_days 的缺省推导
    （#231/#236/#241 起显式传入优先，不经此函数）；update_product 仅在 market
    **实际变化**且未显式传 confirm_days 时重推导（issue #232 唯一例外——
    场内 0 天残留到场外会造成当日确认的资金语义错误）。
    confirm_days / is_qdii 自身的更新始终纯显式（不传不改）。
    """
    if market == "CN_EXCHANGE":
        return 0
    if market == "CN_OTC":
        return 2 if is_qdii else 1
    return 1


def resolve_product_market(
    db: Session, product_code: str, market: Optional[str] = None
) -> tuple:
    """解析产品市场（issue #83，单一实现，供 trade/product 各入口复用）：
    - market 非空：原样返回 (product_code, market)
    - 省略且该 code 仅存在一个市场：自动补全
    - 省略且存在多个市场（LOF 一码多市场）：抛 MARKET_AMBIGUOUS（422）
    - code 不存在：抛 PRODUCT_NOT_FOUND（404）
    """
    if market:
        return product_code, market
    markets = sorted(
        row[0] or ""
        for row in db.query(Product.market).filter(Product.code == product_code).all()
    )
    if not markets:
        raise NotFoundError(
            "PRODUCT_NOT_FOUND",
            f"产品 {product_code} 不存在",
            details={"product_code": product_code},
        )
    if len(markets) > 1:
        raise BusinessError(
            "MARKET_AMBIGUOUS",
            f"产品 {product_code} 存在多个市场，请指定 market",
            details={"product_code": product_code, "available_markets": markets},
        )
    return product_code, markets[0]


def build_product_label_maps(db: Session, pairs: set) -> Tuple[dict, dict]:
    """读侧派生公共助手（#175/#342 名称，#705 显示码）：一次查询建两张
    `(code, market)` 键的映射，返回 `(name_map, display_map)`（防 N+1）。

    两个消费方（trades / share-change-events 列表）都要同键的名称与显示码，故合并成
    单次往返——分成两个 helper 会对同一批键查两遍产品表（#705 评审）。pairs 为
    {(product_code, market)}；LOF 一码多市场查出的冗余行按 pairs 过滤。显示码口径
    单点见 app.utils.product_code.display_code。
    """
    if not pairs:
        return {}, {}
    codes = {c for c, _ in pairs if c}
    name_map: dict = {}
    display_map: dict = {}
    for p in (
        db.query(Product.code, Product.market, Product.name, Product.hk_sale_code)
        .filter(Product.code.in_(codes))
        .all()
    ):
        if (p.code, p.market) not in pairs:
            continue
        name_map[(p.code, p.market)] = p.name
        display_map[(p.code, p.market)] = display_code(p.code, p.market, p.hk_sale_code)
    return name_map, display_map


def validate_product_type(product_type: str) -> None:
    """issue #232：product_type 枚举校验（create/update 共用）。非法值抛 INVALID_PRODUCT_TYPE（422）。"""
    if product_type not in VALID_PRODUCT_TYPES:
        raise BusinessError(
            "INVALID_PRODUCT_TYPE",
            f"非法产品类型：{product_type}",
            details={"valid": list(VALID_PRODUCT_TYPES)},
        )


def validate_nav_lag_days(market: Optional[str], nav_lag_days: Optional[int]) -> None:
    """issue #235/#240：nav_lag_days 业务校验（create/update 共用，单一实现）。

    约束全部收在服务层（#240 跟进 #5 决策）：schema 层不设 Field(ge=0)，
    同一业务规则只产生一种 422 形状——BusinessError（detail.error=
    INVALID_NAV_LAG_DAYS），依赖错误码的消费方（CLI hints、前端）可统一识别；
    此前 schema ge=0 拦截负值返回 pydantic 列表形状 422（无 error 码），
    与场内规则的两形状并存。类型错误（如字符串）仍由 pydantic 在请求解析层拒绝。

    - 必须 >= 0：负值会被快照取价侧 `_snapshot_nav_date_and_rule` 静默钳制为 0（见 #235）；
    - 场内基金（CN_EXCHANGE，ETF/上市 LOF）当日取价、无滞后：必须是 0。此规则跨字段，
      依赖 market + nav_lag_days 合并终态（create 用传入值，update 用合并后终态）。
    非法值抛 INVALID_NAV_LAG_DAYS（422）。"nav_lag_days: null" 对 NOT NULL 列语义为清除，
    一并拒绝。
    """
    if nav_lag_days is None:
        raise BusinessError(
            "INVALID_NAV_LAG_DAYS",
            "nav_lag_days 不能为 null",
            details={"nav_lag_days": nav_lag_days},
        )
    if nav_lag_days < 0:
        raise BusinessError(
            "INVALID_NAV_LAG_DAYS",
            f"nav_lag_days 必须 >= 0，收到 {nav_lag_days}",
            details={"nav_lag_days": nav_lag_days},
        )
    if market == "CN_EXCHANGE" and nav_lag_days != 0:
        raise BusinessError(
            "INVALID_NAV_LAG_DAYS",
            f"场内基金（CN_EXCHANGE）当日取价，nav_lag_days 必须为 0，收到 {nav_lag_days}",
            details={"market": market, "nav_lag_days": nav_lag_days},
        )


def validate_confirm_days(market: Optional[str], confirm_days: Optional[int]) -> None:
    """issue #240 跟进 #6：confirm_days 业务校验（create 显式传入 / update 终态共用，单一实现）。

    校验收在服务层单一实现（统一 BusinessError 形状，INVALID_CONFIRM_DAYS），
    schema 层不加 ge 约束，与 #240 跟进 #5 决策一致：
    - null 拒绝：列可空且读侧（trade_service 多处）按 `confirm_days or 0` 降级，
      存 null 会静默变当日确认（确认间隔语义静默翻转）；
    - 必须 >= 0：负值会被 `get_next_trading_day` 的 max(days, 0) 钳制为 0，
      静默变当日确认（与 #235 修复前 nav_lag_days 被静默钳制同型）；
    - 场内（CN_EXCHANGE）当天确认：必须是 0，与 calculate_confirm_days 推导一致。
    非法值抛 INVALID_CONFIRM_DAYS（422）。
    创建路径（issue #231/#236/#241）：显式传入经此校验；未传则按
    calculate_confirm_days 推导（推导值结构性合法，不经此校验）。
    """
    if confirm_days is None:
        raise BusinessError(
            "INVALID_CONFIRM_DAYS",
            "confirm_days 不能为 null",
            details={"confirm_days": confirm_days},
        )
    if confirm_days < 0:
        raise BusinessError(
            "INVALID_CONFIRM_DAYS",
            f"confirm_days 必须 >= 0，收到 {confirm_days}",
            details={"confirm_days": confirm_days},
        )
    if market == "CN_EXCHANGE" and confirm_days != 0:
        raise BusinessError(
            "INVALID_CONFIRM_DAYS",
            f"场内基金（CN_EXCHANGE）当天确认，confirm_days 必须为 0，收到 {confirm_days}",
            details={"market": market, "confirm_days": confirm_days},
        )


# issue #880：数据源合法枚举（create/update 共用校验）；tushare 不支持港互认（取数能力事实，
# market_data_service.sync_product_prices 对 tushare+HK_MUTUAL 静默 skip，故须在写入口硬拦）
VALID_DATA_SOURCES = ("tushare", "akshare")


def validate_data_source(
    market: Optional[str], product_type: str, data_source: Optional[str]
) -> None:
    """issue #880：数据源业务校验（create/update 共用单一实现，统一 INVALID_DATA_SOURCE 形状）。

    枚举 → 虚拟产品不适用 → 市场兼容（tushare 仅 CN_EXCHANGE/CN_OTC，港互认只 akshare）。
    校验收在服务层（#240 决策：schema 层不加枚举，避免同一业务规则两种 422 形状）。
    连通检测（probe_data_source）由调用方在校验通过后另行触发，不在本函数内。
    """
    if data_source not in VALID_DATA_SOURCES:
        raise BusinessError(
            "INVALID_DATA_SOURCE",
            f"非法数据源：{data_source}",
            details={"valid": list(VALID_DATA_SOURCES), "data_source": data_source},
        )
    if product_type in VIRTUAL_PRODUCT_TYPES:
        raise BusinessError(
            "INVALID_DATA_SOURCE",
            "现金/虚拟产品无数据源概念，不支持设置数据源",
            details={"product_type": product_type, "data_source": data_source},
        )
    if not market:
        # #880 L2 S5：缺市场与虚拟产品是两类不同拒绝原因，文案不得误报成「现金/虚拟」。
        # 同码同 422 形状（不造第二种形状）；净值型建档/换源必须指定 market 才能推导
        # 默认源与校验市场兼容（契约收紧，已在 PR 正文/CLI_MANUAL/业务规则披露）。
        raise BusinessError(
            "INVALID_DATA_SOURCE",
            "净值型产品必须指定市场（market），否则无法推导数据源默认与校验市场兼容",
            details={"product_type": product_type, "data_source": data_source, "reason": "market_missing"},
        )
    if data_source == "tushare" and market == "HK_MUTUAL":
        raise BusinessError(
            "INVALID_DATA_SOURCE",
            "tushare 不支持港互认基金，请选择 akshare",
            details={"market": market, "data_source": data_source},
        )


def _validate_identity_change(db: Session, product: Product, updates: dict) -> None:
    """issue #232：product_type / market 修改守卫（按值**实际变化**触发——
    前端编辑恒带 product_type，显式传原值不进门禁）。

    - 系统虚拟产品（CASH/IN_TRANSIT_*）禁止修改任一身份字段；
    - product_type 枚举校验 + 存在 pending trade/event 时拒绝（防确认口径半途翻转）；
    - market 枚举校验 + 目标 (code, market) 查重 + 零引用要求（任一 trade/event/
      position 引用即拒——历史数据在旧 market 定价语义下生成，迁移修键不修语义）。
    """
    # 守卫按「值实际变化」触发：前端编辑恒带 product_type，未变化不得进门禁
    # （否则有 pending 交易的产品仅改名也 422）
    type_change = "product_type" in updates and updates["product_type"] != product.product_type
    new_market = updates.get("market")
    market_change = new_market is not None and new_market != product.market
    if not (type_change or market_change):
        return

    if product.code in SYSTEM_PRODUCT_CODES:
        raise BusinessError(
            "SYSTEM_PRODUCT_PROTECTED",
            f"系统虚拟产品 {product.code} 禁止修改 product_type/market",
            details={"code": product.code},
        )

    if type_change:
        validate_product_type(updates["product_type"])
        pending_trades = db.query(Trade).filter(
            Trade.product_code == product.code,
            Trade.market == product.market,
            Trade.status == "pending",
        ).count()
        pending_events = db.query(ShareChangeEvent).filter(
            ShareChangeEvent.product_code == product.code,
            ShareChangeEvent.market == product.market,
            ShareChangeEvent.status == "pending",
        ).count()
        if pending_trades or pending_events:
            raise BusinessError(
                "PENDING_TRANSACTIONS_EXIST",
                f"产品 {product.code}({product.market}) 存在 pending 交易/事件，"
                "处理完成前禁止修改产品类型",
                details={"pending_trades": pending_trades, "pending_events": pending_events},
            )

    if market_change:
        if new_market not in VALID_MARKETS:
            raise BusinessError(
                "INVALID_MARKET",
                f"非法市场：{new_market}",
                details={"valid": list(VALID_MARKETS)},
            )
        exists = db.query(Product).filter(
            Product.code == product.code, Product.market == new_market
        ).first()
        if exists:
            raise BusinessError(
                "ALREADY_EXISTS",
                f"产品 {product.code}({new_market}) 已存在",
                http_status=400,
            )
        references = {
            "trades": db.query(Trade).filter(
                Trade.product_code == product.code, Trade.market == product.market
            ).count(),
            "events": db.query(ShareChangeEvent).filter(
                ShareChangeEvent.product_code == product.code,
                ShareChangeEvent.market == product.market,
            ).count(),
            "positions": db.query(PortfolioPosition).filter(
                PortfolioPosition.product_code == product.code,
                PortfolioPosition.market == product.market,
            ).count(),
        }
        if any(references.values()):
            raise BusinessError(
                "MARKET_CHANGE_REFERENCED",
                f"产品 {product.code}({product.market}) 存在交易/事件/持仓引用，"
                "禁止修改市场；请在正确市场新建产品记录并补录",
                details={"references": references},
            )


# price_record 随行迁移时逐字段搬运的列：从表模型派生，
# 排除主键/复合键列与 DB 自维护时间戳，新增列自动随行不留坑
_PRICE_RECORD_MOVE_FIELDS = tuple(
    col.name for col in PriceRecord.__table__.columns
    if col.name not in {"id", "product_code", "market", "created_at", "updated_at"}
)


def _migrate_product_market(db: Session, product: Product, new_market: str) -> None:
    """issue #232：零引用产品改 market（复合主键变更）。

    price_record 随行迁移走「删 → 改父 → 重插」：MySQL/SQLite 外键约束即时检查，
    先改父或先改子都违约，该序列跨方言安全。调用前须已通过零引用守卫。
    迁移后挂 market_change_hint 提示重新同步行情（旧行情按旧市场通道同步，可能口径不符）。
    """
    old_market = product.market
    records = db.query(PriceRecord).filter(
        PriceRecord.product_code == product.code, PriceRecord.market == old_market
    ).all()
    moved = [
        {field: getattr(record, field) for field in _PRICE_RECORD_MOVE_FIELDS}
        for record in records
    ]
    for record in records:
        db.delete(record)
    if records:
        db.flush()
    product.market = new_market
    db.flush()
    for data in moved:
        db.add(PriceRecord(product_code=product.code, market=new_market, **data))
    if moved:
        product.market_change_hint = (
            f"market {old_market}→{new_market}：{len(moved)} 条行情已随行迁移；"
            "旧行情按原市场通道同步，口径可能不符，建议 sync-history 重新回填"
        )


def create_product(
    db: Session,
    *,
    code: str,
    market: Optional[str],
    name: str,
    product_type: str,
    asset_class_code: Optional[str] = None,
    region_code: Optional[str] = None,
    style_code: Optional[str] = None,
    size_code: Optional[str] = None,
    segment_code: Optional[str] = None,
    is_qdii: bool = False,
    nav_lag_days: int = 0,
    confirm_days: Optional[int] = UNSET_CONFIRM_DAYS,  # 哨兵区分未传/显式 null
    data_source: Optional[str] = None,
    sync_history: bool = False,
) -> Product:
    """创建产品（confirm_days 显式优先、缺省推导，校验五维度适用矩阵）。不 commit。

    confirm_days（issue #231/#236/#241）：显式传入优先（含显式 null，走
    validate_confirm_days 拒绝）；未传（UNSET_CONFIRM_DAYS 哨兵）按
    market+is_qdii 经 calculate_confirm_days 推导。

    nav_lag_days（issue #228）：快照估值取价滞后交易日数，由调用方显式传入
    （场外 QDII / 互认基金传 1），不做推导。

    sync_history=True 时（issue #90）创建后立即回填历史净值；
    同步失败不回滚产品创建，结果挂在返回对象的瞬态属性 sync_result。

    港互认录入归一（#705）：market=HK_MUTUAL 时 6 位内地销售码经排名表解析为
    10 位香港基金码入 `code`、6 位码落 `hk_sale_code`；映射不可得抛
    HK_CODE_UNMAPPED（422，入库码不能靠猜）——「不可得」含查无此码、排名表上游
    不可达与 akshare 未安装三形态，后两者由 akshare_client 的 `_retry` 归一为
    AkshareAPIError 后在此收口，不漏成 500。
    """
    hk_sale_code: Optional[str] = None
    if market == HK_MUTUAL_MARKET:
        from app.services.akshare_client import AkshareAPIError, resolve_hk_code_pair

        try:
            code, hk_sale_code = resolve_hk_code_pair(code)
        except AkshareAPIError as e:
            raise BusinessError(
                "HK_CODE_UNMAPPED",
                f"代码 {code} 未能解析为香港基金代码（东财港基排名表查无此码，或排名表暂不可得）",
                details={"product_code": code, "market": market},
            ) from e
    existing = db.query(Product).filter(
        Product.code == code, Product.market == market
    ).first()
    if existing:
        raise BusinessError("ALREADY_EXISTS", f"产品 {code}({market}) 已存在", http_status=400)

    validate_product_type(product_type)
    # issue #235/#240：nav_lag_days >= 0；场内（CN_EXCHANGE）必须 0（服务层单一实现，
    # 统一 INVALID_NAV_LAG_DAYS 形状）
    validate_nav_lag_days(market or "", nav_lag_days)

    dims = {
        "asset_class_code": asset_class_code, "region_code": region_code,
        "style_code": style_code, "size_code": size_code, "segment_code": segment_code,
    }
    validate_dimension_tags(db, dims)

    # issue #231/#236/#241：confirm_days 显式优先（含显式 null，校验拒绝；market 归一
    # 与推导同口径）、缺省按 market+is_qdii 推导（推导值结构性合法 0/1/2，无需校验）
    if confirm_days is not UNSET_CONFIRM_DAYS:
        validate_confirm_days(market or "CN_OTC", confirm_days)
    else:
        confirm_days = calculate_confirm_days(market or "CN_OTC", is_qdii)
    # issue #880（h/c）：省略/显式 null 均按市场推导默认（HK→akshare 其余→tushare），
    # 使 REST/CLI「不传 data_source」真正到达推导（schema 默认已改 None，L2 Blocker 修复）。
    # 虚拟产品无数据源概念，跳过校验/探测（推导默认 tushare，不阻断既有现金/在途创建）。
    if data_source is None:
        data_source = "akshare" if (market or "") == "HK_MUTUAL" else "tushare"
    if product_type not in VIRTUAL_PRODUCT_TYPES:
        validate_data_source(market or "", product_type, data_source)
        from app.services.data_source_probe import probe_data_source

        probe_data_source(db, code, market or "", data_source)
    product = Product(
        code=code,
        market=market or "",
        name=name,
        product_type=product_type,
        hk_sale_code=hk_sale_code,
        confirm_days=confirm_days,
        nav_lag_days=nav_lag_days,
        is_qdii=is_qdii,
        data_source=data_source,
        **dims,
    )
    db.add(product)

    if sync_history:
        from datetime import date as _date
        from app.services.market_data_service import sync_price_data

        db.flush()
        try:
            result = sync_price_data(db, code, product.market, None, _date.today())
            product.sync_result = {
                "success": bool(result.get("success")),
                "message": result.get("message"),
                "synced_count": result.get("synced_count"),
            }
        except Exception as e:  # 同步失败不阻断创建，用户可事后 sync-history 补回填
            product.sync_result = {"success": False, "message": str(e), "synced_count": 0}

    # #1077：产品集合/口径可能变化，成功路径统一推进摘要缓存版本（与本事务同提交）。
    bump_summary_version(db)
    return product


def update_product(
    db: Session,
    *,
    code: str,
    market: str,
    updates: dict,
) -> Product:
    """更新产品信息（仅更新显式传入字段）。不 commit。

    confirm_days / nav_lag_days 为显式更新（不传不改，issue #228），唯一例外：
    market 实际变化且未显式传 confirm_days 时按创建规则重推导（issue #232，
    见 calculate_confirm_days）。
    """
    product = db.query(Product).filter(
        Product.code == code, Product.market == market
    ).first()
    if not product:
        raise NotFoundError("NOT_FOUND", f"产品 {code}({market}) 不存在")

    # issue #232：身份字段（product_type/market）守卫——枚举/系统产品/pending/零引用。
    # 先于 #573 的显式 null 收口：本守卫只在值**实际变化**时进门禁，且自身会先拒非法值，
    # 收口若排在它前面会抢占 SYSTEM_PRODUCT_PROTECTED / PENDING_TRANSACTIONS_EXIST /
    # INVALID_PRODUCT_TYPE 等更可诊断的专用码（同体实测：系统产品 {"name": null,
    # "product_type": "ETF"} 收口前置时返回 INVALID_PARAM，后置时回到
    # SYSTEM_PRODUCT_PROTECTED）。两类错误都在写库前，不影响「拒绝即零写入」。
    if "product_type" in updates or "market" in updates:
        _validate_identity_change(db, product, updates)

    # issue #573：显式 null 收口（仍在维度/取价/确认天数校验与全部写操作之前，
    # 拒绝即零写入）——is_qdii/name 落 NULL 会让 ProductResponse 校验 500
    # 且此后该行 GET 恒 500；market 显式 null 此前是静默 no-op（调用方以为腾空/重置），
    # 一并拒绝。五个维度标签 null = 清标签（合并终态仍交 validate_dimension_tags）；
    # product_type/confirm_days/nav_lag_days 由各自专用校验器收口（保留专用错误码）。
    reject_explicit_nulls(
        updates,
        allow={
            "product_type", "confirm_days", "nav_lag_days",
            "asset_class_code", "region_code", "style_code",
            "size_code", "segment_code",
        },
    )

    # issue #856：虚拟产品（CASH/IN_TRANSIT）禁止停用——其份额只由业务流程生成、
    # 不走 create_trade，停用标记会造成「已停用却仍在记账」误读。null 收口之后、
    # 写库之前拒绝（is_active=null 已由上一步收口为 INVALID_PARAM）。
    if updates.get("is_active") is False and product.product_type in VIRTUAL_PRODUCT_TYPES:
        raise BusinessError(
            "SYSTEM_PRODUCT_PROTECTED",
            f"系统虚拟产品 {product.code} 禁止停用",
            details={"code": product.code},
        )

    # 维度标签按合并后结果校验适用矩阵（部分更新不允许造成非法组合）；
    # is_active 仅对实际变化的字段校验（#135：存量引用停用值不阻断其他编辑）
    if any(f in updates for f in DIMENSION_FIELDS):
        merged = {f: updates.get(f, getattr(product, f)) for f in DIMENSION_FIELDS}
        changed = {
            f for f in DIMENSION_FIELDS
            if f in updates and updates[f] != getattr(product, f)
        }
        validate_dimension_tags(db, merged, changed_fields=changed)

    updates = dict(updates)
    new_market = updates.pop("market", None)
    # issue #235/#240：nav_lag_days 业务校验——按「合并后终态」判断（market / nav_lag_days 任一
    # 变化均校验最终合法性），服务层单一实现（统一 INVALID_NAV_LAG_DAYS 形状）；跨字段规则：
    # 场内（CN_EXCHANGE）必须 0。因此在 market 迁移（pop）前用终态 market/lag 校验，避免
    # CN_OTC→CN_EXCHANGE 迁移后残留 lag>0（当日价变 T-N 的静默口径翻转）。
    effective_market = new_market if new_market is not None else str(product.market or "")
    validate_nav_lag_days(
        effective_market,
        updates.get("nav_lag_days", product.nav_lag_days),
    )
    # issue #240 跟进 #6：confirm_days 终态校验（同构，统一 INVALID_CONFIRM_DAYS 形状）。
    # 终态取值：显式传入 > market 变化且未传时按新市场重推导 > 存量值；
    # 重推导值结构性合法（0/1/2），校验为显式传入路径兜底
    market_change = new_market is not None and new_market != product.market
    if "confirm_days" in updates:
        effective_confirm_days = updates["confirm_days"]
    elif market_change:
        effective_confirm_days = calculate_confirm_days(
            new_market, updates.get("is_qdii", product.is_qdii)
        )
    else:
        effective_confirm_days = product.confirm_days
    validate_confirm_days(effective_market, effective_confirm_days)
    # issue #880（c/h + L2 F1）：仅当 data_source 显式传入且**值实际变化**时按合并终态
    # （market+product_type+data_source）校验 + 连通检测；同值重提交整体 no-op（不校验/不探/
    # 不审计/不重置），使存量 HK_MUTUAL+tushare 行改无关字段不被硬拦误伤（方案 A：不迁移不后门，
    # 真实换源到 tushare 仍被 validate_data_source 拦）。全部先于写库（含 market 迁移），拒绝即零写入。
    # 口径收窄（L2 Suggestion 1 处置）：market/product_type 单独变更（不带 data_source）
    # 不触发源组合校验——该旁路（零引用产品改 market 到 HK 落 tushare+HK 静默不同步）已知、待存量口径一并处置。
    old_data_source = product.data_source
    if "data_source" in updates and updates["data_source"] != old_data_source:
        effective_type = updates.get("product_type", product.product_type)
        validate_data_source(effective_market, effective_type, updates["data_source"])
        from app.services.data_source_probe import probe_data_source

        probe_data_source(db, code, effective_market, updates["data_source"])
    if market_change:
        # market 是复合主键：price_record 随行迁移（删→改父→重插），不走 setattr；
        # confirm_days 未显式传入时按创建时规则重推导（场内 0 天残留到场外会造成
        # 当日确认的资金语义错误，此处为 #228「纯显式」的唯一例外）
        if "confirm_days" not in updates:
            updates["confirm_days"] = effective_confirm_days
        _migrate_product_market(db, product, new_market)

    for field, value in updates.items():
        setattr(product, field, value)
    # issue #880（e/V5）：数据源实际变化 → 状态重置 + diff-only 审计。
    # data_source_status=pending（前端「待验证」）、清 sync_error；last_sync_at 保留
    # （旧源上一次成功同步的历史事实）。探测通过 ≠ 同步成功，故不设 success。
    # create 不埋审计（无旧值可比，e 项已定）；同值重提交不留痕（logging.md diff-only）。
    if "data_source" in updates and updates["data_source"] != old_data_source:
        product.data_source_status = "pending"
        product.sync_error = None
        from app.constants.audit_actions import ACTION_UPDATE, RESOURCE_PRODUCT
        from app.services.audit_service import record_audit

        record_audit(
            db,
            action=ACTION_UPDATE,
            resource_type=RESOURCE_PRODUCT,
            resource_id=f"{code}({product.market})",
            resource_name=product.name,
            old_value={"data_source": old_data_source},
            new_value={"data_source": updates["data_source"]},
        )
    # #1077：覆盖 product_type 虚拟/实体切换与市场迁移（_migrate_product_market
    # 复制 PriceRecord）等全部成功更新；版本推进与更新同事务，不改变返回值。
    bump_summary_version(db)
    return product


def _product_dependent_tables() -> list:
    """按元数据派生「有外键引用 product(code, market)」的表（#906，同构 #820）。

    返回 (表, [(本侧列, 被引用列名), …]) 列表。产品主键是复合键，判据按**整条
    约束**逐列等值过滤（与 portfolio 单列判据的差异点）；名单不手写，新增外键
    引用表自动进入删除判据，集合变化由
    `tests/unit/test_product_delete_dependents.py` 的快照断言翻红暴露。
    每表取首条指向 product 的约束（break）——「每表恰一条」前提由同守门文件
    的断言钉住（L2 r2），前提失效即翻红要求改逐约束 OR 聚合。
    """
    entries = []
    for table in Base.metadata.tables.values():
        for constraint in table.foreign_key_constraints:
            if constraint.elements and all(
                fk.column.table.name == Product.__tablename__
                for fk in constraint.elements
            ):
                pairs = [(fk.parent, fk.column.name) for fk in constraint.elements]
                entries.append((table, pairs))
                break
    return entries


def _count_product_dependents(db: Session, product: Product) -> dict:
    """返回引用本产品且**有行**的依赖表 → 计数（空 dict 即可删）。

    元数据派生只看外键；两张无 FK 产品码列显式补查（#906 SPEC §3 + L2 r5）：
    - `manual_market_value.product_code`（现金重估台账，账务事实）；
    - `share_change_event.cash_product_code`（分红现金腿业务引用，账务实体非
      纯日志，同 manual_market_value 类计入；仅统计「只经该列引用」的行，
      复合 FK 已计过的行不双计）。
    按统一删除规则计入判据，不给 CASH 特殊保护或豁免。纯日志类无 FK 产品码
    （nav_sync_detail）显式豁免，名单守门见 test_product_delete_dependents.py。
    """
    key_values = {"code": product.code, "market": product.market}
    counts: dict = {}
    for table, pairs in _product_dependent_tables():
        n = (
            db.query(func.count())
            .select_from(table)
            .filter(*[column == key_values[referred] for column, referred in pairs])
            .scalar()
        )
        if n:
            counts[table.name] = n
    n = (
        db.query(func.count())
        .select_from(ManualMarketValue)
        .filter(ManualMarketValue.product_code == product.code)
        .scalar()
    )
    if n:
        counts[ManualMarketValue.__tablename__] = n
    cash_only = (
        db.query(func.count())
        .select_from(ShareChangeEvent)
        .filter(
            ShareChangeEvent.cash_product_code == product.code,
            ~and_(
                ShareChangeEvent.product_code == product.code,
                ShareChangeEvent.market == product.market,
            ),
        )
        .scalar()
    )
    if cash_only:
        name = ShareChangeEvent.__tablename__
        counts[name] = counts.get(name, 0) + cash_only
    return counts


def delete_product(db: Session, *, code: str, market: str) -> None:
    """删除产品（#906 统一规则：任何产品未被引用才可删）。不 commit。

    系统虚拟产品（CASH/IN_TRANSIT_*）不加额外保护也不给豁免，与普通产品同一
    判据；有引用抛 `PRODUCT_HAS_DEPENDENT_DATA`（409，details.dependencies
    表名→计数），消灭 MySQL 下未捕获 IntegrityError → 500。行锁与子表 INSERT
    的 FK 共享锁互斥，消除「先计数后删除」竞态；MySQL FK RESTRICT 只作次防线
    ——应用侧 SQLite 连接未开 `PRAGMA foreign_keys`，不能把兜底交给方言行为
    （#820 同口径）。审计在 delete 的 savepoint 提交**之后**写（L2 r1）：
    IntegrityError 兜底路径回滚 savepoint 时审计尚未写入，「失败路径不落
    审计行」不依赖调用方失败后不 commit；业务外层回滚仍会丢弃审计。
    返回 None：被删 ORM 实例在调用方 commit 后读属性会 ObjectDeletedError，
    不把已删实例交给调用方（同 delete_draft_portfolio）。
    """
    product = (
        db.query(Product)
        .filter(Product.code == code, Product.market == market)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if not product:
        raise NotFoundError("NOT_FOUND", f"产品 {code}({market}) 不存在")

    dependencies = _count_product_dependents(db, product)
    if dependencies:
        raise BusinessError(
            "PRODUCT_HAS_DEPENDENT_DATA",
            "产品仍存在关联数据，无法删除",
            http_status=409,
            details={"dependencies": dependencies},
        )

    # 校验后并发插入引用的竞态兜底：savepoint 内 delete+flush，FK RESTRICT 撞出
    # IntegrityError 时只回滚 savepoint（外层事务不毒化），转同一业务码。
    # 显式 begin_nested/commit/rollback 不用 `with`：flush 失败时 SQLAlchemy 已
    # 自行回滚并关闭 nested 事务，`with` 期间 conftest 的 after_transaction_end
    # 监听器再 begin_nested() 会撞「Can't operate on closed transaction inside
    # context manager」掩盖根因（#419 同型定案，见 _auto_confirm_guarded 注释）。
    sp = db.begin_nested()
    try:
        db.delete(product)
        db.flush()
        sp.commit()
    except IntegrityError as exc:
        if db.get_nested_transaction() is sp:
            sp.rollback()
        logger.warning(
            "删除产品撞 FK 竞态: code=%s market=%s", code, market, exc_info=exc
        )
        raise BusinessError(
            "PRODUCT_HAS_DEPENDENT_DATA",
            "产品仍存在关联数据，无法删除",
            http_status=409,
        ) from exc

    record_audit(
        db,
        action=ACTION_DELETE,
        resource_type=RESOURCE_PRODUCT,
        resource_id=f"{code}({market})",
        resource_name=product.name,
        old_value={
            "code": product.code,
            "market": product.market,
            "name": product.name,
            "product_type": product.product_type,
        },
    )
    logger.info("删除产品: code=%s market=%s", code, market)
    # #1077：删除成功（含审计写入）后推进摘要缓存版本；service 仍不 commit。
    bump_summary_version(db)
