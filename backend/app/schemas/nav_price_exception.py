from datetime import date, datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict


class NavPriceExceptionCreate(BaseModel):
    """人工登记（`source=manual`、`status=confirmed`）。

    依据是否为空由 service 收口（`INVALID_PARAM`），不在此重复校验。
    """

    product_code: str
    market: str
    price_date: date
    reason: str
    source_ref: Optional[str] = None


class NavPriceExceptionConfirm(BaseModel):
    """确认/重新确认。`source_ref` 不传＝保留原值，显式 null 由 null_guard 拒绝。"""

    reason: str
    source_ref: Optional[str] = None


class NavPriceExceptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_code: str
    market: str
    price_date: date
    treatment: str
    status: str
    source: str
    reason: Optional[str] = None
    source_ref: Optional[str] = None
    evidence: Optional[Dict[str, Any]] = None
    created_by: Optional[str] = None
    confirmed_by: Optional[str] = None
    confirmed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PaginatedNavPriceExceptionResponse(BaseModel):
    items: List[NavPriceExceptionResponse]
    total: int
    page: int
    page_size: int
