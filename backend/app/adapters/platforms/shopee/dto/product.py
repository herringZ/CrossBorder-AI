"""商品 DTO（契约 §6.2，字段来自 614/612/613/618/1981）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProductSummary:
    item_id: int
    item_status: str | None = None
    tag: dict | None = None
    update_time: int | None = None


@dataclass
class ProductDetail:
    item_id: int
    category_id: int | None = None
    item_name: str | None = None
    item_sku: str | None = None
    price_info: list[dict] = field(default_factory=list)
    image: dict | None = None
    weight: str | None = None
    dimension: dict | None = None
    logistic_info: list[dict] = field(default_factory=list)
    item_status: str | None = None
    has_model: bool | None = None
    stock_info_v2: dict | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProductExtra:
    item_id: int
    sale: int | None = None
    views: int | None = None
    likes: int | None = None
    rating_star: float | None = None
    comment_count: int | None = None


@dataclass
class ProductModel:
    model_id: int | None = None
    model_sku: str | None = None
    model_status: str | None = None
    price_info: list[dict] = field(default_factory=list)
    stock_info_v2: dict | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProductModels:
    tier_variation: list[dict] = field(default_factory=list)
    model: list[ProductModel] = field(default_factory=list)


@dataclass
class VariationTree:
    standardise_variation_list: list[dict] = field(default_factory=list)


@dataclass
class StockInfo:
    """stock_info_v2 摘要（612/618，派生能力 STOCK_QUERY）。"""

    total_reserved_stock: int | None = None
    total_available_stock: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)
