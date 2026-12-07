"""商品服务（业务层，契约 §2.4）。

业务层只依赖 ``ShopeeShopAdapter`` 抽象接口与 ``ShopAuthorizationContext``；
不出现任何 shop_type 条件分支（能力门控在 Adapter 入口完成）。
"""
from __future__ import annotations

from ..adapters.base import ShopeeShopAdapter
from ..dto.common import ProductListQuery
from ..dto.product import ProductDetail, ProductModels, ProductSummary
from ..models import PageResult, ShopAuthorizationContext


class ProductService:
    def __init__(self, adapter: ShopeeShopAdapter) -> None:
        self.adapter = adapter

    def list_products(self, auth: ShopAuthorizationContext, q: ProductListQuery) -> PageResult[ProductSummary]:
        return self.adapter.list_products(auth, q)

    def get_product(self, auth: ShopAuthorizationContext, item_ids: list[int]) -> list[ProductDetail]:
        return self.adapter.get_product(auth, item_ids)

    def list_product_variations(self, auth: ShopAuthorizationContext, item_id: int) -> ProductModels:
        return self.adapter.list_product_variations(auth, item_id)
