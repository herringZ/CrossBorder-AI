"""库存服务（业务层，契约 §2.4）。

统一库存 DTO，保留平台原始 item_id/model_id/status。业务层只依赖抽象接口。
"""
from __future__ import annotations

from ..adapters.base import ShopeeShopAdapter
from ..dto.inventory import InventoryDTO, StockBySku
from ..models import ShopAuthorizationContext


class InventoryService:
    def __init__(self, adapter: ShopeeShopAdapter) -> None:
        self.adapter = adapter

    def get_inventory(self, auth: ShopAuthorizationContext, item_id: int, model_id: int | None = None) -> InventoryDTO:
        return self.adapter.get_inventory(auth, item_id, model_id)

    def list_inventory(self, auth: ShopAuthorizationContext, item_ids: list[int]) -> list[InventoryDTO]:
        return self.adapter.list_inventory(auth, item_ids)

    def get_stock_by_sku(self, auth: ShopAuthorizationContext, sku: str) -> StockBySku:
        return self.adapter.get_stock_by_sku(auth, sku)
