"""DTO 包（契约 §6.1/§6.2）。

DTO 字段**严格来自官方文档已见字段**，未列字段不臆造。所有 DTO **不含 token /
secret 明文**；订单 DTO 的买家 PII 默认脱敏（见 dto/order.py）。
"""
from __future__ import annotations

from .common import (
    PageQuery,
    ProductListQuery,
    OrderListQuery,
    PriceEntry,
    StockEntry,
)
from .product import (
    ProductSummary,
    ProductDetail,
    ProductExtra,
    ProductModel,
    ProductModels,
    VariationTree,
    StockInfo,
)
from .order import OrderSummary, OrderDetail, OrderItem, RecipientAddress, ShipmentSummary
from .inventory import InventoryDTO, StockBySku

__all__ = [
    "PageQuery",
    "ProductListQuery",
    "OrderListQuery",
    "PriceEntry",
    "StockEntry",
    "ProductSummary",
    "ProductDetail",
    "ProductExtra",
    "ProductModel",
    "ProductModels",
    "VariationTree",
    "StockInfo",
    "OrderSummary",
    "OrderDetail",
    "OrderItem",
    "RecipientAddress",
    "ShipmentSummary",
    "InventoryDTO",
    "StockBySku",
]
