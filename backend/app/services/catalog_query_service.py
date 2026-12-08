"""P2.6-BIZ：商品 / 订单 / 库存只读业务 Service（Web 与 MCP 共用）。

架构（ASGI 视角）：``API Router -> Schema 校验 -> CatalogQueryService -> StoreAccess
-> Adapter``。本服务**只读**，不含任何写操作（Phase 3 写能力未进入）。

- 复用既有 Adapter 抽象与 ``ProductService`` / ``OrderService`` / ``InventoryService``
  域服务，不重复造轮子；业务层无 ``if shop_type`` 分支（能力门控在 Adapter 入口）。
- 多租户 / 越权：所有查询先经 ``resolve_biz_access``（org/store/account/credential 校验），
  绑定到该店铺的 ``ShopAuthorizationContext``，商品/订单/SKU ID 无法跨店铺访问。
- PII：订单收件人地址**默认脱敏**（Adapter 端处理），本层不做明文透出；响应**不含** raw 原始块。
- 输出为 JSON 就绪的投影 dict（仅暴露声明字段），由 API 层用 Pydantic 模型二次校验。
"""
from __future__ import annotations

import time
from typing import Any

from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.dto.common import OrderListQuery, ProductListQuery
from app.adapters.platforms.shopee.dto.inventory import InventoryDTO, StockBySku
from app.adapters.platforms.shopee.dto.order import OrderDetail
from app.adapters.platforms.shopee.dto.product import ProductDetail, ProductSummary
from app.adapters.platforms.shopee.exceptions import ShopeeAdapterError
from app.adapters.platforms.shopee.models import PageResult
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.adapters.platforms.shopee.services.inventory import InventoryService
from app.adapters.platforms.shopee.services.order import OrderService
from app.adapters.platforms.shopee.services.product import ProductService
from app.security.tenant import TenantContext
from app.services.shopee_biz_access import BizResourceNotFound, resolve_biz_access

#: 订单时间窗上限（Adapter 契约 §2.4：≤15 天）。默认查询最近 15 天。
MAX_ORDER_TIME_RANGE_SECONDS = 15 * 24 * 3600

#: L3（P2.7-003）：订单 package_list **白名单投影**。
#: 平台原始 package_list dict 可能含物流面单/追踪号/收件信息等敏感字段，**禁止透传**。
#: 仅保留运营必要的白名单字段；其余一律丢弃（比脱敏更强的 fail-closed）。
_PACKAGE_TOP_KEYS = (
    "package_number",
    "logistics_status",
    "shipping_carrier",
    "package_fulfillment_status",
)
_PACKAGE_ITEM_KEYS = ("item_id", "model_id", "quantity", "item_name")


def project_package_list(packages: Any) -> list[dict[str, Any]]:
    """白名单投影 package_list：仅保留安全字段，丢弃面单/追踪/买家/收件等敏感字段。"""
    out: list[dict[str, Any]] = []
    if not isinstance(packages, (list, tuple)):
        return out
    for pkg in packages:
        if not isinstance(pkg, dict):
            continue
        projected: dict[str, Any] = {
            k: pkg.get(k) for k in _PACKAGE_TOP_KEYS if k in pkg
        }
        items = pkg.get("item_list")
        if isinstance(items, (list, tuple)):
            projected["item_list"] = [
                {k: it.get(k) for k in _PACKAGE_ITEM_KEYS if k in it}
                for it in items
                if isinstance(it, dict)
            ]
        out.append(projected)
    return out


# ---------------------------------------------------------------------------
# 序列化（仅暴露声明字段；绝不输出 token/secret/raw 原始块）
# ---------------------------------------------------------------------------
def _page_meta(page: PageResult) -> dict[str, Any]:
    raw = page.raw or {}
    return {
        "more": bool(page.more),
        "next_cursor": page.next_cursor,
        "next_offset": page.next_offset,
        "total_count": page.total_count,
        "mock": bool(raw.get("mock", False)),
    }


def serialize_product_summary(item: ProductSummary, item_name: str | None = None) -> dict[str, Any]:
    return {
        "item_id": item.item_id,
        "item_status": item.item_status,
        "item_name": item_name,
        "tag": item.tag,
        "update_time": item.update_time,
    }


def serialize_product_detail(item: ProductDetail) -> dict[str, Any]:
    return {
        "item_id": item.item_id,
        "category_id": item.category_id,
        "item_name": item.item_name,
        "item_sku": item.item_sku,
        "price_info": item.price_info,
        "image": item.image,
        "weight": item.weight,
        "dimension": item.dimension,
        "logistic_info": item.logistic_info,
        "item_status": item.item_status,
        "has_model": item.has_model,
        "stock_info_v2": item.stock_info_v2,
    }


def serialize_order_detail(item: OrderDetail) -> dict[str, Any]:
    addr = item.recipient_address
    # P2.9 L-E 纵深防御：**读路径强制脱敏**，不信任上游 ``addr.masked`` 标志。
    # 即使 Adapter 误返回明文（masked=False），只读 API/MCP 也只会暴露脱敏占位，避免明文 PII 经读路径泄漏。
    if addr is None:
        recipient_address = None
    elif getattr(addr, "masked", False):
        recipient_address = {
            "name": addr.name,
            "phone": addr.phone,
            "full_address": addr.full_address,
            "masked": True,
        }
    else:
        from app.services.pii_service import mask_address, mask_name, mask_phone

        recipient_address = {
            "name": mask_name(addr.name),
            "phone": mask_phone(addr.phone),
            "full_address": mask_address(addr.full_address),
            "masked": True,
        }
    return {
        "order_sn": item.order_sn,
        "order_status": item.order_status,
        "currency": item.currency,
        "total_amount": item.total_amount,
        "create_time": item.create_time,
        "update_time": item.update_time,
        "item_list": [
            {
                "item_id": it.item_id,
                "item_name": it.item_name,
                "model_id": it.model_id,
                "model_sku": it.model_sku,
                "quantity_purchased": it.quantity_purchased,
            }
            for it in item.item_list
        ],
        "package_list": project_package_list(item.package_list),
        # 默认脱敏：masked=True 且字段为占位符；未获审批不会出现明文 PII。
        "recipient_address": recipient_address,
    }


def serialize_inventory(item: InventoryDTO) -> dict[str, Any]:
    return {
        "item_id": item.item_id,
        "model_id": item.model_id,
        "item_status": item.item_status,
        "model_status": item.model_status,
        "available": item.available,
        "reserved": item.reserved,
        "stock_info_v2": item.stock_info_v2,
    }


def serialize_stock_by_sku(item: StockBySku) -> dict[str, Any]:
    return {
        "sku": item.sku,
        "item_id": item.item_id,
        "model_id": item.model_id,
        "available": item.available,
        "reserved": item.reserved,
        "item_status": item.item_status,
        "model_status": item.model_status,
    }


# ---------------------------------------------------------------------------
# 业务 Service
# ---------------------------------------------------------------------------
class CatalogQueryService:
    """只读业务查询服务（商品 / 订单 / 库存）。"""

    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        client,
        registry: CapabilityRegistry | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.client = client
        self.registry = registry or CapabilityRegistry()

    # --- 内部：解析访问上下文 ---
    def _access(self, store_id: int):
        return resolve_biz_access(
            self.session,
            self.context,
            store_id,
            client=self.client,
            registry=self.registry,
        )

    # ------------------------------------------------------------------
    # 商品
    # ------------------------------------------------------------------
    def list_products(
        self,
        store_id: int,
        *,
        offset: int = 0,
        page_size: int = 20,
        item_status: list[str] | None = None,
        item_id: int | None = None,
        keyword: str | None = None,
    ) -> dict[str, Any]:
        access = self._access(store_id)
        service = ProductService(access.adapter)
        query = ProductListQuery(
            offset=offset,
            page_size=page_size,
            item_status=list(item_status or ["NORMAL"]),
        )
        page = service.list_products(access.auth, query)

        items = list(page.items)
        if item_id is not None:
            items = [s for s in items if s.item_id == item_id]

        names: dict[int, str | None] = {}
        if keyword:
            kw = keyword.strip().lower()
            # 名称过滤：对当前页 item_ids 做一次批量详情补全（Shopee get_item_list 无名称检索）。
            ids = [s.item_id for s in items if s.item_id is not None]
            if ids:
                try:
                    details = service.get_product(access.auth, ids)
                    names = {d.item_id: d.item_name for d in details}
                except ShopeeAdapterError:
                    names = {}

            def _match(s: ProductSummary) -> bool:
                name = (names.get(s.item_id) or "").lower()
                return kw in str(s.item_id).lower() or kw in name

            items = [s for s in items if _match(s)]

        return {
            "items": [serialize_product_summary(s, names.get(s.item_id)) for s in items],
            "page": _page_meta(page),
        }

    def get_product(self, store_id: int, product_id: int) -> dict[str, Any]:
        access = self._access(store_id)
        details = ProductService(access.adapter).get_product(access.auth, [product_id])
        match = next((d for d in details if d.item_id == product_id), None)
        if match is None:
            # 仅容忍「平台未回填 item_id 且仅有单条」的极端情况；否则视为不存在（防越权/串店）。
            if len(details) == 1 and details[0].item_id is None:
                match = details[0]
            else:
                raise BizResourceNotFound("商品不存在")
        return serialize_product_detail(match)

    # ------------------------------------------------------------------
    # 订单
    # ------------------------------------------------------------------
    def list_orders(
        self,
        store_id: int,
        *,
        time_range_field: str = "create_time",
        time_from: int | None = None,
        time_to: int | None = None,
        page_size: int = 20,
        cursor: str | None = None,
        order_status: str | None = None,
    ) -> dict[str, Any]:
        now = int(time.time())
        resolved_time_to = int(time_to) if time_to is not None else now
        resolved_time_from = (
            int(time_from)
            if time_from is not None
            else resolved_time_to - MAX_ORDER_TIME_RANGE_SECONDS
        )
        # 时间窗 ≤15 天由 OrderListQuery 前置校验（超限抛 ValidationError -> 422）。
        query = OrderListQuery(
            time_range_field=time_range_field,
            time_from=resolved_time_from,
            time_to=resolved_time_to,
            page_size=page_size,
            cursor=cursor,
            order_status=order_status,
        )
        access = self._access(store_id)
        page = OrderService(access.adapter).list_orders(access.auth, query)
        return {
            "items": [
                {"order_sn": o.order_sn, "order_status": o.order_status} for o in page.items
            ],
            "page": _page_meta(page),
        }

    def get_order(self, store_id: int, order_id: str) -> dict[str, Any]:
        access = self._access(store_id)
        details = OrderService(access.adapter).get_order(access.auth, [order_id])
        match = next((d for d in details if d.order_sn == order_id), None)
        if match is None:
            # 仅容忍「平台未回填 order_sn 且仅有单条」的极端情况；否则视为不存在。
            if len(details) == 1 and not details[0].order_sn:
                match = details[0]
            else:
                raise BizResourceNotFound("订单不存在")
        return serialize_order_detail(match)

    # ------------------------------------------------------------------
    # 库存
    # ------------------------------------------------------------------
    def list_inventory(
        self,
        store_id: int,
        *,
        offset: int = 0,
        page_size: int = 20,
        item_status: list[str] | None = None,
    ) -> dict[str, Any]:
        """库存列表（派生：先分页取商品 item_id，再批量查库存）。"""
        access = self._access(store_id)
        product_service = ProductService(access.adapter)
        query = ProductListQuery(
            offset=offset,
            page_size=page_size,
            item_status=list(item_status or ["NORMAL"]),
        )
        page = product_service.list_products(access.auth, query)
        item_ids = [s.item_id for s in page.items if s.item_id is not None]
        inventories = (
            InventoryService(access.adapter).list_inventory(access.auth, item_ids)
            if item_ids
            else []
        )
        return {
            "items": [serialize_inventory(i) for i in inventories],
            "page": _page_meta(page),
        }

    def get_inventory(
        self, store_id: int, item_id: int, model_id: int | None = None
    ) -> dict[str, Any]:
        access = self._access(store_id)
        inventory = InventoryService(access.adapter).get_inventory(
            access.auth, item_id, model_id
        )
        return serialize_inventory(inventory)

    def get_inventory_by_sku(self, store_id: int, sku: str) -> dict[str, Any]:
        access = self._access(store_id)
        stock = InventoryService(access.adapter).get_stock_by_sku(access.auth, sku)
        return serialize_stock_by_sku(stock)


__all__ = ["CatalogQueryService"]
