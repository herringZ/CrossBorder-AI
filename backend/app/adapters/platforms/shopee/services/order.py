"""订单服务（业务层，契约 §2.4）。

- 时间范围 ≤15 天在 ``OrderListQuery`` 前置校验。
- 买家 PII 默认脱敏（Adapter 端处理）。
- 业务层只依赖抽象接口。
"""
from __future__ import annotations

from ..adapters.base import ShopeeShopAdapter
from ..dto.common import OrderListQuery, PageQuery
from ..dto.order import OrderDetail, OrderSummary, ShipmentSummary
from ..models import PageResult, ShopAuthorizationContext


class OrderService:
    def __init__(self, adapter: ShopeeShopAdapter) -> None:
        self.adapter = adapter

    def list_orders(self, auth: ShopAuthorizationContext, q: OrderListQuery) -> PageResult[OrderSummary]:
        return self.adapter.list_orders(auth, q)

    def get_order(self, auth: ShopAuthorizationContext, order_sns: list[str], **kwargs) -> list[OrderDetail]:
        return self.adapter.get_order(auth, order_sns, **kwargs)

    def list_order_items(self, auth: ShopAuthorizationContext, order_sn: str) -> list[dict]:
        return self.adapter.list_order_items(auth, order_sn)

    def list_shipments(self, auth: ShopAuthorizationContext, q: PageQuery) -> PageResult[ShipmentSummary]:
        return self.adapter.list_shipments(auth, q)
