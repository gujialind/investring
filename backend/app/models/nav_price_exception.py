from sqlalchemy import (
    Column, String, Text, Date, DateTime, Integer, JSON, ForeignKeyConstraint,
    UniqueConstraint, func,
)
from app.models.base import Base


class NavPriceException(Base):
    """产品级非披露日取价例外（#1198）。

    键是**名义取价日** `price_date`：命中已确认例外时，快照取价沿用该日之前最近一个
    已入库净值，实际取价日由解析层算出并落在 `portfolio_position.actual_price_date`
    （仅沿用行；真实净值行留空）。
    沿用值永不写入 `price_record`（#701「缺价只有一种形态」）。
    """

    __tablename__ = "nav_price_exception"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_code = Column(String(20), nullable=False)
    market = Column(String(20), nullable=False)
    price_date = Column(Date, nullable=False)
    treatment = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False)
    # auto=自动发现候选，manual=人工直接登记（参照 dividend_method_config 的 source 分级）
    source = Column(String(10), nullable=False)
    reason = Column(Text)
    source_ref = Column(String(500))
    evidence = Column(JSON)
    created_by = Column(String(50))
    confirmed_by = Column(String(50))
    confirmed_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["product_code", "market"],
            ["product.code", "product.market"],
            name="fk_nav_price_exception_product",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "product_code", "market", "price_date",
            name="uq_nav_price_exception_key",
        ),
    )
