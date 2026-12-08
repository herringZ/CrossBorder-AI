"""Adapter 抽象接口与共享基类（契约 §6，ADR-0004）。

``ShopeeShopAdapter`` 为抽象接口（本批实现 product / order / inventory 只读方法）。
``BaseShopeeAdapter`` 实现统一逻辑：入口 ``require(capability)`` 门控 fail-closed，
使用 ``CredentialProvider`` + ``signer`` + ``ShopeeClient`` 完成调用与错误映射。

**Local / Cross Border 差异不复制两套实现**：单一 ``BaseShopeeAdapter``，
差异来自 ``ShopIdentity``（shop_type/region/merchant_id）与 ``CapabilityRegistry``
元数据；业务层无任何 shop_type 条件分支。
"""
from __future__ import annotations

import abc

from ..auth import CredentialProvider
from ..capabilities import CapabilitySet
from ..client import RetryPolicy, ShopeeClient, resilient_call
from ..exceptions import AuthenticationError
from ..models import (
    Capability,
    PageResult,
    ShopAuthorizationContext,
)
from ..registry import CapabilityRegistry
from ..signer import SHOP, build_signed_query
from ..token_manager import TokenManager
from ..dto.common import OrderListQuery, PageQuery, ProductListQuery
from ..dto.product import ProductDetail, ProductExtra, ProductModels, ProductSummary, StockInfo, VariationTree
from ..dto.order import OrderDetail, OrderSummary, ShipmentSummary
from ..dto.inventory import InventoryDTO, StockBySku

# 官方 API Path（来自 SHOPEE_TW_ACCESS_RESEARCH §C；写死在路径映射，非业务分支）。
PATH_SHOP_INFO = "/api/v2/shop/get_shop_info"
PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE_INFO = "/api/v2/product/get_item_base_info"
PATH_ITEM_EXTRA_INFO = "/api/v2/product/get_item_extra_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_VARIATION_TREE = "/api/v2/product/get_variations"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"
PATH_SHIPMENT_LIST = "/api/v2/order/get_shipment_list"


class ShopeeShopAdapter(abc.ABC):
    """抽象 Adapter 接口（本批只读子集）。"""

    # --- Shop ---
    @abc.abstractmethod
    def get_shop_info(self, auth: ShopAuthorizationContext) -> dict: ...

    # --- Product（契约 §2.4）---
    @abc.abstractmethod
    def list_products(self, auth: ShopAuthorizationContext, q: ProductListQuery) -> PageResult[ProductSummary]: ...

    @abc.abstractmethod
    def get_product(self, auth: ShopAuthorizationContext, item_ids: list[int]) -> list[ProductDetail]: ...

    @abc.abstractmethod
    def list_product_variations(self, auth: ShopAuthorizationContext, item_id: int) -> ProductModels: ...

    # --- Order ---
    @abc.abstractmethod
    def list_orders(self, auth: ShopAuthorizationContext, q: OrderListQuery) -> PageResult[OrderSummary]: ...

    @abc.abstractmethod
    def get_order(self, auth: ShopAuthorizationContext, order_sns: list[str], **kwargs) -> list[OrderDetail]: ...

    @abc.abstractmethod
    def list_order_items(self, auth: ShopAuthorizationContext, order_sn: str) -> list[dict]: ...

    # --- Inventory ---
    @abc.abstractmethod
    def get_inventory(self, auth: ShopAuthorizationContext, item_id: int, model_id: int | None = None) -> InventoryDTO: ...

    @abc.abstractmethod
    def list_inventory(self, auth: ShopAuthorizationContext, item_ids: list[int]) -> list[InventoryDTO]: ...

    @abc.abstractmethod
    def get_stock_by_sku(self, auth: ShopAuthorizationContext, sku: str) -> StockBySku: ...


class BaseShopeeAdapter(ShopeeShopAdapter):
    """统一实现；Local / CB 复用（无 shop_type 分支）。"""

    def __init__(
        self,
        *,
        client: ShopeeClient,
        credential_provider: CredentialProvider,
        registry: CapabilityRegistry | None = None,
        retry: RetryPolicy | None = None,
        region: str = "TW",
        token_manager: TokenManager | None = None,
    ) -> None:
        self.client = client
        self.cred = credential_provider
        self.registry = registry or CapabilityRegistry()
        self.retry = retry or RetryPolicy()
        self.region = region
        # 可选：令牌生命周期协调（默认 None -> 行为与既有完全一致，向后兼容）。
        self.token_manager = token_manager

    # --- 能力解析 & 门控 ---
    def capabilities(
        self, auth: ShopAuthorizationContext, *, pii_approved: bool = False
    ) -> CapabilitySet:
        """按 identity + 已授权 App 权限解析可执行能力（fail-closed）。

        ``pii_approved=True`` 表示调用方已取得敏感数据审批（如订单 PII），
        仅影响 ``require_pii`` 门控，不改变基础能力授予。
        """
        approvals = frozenset({Capability.ORDER_READ}) if pii_approved else frozenset()
        resolved = self.registry.resolve(
            shop_type=auth.identity.shop_type,
            region=auth.identity.region,
            granted_app_permissions=auth.granted_app_permissions,
            approvals_granted=approvals,
        )
        # 三层能力模型（契约 §2.3 / ADR-0004，L3）：
        #   ① 平台支持能力 = CapabilityRegistry 元数据（shop_type/region/verification/enabled）；
        #   ② 店铺已授权能力 = auth.granted_capabilities（店铺授权快照）∩ ①；
        #   ③ 操作级审批   = pii_approved（仅影响 require_pii，不影响基础脱敏读）。
        # L3：granted_capabilities 参与授权（fail-closed）——最终可执行能力必须同时在
        #   「注册表解析结果」与「店铺授权快照」内；不在快照内 -> 拒绝。防止仅凭 scope
        #   或 Local 支持就推断可执行；快照为空即视为未授予任何能力（fail-closed）。
        snapshot = frozenset(auth.granted_capabilities or frozenset())
        effective = resolved.granted & snapshot
        reasons = dict(resolved.unsupported_reasons)
        for cap in resolved.granted - effective:
            reasons[cap] = "not_in_shop_granted_capabilities"
        appr = frozenset(resolved.approvals & effective)
        return CapabilitySet(granted=effective, approvals=appr, unsupported_reasons=reasons)

    def require(self, auth: ShopAuthorizationContext, cap: Capability) -> None:
        self.capabilities(auth).require(cap)

    # --- 签名请求 ---
    def _signed_params(
        self, auth: ShopAuthorizationContext, api_path: str, extra: dict | None = None
    ) -> dict:
        """构造签名 query 参数（内部解引用 token + partner_key，明文不外传）。"""
        app = self.cred.app_credentials()
        token = self.cred.resolve_access_token(auth.token_ref)
        query = build_signed_query(
            SHOP,
            partner_id=app.partner_id,
            partner_key=app.partner_key,
            path=api_path,
            access_token=token.access_token,
            shop_id=auth.identity.shop_id,
            extra=extra or {},
        )
        # 返回参数 dict 供 MockClient 记录；真实 HTTP 时用 query 拼 URL。
        # 注意：access_token 在此 dict 中仅用于构造真实请求，不会进入任何 DTO/日志/响应。
        params = dict(extra or {})
        params["_query"] = query
        return params

    def _call(
        self,
        auth: ShopAuthorizationContext,
        api_path: str,
        *,
        api_name: str,
        extra: dict | None = None,
        idempotent: bool = True,
    ):
        """签名并调用；401 时经统一 ``TokenManager`` 刷新后**仅对幂等请求重试一次**。

        - 仅捕获 ``AuthenticationError``（token 失效/过期）触发刷新重试；**不重试其它 HTTP 错误**
          （403/404/参数/上游 5xx 等由 ``resilient_call`` 的既有策略处理，不在此无限重试）。
        - 刷新成功 + 令牌可用 + 请求幂等（GET 只读，默认 True）才重签重试一次。
        - 刷新失败 / 判定需重新授权 / 非幂等请求 -> 原样抛出（fail-closed）。
        """
        params = self._signed_params(auth, api_path, extra)
        try:
            return resilient_call(
                self.client, api_path, api_name=api_name, method="GET", params=params, retry=self.retry
            )
        except AuthenticationError:
            # Token 管理（统一，默认经 resolve_biz_access 注入；直接构造时可为 None）。
            tm = self.token_manager
            if tm is None or not idempotent:
                raise
            if not tm.try_refresh(auth.token_ref):
                raise  # 刷新失败/不可用 -> fail-closed（不再重试）
            if getattr(tm, "last_needs_reauth", False):
                raise  # 授权已失效需重新授权 -> fail-closed
            # 刷新成功：重新签名（新 token）后仅重试一次。
            params = self._signed_params(auth, api_path, extra)
            return resilient_call(
                self.client, api_path, api_name=api_name, method="GET", params=params, retry=self.retry
            )

    # --- Shop ---
    def get_shop_info(self, auth: ShopAuthorizationContext) -> dict:
        self.require(auth, Capability.PRODUCT_READ)  # SHOP_INFO 与读能力同批；用读能力门控
        resp = self._call(auth, PATH_SHOP_INFO, api_name="shop.get_shop_info")
        return resp.response

    # --- Product ---
    def list_products(self, auth, q: ProductListQuery) -> PageResult[ProductSummary]:
        self.require(auth, Capability.PRODUCT_READ)
        extra = {
            "offset": q.offset,
            "page_size": q.page_size,
            "item_status": ",".join(q.item_status),
        }
        if q.update_time_from is not None:
            extra["update_time_from"] = q.update_time_from
        if q.update_time_to is not None:
            extra["update_time_to"] = q.update_time_to
        resp = self._call(auth, PATH_ITEM_LIST, api_name="product.get_item_list", extra=extra)
        body = resp.response
        items = [ProductSummary(**self._project(s, ProductSummary)) for s in body.get("item", [])]
        return PageResult(
            items=items,
            more=bool(body.get("has_next_page")),
            next_offset=body.get("next_offset"),
            total_count=body.get("total_count"),
            raw={"mock": body.get("mock", False)},
        )

    def get_product(self, auth, item_ids: list[int]) -> list[ProductDetail]:
        self.require(auth, Capability.PRODUCT_READ)
        extra = {"item_id_list": ",".join(str(i) for i in item_ids)}
        resp = self._call(auth, PATH_ITEM_BASE_INFO, api_name="product.get_item_base_info", extra=extra)
        body = resp.response
        out: list[ProductDetail] = []
        for s in body.get("item_list", body.get("item", [])):
            d = ProductDetail(item_id=s.get("item_id"))
            for f in ("category_id", "item_name", "item_sku", "price_info", "image",
                      "weight", "dimension", "logistic_info", "item_status",
                      "has_model", "stock_info_v2"):
                if f in s:
                    setattr(d, f, s[f])
            d.raw = s
            out.append(d)
        return out

    def list_product_variations(self, auth, item_id: int) -> ProductModels:
        self.require(auth, Capability.PRODUCT_READ)
        resp = self._call(auth, PATH_MODEL_LIST, api_name="product.get_model_list", extra={"item_id": item_id})
        body = resp.response
        return ProductModels(
            tier_variation=body.get("tier_variation", []),
            model=[_model_from_dict(m) for m in body.get("model", [])],
        )

    # --- Order ---
    def list_orders(self, auth, q: OrderListQuery) -> PageResult[OrderSummary]:
        self.require(auth, Capability.ORDER_READ)
        extra = {
            "time_range_field": q.time_range_field,
            "time_from": q.time_from,
            "time_to": q.time_to,
            "page_size": q.page_size,
        }
        if q.cursor is not None:
            extra["cursor"] = q.cursor
        if q.order_status is not None:
            extra["order_status"] = q.order_status
        resp = self._call(auth, PATH_ORDER_LIST, api_name="order.get_order_list", extra=extra)
        body = resp.response
        orders = body.get("order_list", body.get("order", []))
        items = [
            OrderSummary(order_sn=o.get("order_sn", ""), order_status=o.get("order_status"))
            for o in orders
        ]
        return PageResult(
            items=items,
            more=bool(body.get("more")),
            next_cursor=body.get("next_cursor"),
            raw={"mock": body.get("mock", False)},
        )

    def get_order(
        self, auth, order_sns: list[str], *, include_pii: bool = False, pii_approved: bool = False
    ) -> list[OrderDetail]:
        """订单详情。**默认脱敏**；``include_pii=True`` 需 ``pii_approved``（fail-closed）。"""
        self.require(auth, Capability.ORDER_READ)
        if include_pii:
            # 访问未脱敏 PII：需审批，否则 fail-closed（CapabilityRequiresApprovalError）
            self.capabilities(auth, pii_approved=pii_approved).require_pii(Capability.ORDER_READ)
        extra = {"order_sn_list": ",".join(order_sns)}
        resp = self._call(auth, PATH_ORDER_DETAIL, api_name="order.get_order_detail", extra=extra)
        body = resp.response
        out: list[OrderDetail] = []
        allow_pii = include_pii and pii_approved
        for o in body.get("order_list", body.get("order", [])):
            out.append(_order_detail_from_dict(o, allow_pii=allow_pii))  # 默认脱敏
        return out

    def list_order_items(self, auth, order_sn: str) -> list[dict]:
        self.require(auth, Capability.ORDER_READ)
        resp = self._call(auth, PATH_ORDER_DETAIL, api_name="order.get_order_detail", extra={"order_sn_list": order_sn})
        body = resp.response
        orders = body.get("order_list", body.get("order", []))
        result: list[dict] = []
        for o in orders:
            for it in o.get("item_list", []):
                # 订单项不含买家 PII；无需脱敏
                result.append(dict(it))
        return result

    def list_shipments(self, auth, q: PageQuery) -> PageResult[ShipmentSummary]:
        self.require(auth, Capability.ORDER_READ)
        extra = {"page_size": q.page_size}
        if q.cursor is not None:
            extra["cursor"] = q.cursor
        resp = self._call(auth, PATH_SHIPMENT_LIST, api_name="order.get_shipment_list", extra=extra)
        body = resp.response
        items = [
            ShipmentSummary(order_sn=s.get("order_sn"), package_number=s.get("package_number"))
            for s in body.get("shipment_list", body.get("shipment", []))
        ]
        return PageResult(
            items=items,
            more=bool(body.get("more")),
            next_cursor=body.get("next_cursor"),
            raw={"mock": body.get("mock", False)},
        )

    # --- Inventory ---
    def get_inventory(self, auth, item_id: int, model_id: int | None = None) -> InventoryDTO:
        self.require(auth, Capability.INVENTORY_READ)
        extra = {"item_id": item_id}
        if model_id is not None:
            extra["model_id"] = model_id
        resp = self._call(auth, PATH_ITEM_BASE_INFO, api_name="inventory.get", extra=extra)
        body = resp.response
        # get_item_base_info 返回 {"item_list":[{...stock_info_v2...}]}；取出对应 item 条目再映射，
        # 否则 available/reserved 会读不到 stock_info_v2 而误报 None（Reviewer Medium，P2.7）。
        item = _pick_inventory_item(body, item_id, model_id)
        return _inventory_from_body(item_id, model_id, item)

    def list_inventory(self, auth, item_ids: list[int]) -> list[InventoryDTO]:
        self.require(auth, Capability.INVENTORY_READ)
        extra = {"item_id_list": ",".join(str(i) for i in item_ids)}
        resp = self._call(auth, PATH_ITEM_BASE_INFO, api_name="inventory.list", extra=extra)
        body = resp.response
        out: list[InventoryDTO] = []
        for s in body.get("item_list", body.get("item", [])):
            out.append(_inventory_from_body(s.get("item_id"), None, s))
        return out

    def get_stock_by_sku(self, auth, sku: str) -> StockBySku:
        self.require(auth, Capability.INVENTORY_READ)
        resp = self._call(auth, PATH_MODEL_LIST, api_name="inventory.get_by_sku", extra={"model_sku": sku})
        body = resp.response
        for m in body.get("model", []):
            if m.get("model_sku") == sku:
                stock = m.get("stock_info_v2") or {}
                summary = stock.get("summary_info", stock)
                return StockBySku(
                    sku=sku,
                    item_id=m.get("item_id"),
                    model_id=m.get("model_id"),
                    available=summary.get("total_available_stock"),
                    reserved=summary.get("total_reserved_stock"),
                    model_status=m.get("model_status"),
                    raw=m,
                )
        from ..exceptions import NotFoundError

        raise NotFoundError(f"未找到 SKU={sku}", api_name="inventory.get_by_sku")

    # --- helpers ---
    @staticmethod
    def _project(src: dict, cls) -> dict:
        """仅投影 DTO 声明的字段（忽略未知字段，不臆造）。"""
        field_names = set(cls.__dataclass_fields__.keys())  # type: ignore[attr-defined]
        return {k: v for k, v in src.items() if k in field_names}


# ---------------------------------------------------------------------------
# 纯映射辅助（无 shop_type 分支）
# ---------------------------------------------------------------------------
def _model_from_dict(m: dict):
    from ..dto.product import ProductModel

    return ProductModel(
        model_id=m.get("model_id"),
        model_sku=m.get("model_sku"),
        model_status=m.get("model_status"),
        price_info=m.get("price_info", []),
        stock_info_v2=m.get("stock_info_v2"),
        raw=m,
    )


def _order_detail_from_dict(o: dict, *, allow_pii: bool):
    from ..dto.order import OrderItem, RecipientAddress

    addr_src = o.get("recipient_address")
    if addr_src is None:
        addr = None
    elif allow_pii:
        addr = RecipientAddress(
            name=addr_src.get("name"),
            phone=addr_src.get("phone"),
            full_address=addr_src.get("full_address"),
            masked=False,
        )
    else:
        addr = RecipientAddress.masked_placeholder()  # 默认脱敏
    return OrderDetail(
        order_sn=o.get("order_sn", ""),
        order_status=o.get("order_status"),
        currency=o.get("currency"),
        total_amount=o.get("total_amount"),
        create_time=o.get("create_time"),
        update_time=o.get("update_time"),
        item_list=[OrderItem(raw=it, **{k: it.get(k) for k in
                   ("item_id", "item_name", "model_id", "model_sku", "quantity_purchased")
                   if k in it}) for it in o.get("item_list", [])],
        package_list=o.get("package_list", []),
        recipient_address=addr,
        raw={k: v for k, v in o.items() if k != "recipient_address"},
    )


def _pick_inventory_item(body: dict, item_id, model_id) -> dict:
    """从 get_item_base_info 响应包络中取出对应 item 条目（无 item_list 时回退整包）。"""
    entries = body.get("item_list") or body.get("item") or []
    if not entries:
        return body
    for it in entries:
        if it.get("item_id") == item_id and (model_id is None or it.get("model_id") == model_id):
            return it
    return entries[0]


def _inventory_from_body(item_id, model_id, body: dict) -> InventoryDTO:
    stock = body.get("stock_info_v2") or {}
    summary = stock.get("summary_info", stock)
    return InventoryDTO(
        item_id=item_id,
        model_id=model_id,
        item_status=body.get("item_status"),
        model_status=body.get("model_status"),
        available=summary.get("total_available_stock"),
        reserved=summary.get("total_reserved_stock"),
        stock_info_v2=body.get("stock_info_v2"),
        raw=body,
    )
