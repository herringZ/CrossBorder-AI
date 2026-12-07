"""P2.6-BIZ REST API 响应 Schema（Pydantic v2）。

仅暴露声明字段的稳定投影；响应中**不含** raw 原始块、token/secret、未脱敏 PII。
这些模型用于 FastAPI ``response_model`` 响应校验与 OpenAPI 文档。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class PageMeta(BaseModel):
    """统一分页元信息（保留平台原始分页语义）。"""

    model_config = ConfigDict(extra="ignore")

    more: bool = False
    next_cursor: str | None = None
    next_offset: int | None = None
    total_count: int | None = None
    mock: bool = False


class ProductSummaryOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: int
    item_status: str | None = None
    item_name: str | None = None
    tag: dict[str, Any] | None = None
    update_time: int | None = None


class ProductListOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[ProductSummaryOut]
    page: PageMeta


class ProductDetailOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: int
    category_id: int | None = None
    item_name: str | None = None
    item_sku: str | None = None
    price_info: list[dict[str, Any]] = []
    image: dict[str, Any] | None = None
    weight: str | None = None
    dimension: dict[str, Any] | None = None
    logistic_info: list[dict[str, Any]] = []
    item_status: str | None = None
    has_model: bool | None = None
    stock_info_v2: dict[str, Any] | None = None


class OrderSummaryOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_sn: str
    order_status: str | None = None


class OrderListOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[OrderSummaryOut]
    page: PageMeta


class OrderItemOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: int | None = None
    item_name: str | None = None
    model_id: int | None = None
    model_sku: str | None = None
    quantity_purchased: int | None = None


class RecipientAddressOut(BaseModel):
    """收件人地址（默认脱敏；masked=True 时字段为占位符）。"""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    phone: str | None = None
    full_address: str | None = None
    masked: bool = True


class OrderDetailOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_sn: str
    order_status: str | None = None
    currency: str | None = None
    total_amount: float | None = None
    create_time: int | None = None
    update_time: int | None = None
    item_list: list[OrderItemOut] = []
    package_list: list[dict[str, Any]] = []
    recipient_address: RecipientAddressOut | None = None


class InventoryItemOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: int
    model_id: int | None = None
    item_status: str | None = None
    model_status: str | None = None
    available: int | None = None
    reserved: int | None = None
    stock_info_v2: dict[str, Any] | None = None


class InventoryListOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[InventoryItemOut]
    page: PageMeta


class StockBySkuOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sku: str
    item_id: int | None = None
    model_id: int | None = None
    available: int | None = None
    reserved: int | None = None
    item_status: str | None = None
    model_status: str | None = None


__all__ = [
    "PageMeta",
    "ProductSummaryOut",
    "ProductListOut",
    "ProductDetailOut",
    "OrderSummaryOut",
    "OrderListOut",
    "OrderItemOut",
    "RecipientAddressOut",
    "OrderDetailOut",
    "InventoryItemOut",
    "InventoryListOut",
    "StockBySkuOut",
]
