"""入参 DTO（契约 §6.1），字段严格来自官方 §C。"""
from __future__ import annotations

from dataclasses import dataclass, field

# 契约 §2.4：订单时间范围 ≤ 15 天。
MAX_ORDER_TIME_RANGE_SECONDS = 15 * 24 * 3600
# 契约 §6.1：商品 page_size ≤ 100。
MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class PageQuery:
    """通用分页入参（get_shipment_list 543）。"""

    page_size: int = 20
    cursor: str | None = None


@dataclass(frozen=True)
class ProductListQuery:
    """商品列表入参（get_item_list 614）。"""

    offset: int
    page_size: int
    item_status: list[str] = field(default_factory=lambda: ["NORMAL"])
    update_time_from: int | None = None
    update_time_to: int | None = None

    def __post_init__(self) -> None:
        if self.page_size < 1 or self.page_size > MAX_PAGE_SIZE:
            from ..exceptions import ValidationError

            raise ValidationError(f"page_size 必须在 1..{MAX_PAGE_SIZE}", api_name="product.list")


@dataclass(frozen=True)
class OrderListQuery:
    """订单列表入参（get_order_list 542）。时间窗 ≤15 天（本地前置校验）。"""

    time_range_field: str
    time_from: int
    time_to: int
    page_size: int = 20
    cursor: str | None = None
    order_status: str | None = None
    response_optional_fields: str | None = None

    def __post_init__(self) -> None:
        from ..exceptions import ValidationError

        if self.time_range_field not in ("create_time", "update_time"):
            raise ValidationError("time_range_field 必须为 create_time/update_time", api_name="order.list")
        if self.time_to < self.time_from:
            raise ValidationError("time_to 不能早于 time_from", api_name="order.list")
        if self.time_to - self.time_from > MAX_ORDER_TIME_RANGE_SECONDS:
            raise ValidationError("订单时间范围不得超过 15 天", api_name="order.list")
        if self.page_size < 1 or self.page_size > MAX_PAGE_SIZE:
            raise ValidationError(f"page_size 必须在 1..{MAX_PAGE_SIZE}", api_name="order.list")


@dataclass(frozen=True)
class PriceEntry:
    """update_price 的 price_list[] 元素（写能力本批 DISABLED）。"""

    item_id: int
    price_list: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class StockEntry:
    """update_stock 的 stock_list[] 元素（写能力本批 DISABLED）。"""

    item_id: int
    stock_list: list[dict] = field(default_factory=list)
