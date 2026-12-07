# Shopee TW Adapter 契约设计（P2.5-005）

> 任务：P2.5-005（CTO）。**仅做接口抽象、领域模型与能力矩阵「设计」**——**不实现、不接真实 Partner Key、不做 Sandbox、未联调**。
> 唯一规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。能力依据：[`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §C（19 接口矩阵）与 [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §8/§9；授权/Token 依据 [`platform/crossborder_oauth/`](../platform/crossborder_oauth/)。
> **红线**：**不得虚构 API 字段、权限或能力**。本文所有 Path/Method/参数/响应字段均来自官方文档（§C 已核实）；无官方依据或官方未明示者标 **UNVERIFIED**；限流、TW 站点全量可用性、错误码明细等标 UNVERIFIED。**本文为设计文档，不含可运行实现。**

## 0. 范围与状态

- **覆盖**：Local Shop（本地店）与 Cross Border Shop（跨境店）；`shop_id` / `merchant_id`；`shop_type`；`region`；`capabilities`；OAuth 授权上下文；商品/订单/库存（含物流、Push）接口契约（抽象方法签名 + 入参/出参 + 错误模型）。
- **非目标（明确不做）**：不写业务实现；不接真实 Partner Key；不做 Sandbox 联调；不定义官方未给出的字段/权限/能力。
- **设计状态**：`DESIGN ONLY / NOT INTEGRATED`（P2.5-005 设计）；**P2.6-004 已实现 Mock**
  （`backend/app/adapters/platforms/shopee/**`，见 §13）；**真实 Shopee = NOT VERIFIED**。
  对应 ADR：[ADR-0004](ADR/0004-capability-driven-shopee-adapter.md)（能力驱动 Adapter）。
- **依据的可信度分层**：官方文档已核实（Path/Method/参数/响应结构）；**真实调用 = UNVERIFIED**（无授权）。限流（`rate_limit` 为 `[0,0,0]`/空）与 TW 站点逐接口全量可用性 = **UNVERIFIED**。

---

## 1. 领域模型（Domain Model）

```mermaid
classDiagram
    class ShopIdentity {
      +int shop_id
      +int? merchant_id
      +str region
      +ShopType shop_type
    }
    class ShopAuthorizationContext {
      +int organization_id
      +ShopIdentity identity
      +str auth_type
      +frozenset~str~ granted_app_permissions
      +frozenset~Capability~ granted_capabilities
      +AccessTokenRef token_ref
    }
    class CapabilitySet {
      +bool supports(Capability)
      +void require(Capability)
    }
    class ShopeeShopAdapter {
      <<interface>>
    }
    ShopAuthorizationContext --> ShopIdentity
    ShopAuthorizationContext --> CapabilitySet
    ShopeeShopAdapter --> ShopAuthorizationContext
```

### 1.1 枚举与值对象（设计）
```python
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum

class ShopType(str, Enum):
    LOCAL = "local"                 # 本地店：仅 shop_id
    CROSS_BORDER = "cross_border"   # 跨境店：shop_id + 可选 merchant_id

class Region(str, Enum):
    TW = "TW"      # 首期；其余站点按需扩展（本设计以 TW 为第一目标）
    # 说明：region 取值来自官方 get_shop_info.region（如 "TW"）；不同站点字段/渠道可能不同 → UNVERIFIED

@dataclass(frozen=True)
class ShopIdentity:
    shop_id: int
    merchant_id: int | None     # 跨境店可能非空；本地店通常为 None（由 get_shop_info 得到）
    region: str                 # 官方 get_shop_info.region
    shop_type: ShopType         # 由 is_cb 派生：is_cb=true→CROSS_BORDER，false→LOCAL

@dataclass(frozen=True)
class AccessTokenRef:
    """不透明令牌引用：**不携带 token 明文**；由服务端 Service 层经 TokenVault 解引用。
    依据：Token 加密存储于 PlatformCredential（P1-004），Adapter 不得接触原始 token 明文，
    业务层/DSH Agent 更不得接触（Brief 约束 4）。"""
    credential_id: int

@dataclass(frozen=True)
class ShopAuthorizationContext:
    organization_id: int
    identity: ShopIdentity
    auth_type: str                      # 官方授权 auth_type：seller / supplier / user（首期 seller）
    granted_app_permissions: frozenset[str]  # App 已获批 API 权限（Console）
    granted_capabilities: frozenset["Capability"]
    token_ref: AccessTokenRef
```

> **判定来源**：`shop_type`/`region`/`merchant_id` 由 `get_shop_info`（`is_cb`/`region`/`merchant_id`）判定（官方字段，§C.1）。**不臆造**其它来源。

---

## 2. Capability（能力）目录

> 设计原则：**业务层只依赖 Capability 与抽象接口，不写 `if shop_type == ...` 分支**（见 ADR-0004）。Capability 是能力矩阵的键。

| Capability | 语义 | 官方 API（Path · Method, api_id） | §C 映射 |
|---|---|---|---|
| `SHOP_INFO` | 店铺信息（判定 is_cb/region/merchant_id） | `/api/v2/shop/get_shop_info` · GET · 536 | C.1 |
| `PRODUCT_LIST` | 商品列表 | `/api/v2/product/get_item_list` · GET · 614 | C.1 |
| `PRODUCT_DETAIL` | 商品详情（基础） | `/api/v2/product/get_item_base_info` · GET · 612 | C.1 |
| `PRODUCT_EXTRA` | 商品销量/浏览扩展 | `/api/v2/product/get_item_extra_info` · GET · 613 | C.1 |
| `PRODUCT_MODELS` | SKU/型号（含型号价/库存） | `/api/v2/product/get_model_list` · GET · 618 | C.2 |
| `PRODUCT_VARIATION_TREE` | 类目变体树 | `/api/v2/product/get_variation_tree` · GET · 1981 | C.2 |
| `STOCK_QUERY` | 库存查询（**派生**：item/model stock_info_v2） | 复用 `get_item_base_info` / `get_model_list` 的 `stock_info_v2` | C.2 |
| `PRODUCT_UPDATE` | 更新商品基础字段 | `/api/v2/product/update_item` · POST · 617 | C.3 |
| `PRODUCT_PRICE_UPDATE` | 更新价格 | `/api/v2/product/update_price` · POST · 651 | C.3 |
| `PRODUCT_STOCK_UPDATE` | 更新库存 | `/api/v2/product/update_stock` · POST · 652 | C.3 |
| `ORDER_LIST` | 订单列表 | `/api/v2/order/get_order_list` · GET · 542 | C.4 |
| `ORDER_DETAIL` | 订单详情 | `/api/v2/order/get_order_detail` · GET · 557 | C.4 |
| `ORDER_STATUS` | 订单状态（**派生**：列表/详情字段） | 复用 `get_order_list.order_status` / `get_order_detail.order_status` | C.4 |
| `ORDER_SHIPMENT_LIST` | 包裹/发货列表 | `/api/v2/order/get_shipment_list` · GET · 543 | C.4 |
| `LOGISTICS_TRACKING` | 物流轨迹 | `/api/v2/logistics/get_tracking_info` · GET · 551 | C.5 |
| `LOGISTICS_TRACKING_NUMBER` | 运单号 | `/api/v2/logistics/get_tracking_number` · GET · 552 | C.5 |
| `LOGISTICS_CHANNEL_LIST` | 物流渠道列表 | `/api/v2/logistics/get_channel_list` · GET · 559 | C.5 |
| `PUSH_CONFIG_SET` | 设置 Push 回调 | `/api/v2/push/set_app_push_config` · POST · 1542 | C.6 |
| `PUSH_CONFIG_GET` | 查询 Push 回调 | `/api/v2/push/get_app_push_config` · GET · 1543 | C.6 |
| `PUSH_LOST_MESSAGE_LIST` | 拉取丢失 Push | `/api/v2/push/get_lost_push_message` · GET · 1867 | C.6 |
| `PUSH_LOST_MESSAGE_CONFIRM` | 确认已消费丢失 Push | `/api/v2/push/confirm_consumed_lost_push_message` · POST · 1869 | C.6 |

> 合计：**19 个有官方 API 的能力** + **2 个派生能力**（`STOCK_QUERY`、`ORDER_STATUS`）。全部映射自 [`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §C 的 19 接口矩阵，未新增官方未列能力。

---

## 3. 能力矩阵（Capability Matrix）

> 列说明：**适用店铺** = Local ✔ / CB ✔（均为 Shop API，按 `shop_id`）；**所需权限** = 官方 `api_permission` 列出的 App 类型（实际以 App 在 Console 的 **API Permission 获批**为准）；**额外审批** = 除 App 权限外的额外审批（仅含未脱敏 PII 需敏感数据审批；TW 另有年度资安调查）。**验证状态** = 官方文档核实（Path/Method/参数/字段）/ 真实调用 UNVERIFIED。

| Capability | 适用店铺 | 所需权限（官方 api_permission 摘要） | 额外审批 | 官方文档 URL | 验证状态 |
|---|---|---|---|---|---|
| `SHOP_INFO` | Local ✔ / CB ✔ | ERP System、Seller In House System、Product/Order Management 等 | 无 | [536](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_LIST` | Local ✔ / CB ✔ | ERP System、Seller In House System、Product Management 等 | 无 | [614](https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_DETAIL` | Local ✔ / CB ✔ | ERP System、Product/Order Management、Accounting 等 | 无 | [612](https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_EXTRA` | Local ✔ / CB ✔ | ERP System、Product Management 等 | 无 | [613](https://open.shopee.com/documents/v2/v2.product.get_item_extra_info?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_MODELS` | Local ✔ / CB ✔ | ERP System、Product Management、Accounting 等 | 无 | [618](https://open.shopee.com/documents/v2/v2.product.get_model_list?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_VARIATION_TREE` | Local ✔ / CB ✔ | ERP System、Product Management | 无 | [1981](https://open.shopee.com/documents/v2/v2.product.get_variations?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `STOCK_QUERY` | Local ✔ / CB ✔ | 同 `PRODUCT_DETAIL`/`PRODUCT_MODELS` | 无 | [612](https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1) / [618](https://open.shopee.com/documents/v2/v2.product.get_model_list?module=89&type=1) | 文档核实（字段级）；真实调用 UNVERIFIED |
| `PRODUCT_UPDATE` | Local ✔ / CB ✔ | ERP System、Product Management | 无 | [617](https://open.shopee.com/documents/v2/v2.product.update_item?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_PRICE_UPDATE` | Local ✔ / CB ✔ | ERP System、Product Management | 无 | [651](https://open.shopee.com/documents/v2/v2.product.update_price?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PRODUCT_STOCK_UPDATE` | Local ✔ / CB ✔ | ERP System、Product Management | 无 | [652](https://open.shopee.com/documents/v2/v2.product.update_stock?module=89&type=1) | 文档核实；真实调用 UNVERIFIED |
| `ORDER_LIST` | Local ✔ / CB ✔ | ERP System、Order Management 等 | 无 | [542](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1) | 文档核实；真实调用 UNVERIFIED |
| `ORDER_DETAIL` | Local ✔ / CB ✔ | ERP System、Order Management、Accounting 等 | **含买家 PII 时需敏感数据审批 + TW 年度资安调查** | [557](https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1) | 文档核实；真实调用 UNVERIFIED |
| `ORDER_STATUS` | Local ✔ / CB ✔ | 同 `ORDER_LIST`/`ORDER_DETAIL` | 无 | [542](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1) / [557](https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1) | 文档核实（字段级）；真实调用 UNVERIFIED |
| `ORDER_SHIPMENT_LIST` | Local ✔ / CB ✔ | ERP System、Order Management | 无 | [543](https://open.shopee.com/documents/v2/v2.order.get_shipment_list?module=94&type=1) | 文档核实；真实调用 UNVERIFIED |
| `LOGISTICS_TRACKING` | Local ✔ / CB ✔ | ERP System、Order Management、Customer Service | 无 | [551](https://open.shopee.com/documents/v2/v2.logistics.get_tracking_info?module=95&type=1) | 文档核实；真实调用 UNVERIFIED |
| `LOGISTICS_TRACKING_NUMBER` | Local ✔ / CB ✔ | ERP System、Order Management、Customer Service | 无 | [552](https://open.shopee.com/documents/v2/v2.logistics.get_tracking_number?module=95&type=1) | 文档核实；真实调用 UNVERIFIED |
| `LOGISTICS_CHANNEL_LIST` | Local ✔ / CB ✔ | ERP System、Product/Order Management | 无 | [559](https://open.shopee.com/documents/v2/v2.logistics.get_channel_list?module=95&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PUSH_CONFIG_SET` | Local ✔ / CB ✔ | ERP System、Order Management、Product Management 等 | 无（需 App 具备 Push 权限） | [1542](https://open.shopee.com/documents/v2/v2.push.set_app_push_config?module=105&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PUSH_CONFIG_GET` | Local ✔ / CB ✔ | 同上 | 无 | [1543](https://open.shopee.com/documents/v2/v2.push.get_app_push_config?module=105&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PUSH_LOST_MESSAGE_LIST` | Local ✔ / CB ✔ | 同上 | 无 | [1867](https://open.shopee.com/documents/v2/v2.push.get_lost_push_message?module=105&type=1) | 文档核实；真实调用 UNVERIFIED |
| `PUSH_LOST_MESSAGE_CONFIRM` | Local ✔ / CB ✔ | 同上 | 无 | [1869](https://open.shopee.com/documents/v2/v2.push.confirm_consumed_lost_push_message?module=105&type=1) | 文档核实；真实调用 UNVERIFIED |

**全局 UNVERIFIED（适用于上表全部）**：①各接口**限流 QPS 未公布**（官方 `rate_limit`=`[0,0,0]`/空）；②**TW 站点逐接口全量可用性**官方未按站点列明；③`api_permission` 为**App 类型层面**，逐接口仍需 Console API Permission 获批；④真实调用/字段值（含币种 TWD 仅为官方样例）均**未联调验证**。

### 3.1 Merchant 级（跨境聚合）能力 —— 设计预留，UNVERIFIED
- 跨境店可能需按 `merchant_id` 聚合多店：官方 `v2.public.get_merchants_by_partner`（Public API，已在 P1 核实，枚举已授权 merchant）与 `get_shop_list_by_merchant`（模块 93，**Path/权限本次未取，UNVERIFIED**）。
- **设计处理**：作为**独立可选 Capability（`MERCHANT_AUTHORIZED_LIST`，仅 CB）**在后续版本引入；**本矩阵暂不纳入、不臆造其字段/权限**。

---

## 4. 能力解析与门控（Capability-driven，避免业务层 if/else）

```mermaid
flowchart TD
    A[ShopIdentity + App 已获批权限] --> B{按 shop_type 取支持能力集}
    B -->|LOCAL| C[Local 支持集]
    B -->|CROSS_BORDER| D[CB 支持集]
    C --> E[intersect App 权限]
    D --> E
    E --> F[CapabilitySet]
    F --> G[Adapter 方法执行前 require(cap)]
    G -->|支持且已授权| H[调用官方 API]
    G -->|不支持| I[CapabilityNotSupportedError]
    G -->|需额外审批未获批| J[CapabilityRequiresApprovalError]
```

- **能力解析**：`resolve_capabilities(identity, granted_app_permissions) -> CapabilitySet`（纯函数，集中维护于 `CapabilityRegistry`，**不含业务分支**）。
- **门控**：每个 Adapter 方法入口 `CapabilitySet.require(cap)`；不支持/未授权**快速失败（fail-closed）**，错误语义明确（见 §7）。
- **业务层**：只调用抽象方法；**不出现** `if shop_type == LOCAL: ... else: ...`（ADR-0004）。

```python
class CapabilitySet:
    def __init__(self, granted: frozenset[Capability], required_approvals: frozenset[Capability]): ...
    def supports(self, cap: Capability) -> bool: ...
    def require(self, cap: Capability) -> None:
        # 不支持 -> CapabilityNotSupportedError
        # 需审批未获批 -> CapabilityRequiresApprovalError
        ...

# Local 与 CB 的默认支持集（依据：商品/订单/物流/Push 均 Shop API，§C.0/C.7）
LOCAL_SUPPORTED = frozenset({SHOP_INFO, PRODUCT_LIST, ..., PUSH_LOST_MESSAGE_CONFIRM})
CROSS_BORDER_SUPPORTED = LOCAL_SUPPORTED  # 目前同为 Shop API；差异在未来 Merchant 级能力（§3.1）
```

> 说明：**当前官方口径下 Local 与 CB 的 Shop API 能力集一致**（差异在 `merchant_id`/数据面与未来 Merchant 级聚合能力）；因此能力集差异**暂不来自 shop_type**，而来自 **App 权限与额外审批**。若后续官方对某能力有站点/店铺类型限制，则在 `CapabilityRegistry` 增补元数据（附官方 URL），**不在业务层硬编码**。

---

## 5. OAuth 授权上下文契约（与 `platform/crossborder_oauth` 衔接）

- **来源**：复用 P1-006 OAuth 安全层（`OAuthCallbackHandler` / `TokenVault`）。授权成功后由 **Service 层**构造 `ShopAuthorizationContext`。
- **字段约定**：
  - `organization_id`：来自 `TenantContext`（服务端，不动客户端）；
  - `identity`：`shop_id`/`merchant_id`/`region`/`shop_type`（由授权回调 + `get_shop_info` 得到）；
  - `auth_type`：官方授权 `auth_type`（首期 `seller`）；
  - `granted_app_permissions`：App 在 Console 已获批的 API 权限（来自配置/管理层，**非** OAuth scope——Shopee v2 **无 OAuth scope 字符串**，见 SHOPEE_INTEGRATION §9）；
  - `granted_capabilities`：`resolve_capabilities(...)` 结果；
  - `token_ref`：**不透明引用**（`AccessTokenRef`），Adapter 内部经 `TokenVault.get_token()` 解引用，**原始 token 不进入 DTO/日志/Prompt/MCP 响应**（Brief 约束 4）。
- **Token 生命周期**：`access_token` 4h / `refresh_token` 30d（单次轮换），刷新由 P1-006 `TokenRefresher` 负责；Adapter 只消费有效 token，不自行持久化。
- **不涉及**：`state`/`redirect_uri`/PKCE 属 OAuth 层（crossborder_oauth）职责，**不在 Adapter 内重复**。

---

## 6. 抽象接口契约（`ShopeeShopAdapter`，设计签名）

> 以下为**接口设计**（`typing.Protocol` 伪代码），**不实现**；入/出参为 DTO；所有方法均需 `ShopAuthorizationContext` 与对应 `Capability`。

```python
from typing import Protocol, Sequence

class ShopeeShopAdapter(Protocol):
    # --- Shop ---
    async def get_shop_info(self, auth: ShopAuthorizationContext) -> ShopInfo: ...

    # --- Product ---
    async def list_products(self, auth, q: ProductListQuery) -> PageResult[ProductSummary]: ...
    async def get_product_detail(self, auth, item_ids: Sequence[int]) -> list[ProductDetail]: ...
    async def get_product_extra(self, auth, item_ids: Sequence[int]) -> list[ProductExtra]: ...
    async def get_product_models(self, auth, item_id: int) -> ProductModels: ...
    async def get_variation_tree(self, auth, category_id: int) -> VariationTree: ...
    async def query_stock(self, auth, item_id: int, model_id: int | None = None) -> StockInfo: ...
    async def update_product(self, auth, payload: ProductUpdate) -> ProductUpdateResult: ...
    async def update_price(self, auth, item_id: int, prices: Sequence[PriceEntry]) -> BatchMutationResult: ...
    async def update_stock(self, auth, item_id: int, stocks: Sequence[StockEntry]) -> BatchMutationResult: ...

    # --- Order ---
    async def list_orders(self, auth, q: OrderListQuery) -> PageResult[OrderSummary]: ...
    async def get_order_detail(self, auth, order_sns: Sequence[str]) -> list[OrderDetail]: ...
    async def get_order_status(self, auth, order_sns: Sequence[str]) -> dict[str, str]: ...
    async def list_shipments(self, auth, q: PageQuery) -> PageResult[ShipmentSummary]: ...

    # --- Logistics ---
    async def get_tracking(self, auth, order_sn: str, package_number: str | None = None) -> TrackingInfo: ...
    async def get_tracking_number(self, auth, order_sn: str, package_number: str | None = None) -> TrackingNumber: ...
    async def list_logistics_channels(self, auth) -> list[LogisticsChannel]: ...

    # --- Push ---
    async def set_push_config(self, auth, cfg: PushConfigPayload) -> PushConfigResult: ...
    async def get_push_config(self, auth) -> PushConfigView: ...
    async def list_lost_push_messages(self, auth) -> PageResult[PushMessage]: ...
    async def confirm_lost_push_messages(self, auth, last_message_id: int) -> Ack: ...
```

### 6.1 入参 DTO（字段严格来自官方 §C）
| DTO | 字段 | 官方来源 |
|---|---|---|
| `ProductListQuery` | `offset:int`(必) `page_size:int`(必,≤100) `item_status:list[str]`(必) `update_time_from:int?` `update_time_to:int?` | get_item_list 614 |
| `OrderListQuery` | `time_range_field:str`(create_time/update_time) `time_from:int` `time_to:int`(**≤15 天**) `page_size:int`(1-100) `cursor:str?` `order_status:str?` `response_optional_fields:str?` | get_order_list 542 |
| `PageQuery` | `page_size:int` `cursor:str?` | get_shipment_list 543 |
| `ProductUpdate` | `item_id:int`(必) + 可更新字段 `item_name/description/item_sku/category_id/attribute_list/image/weight/dimension/brand/item_status/...`（仅官方 update_item 支持的字段） | update_item 617 |
| `PriceEntry` / `StockEntry` | 对应 `price_list[]` / `stock_list[]` 元素（具体子字段以官方 update_price/update_stock 请求体为准；**本文不臆造子字段**） | update_price 651 / update_stock 652 |
| `PushConfigPayload` | `callback_url:str?` `set_push_config_on:list[int]?` `set_push_config_off:list[int]?` `blocked_shop_id_list:list[int]?` | set_app_push_config 1542 |

### 6.2 出参 DTO（仅列官方已见字段；未列字段不臆造）
| DTO | 关键字段 | 官方来源 |
|---|---|---|
| `ShopInfo` | `shop_name, region, status, is_cb, merchant_id, auth_time, expire_time, ...` | get_shop_info 536 |
| `ProductSummary` | `item_id, item_status, tag, update_time` | get_item_list 614 |
| `ProductDetail` | `item_id, category_id, item_name, item_sku, price_info[], image, weight, dimension, logistic_info[], item_status, has_model, stock_info_v2, ...` | get_item_base_info 612 |
| `ProductExtra` | `item_id, sale, views, likes, rating_star, comment_count` | get_item_extra_info 613 |
| `ProductModels` | `tier_variation[]{name, option_list[]}` + `model[]{model_id, model_sku, model_status, price_info[], stock_info_v2, ...}` | get_model_list 618 |
| `VariationTree` | `data.standardise_variation_list[]{variation_id, variation_name, variation_group_list[]}` | get_variation_tree 1981 |
| `StockInfo` | `summary_info{total_reserved_stock, total_available_stock}` | stock_info_v2（612/618） |
| `BatchMutationResult` | `success_list[] / failure_list[]` | update_price 651 / update_stock 652 |
| `OrderSummary` | `order_sn`（+`order_status` 若请求） | get_order_list 542 |
| `OrderDetail` | `order_sn, order_status, currency, total_amount, create_time, update_time, item_list[], package_list[], recipient_address{...}(PII)` | get_order_detail 557 |
| `ShipmentSummary` | `order_sn, package_number` | get_shipment_list 543 |
| `TrackingInfo` | `order_sn, package_number, logistics_status, tracking_info[]{update_time, description, logistics_status}` | get_tracking_info 551 |
| `TrackingNumber` | `tracking_number, first_mile_tracking_number` | get_tracking_number 552 |
| `LogisticsChannel` | `logistics_channel_list[]`（元素字段以官方为准，本文不臆造） | get_channel_list 559 |
| `PushConfigView` | `callback_url, live_push_status, suspended_time, blocked_shop_id, push_config_on_list, push_config_off_list` | get_app_push_config 1543 |
| `PushMessage` | `push_message_list[], has_next_page, last_message_id` | get_lost_push_message 1867 |
| `PageResult[T]` | 统一分页包络：`items[]` + `next_cursor/more`（按官方各接口 `more/next_cursor/next_offset/has_next_page` 归一） | 542/614/543/1867 |

> **分页归一化**：商品列表官方用 `total_count/has_next_page/next_offset`；订单/发货/丢消息用 `more/next_cursor`。`PageResult` 为**适配层归一化设计**，不改变官方字段语义（保留原始 `raw`）。

---

## 7. 错误模型（Error Model）

```mermaid
classDiagram
    class ShopeeAdapterError {
      +str request_id
      +str api_name
      +str code
      +str message
    }
    ShopeeAdapterError <|-- AuthenticationError
    ShopeeAdapterError <|-- PermissionDeniedError
    ShopeeAdapterError <|-- CapabilityNotSupportedError
    ShopeeAdapterError <|-- CapabilityRequiresApprovalError
    ShopeeAdapterError <|-- ValidationError
    ShopeeAdapterError <|-- NotFoundError
    ShopeeAdapterError <|-- RateLimitError
    ShopeeAdapterError <|-- TransientError
    ShopeeAdapterError <|-- UpstreamError
    ShopeeAdapterError <|-- PartialFailureError
```

| 错误 | 语义 | 触发/来源 | 映射说明 |
|---|---|---|---|
| `AuthenticationError` | token 缺失/失效 | access_token 过期/无效 | 官方响应 `error` 非空；错误码明细 **UNVERIFIED**（各 API error_list 未逐条采集） |
| `PermissionDeniedError` | App 无该 API 权限 | 官方 `api_permission`/Console 未获批 | 说明"权限未获批"，可提示管理员 |
| `CapabilityNotSupportedError` | 能力不被该店铺类型/站点支持 | CapabilitySet | **fail-closed**，不静默降级 |
| `CapabilityRequiresApprovalError` | 需敏感数据审批（如订单 PII） | CapabilitySet + 审批状态 | 未获批时仅返回脱敏/拒绝 |
| `ValidationError` | 参数不合法 | 本地校验 + 官方参数约束（如 page_size 上限、时间窗≤15天、批量≤50） | 尽量本地前置校验 |
| `NotFoundError` | 资源不存在 | 官方返回 | 具体码 **UNVERIFIED** |
| `RateLimitError` | 限流 | 官方限流（QPS 未公布，**UNVERIFIED**） | 建议指数退避；`retry_after` 未知 |
| `TransientError` | 可重试的上游抖动 | 超时/5xx | 退避重试 |
| `UpstreamError` | 其他上游错误 | 官方 `error/message` | 记录 `request_id` |
| `PartialFailureError` | 批量部分失败 | update_price/update_stock 的 `failure_list` | 携带 `success_list`/`failure_list`，不整体判失败 |

- **响应包络**（官方《API calls》）：`error`（成功为空）、`message`、`warning`、`request_id`、`response`。Adapter 将 `error` 空视为成功；`warning` 保留；`request_id` 必填用于报障（**本文不编造具体错误码表**，错误码映射以联调为准 → UNVERIFIED）。

---

## 8. Local Shop vs Cross Border Shop（差异与契约处理）

| 维度 | Local Shop | Cross Border Shop | 契约处理 |
|---|---|---|---|
| 标识 | `shop_id` | `shop_id`（+ 可能 `merchant_id`） | `ShopIdentity` 同时承载；`merchant_id` 可空 |
| 判定 | `get_shop_info.is_cb=false` | `is_cb=true` | 由 `ShopType` 派生 |
| 商品/订单/库存/物流/Push | Shop API ✔ | Shop API ✔ | 同一 `ShopeeShopAdapter`（Shop API），能力集一致（§4） |
| 商家聚合 | 不需要 | 可能需要（Merchant API） | 未来可选 `MERCHANT_AUTHORIZED_LIST`（§3.1，UNVERIFIED） |
| 数据面差异 | 币种/渠道/字段随站点 | 同（如 TW 样例币种 TWD） | DTO 保留原始 `raw`；字段差异标 UNVERIFIED |
| 授权 | `auth_type=seller` 店铺授权 | 主账号授权（`main_account_id`→`merchant_id_list`/`shop_id_list`） | OAuth 层处理；Adapter 只消费 `ShopAuthorizationContext` |

> **不假设**：某跨境店是否覆盖 TW 站点、某能力在 TW 是否全量开放、Merchant API 的具体字段/权限——均 **UNVERIFIED**（需官方答复/联调）。

---

## 9. 设计约束与不变量（Invariants）

1. **能力驱动**：业务层不写 `if shop_type`；一切经 `CapabilitySet` + 抽象接口（ADR-0004）。
2. **Token 隔离**：Adapter DTO 只含 `AccessTokenRef`，**无 token 明文**；原始 token 不进日志/Prompt/MCP（Brief 约束 4、P1-004/P1-006）。
3. **多租户**：`ShopAuthorizationContext.organization_id` 来自服务端 `TenantContext`；Adapter 不信任客户端租户标识（Brief 约束 7）。
4. **官方依据**：矩阵每个能力附官方 URL；无官方依据→UNVERIFIED，**不虚构字段/权限/能力**。
5. **fail-closed**：不支持/未授权/需审批未获批 → 明确报错，禁止静默降级或猜测。
6. **仅设计**：本文不含实现、未接真实 Key、未做 Sandbox、未联调。

---

## 10. 与 19 接口矩阵的映射核对

- 本文 §2/§3 的 19 个 API 能力与 [`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §C.1–C.6 的 19 接口**一一对应**（api_id：536/614/612/613/618/1981/617/651/652/542/557/543/551/552/559/1542/1543/1867/1869）；另 2 个派生能力（库存查询、订单状态）不新增 API。
- **未引入**任何官方文档未列出的能力/字段/权限。

## 11. UNVERIFIED 汇总（Adapter 设计相关）

1. 各接口**限流 QPS**（官方未公布）。
2. **TW 站点逐接口全量可用性**与本地化字段/币种差异（TWD 仅为官方样例）。
3. **错误码明细**（各 API error_list 未逐条采集；本设计仅按官方 `error/message/request_id` 包络抽象）。
4. **敏感数据（PII）审批状态**与脱敏字段范围（依 P2-002 合规，未获批时仅脱敏）。
5. **Merchant 级聚合能力**（`get_merchants_by_partner` 已核实；`get_shop_list_by_merchant` Path/权限未取）。
6. **真实调用/字段值**：全部 **未联调**（无 Partner Key/授权）。

## 12. 参考资料（References）

- [`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §C（19 接口矩阵）、§A/§F。
- [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §8（Shop vs Merchant）、§9（权限/scope 模型）、§25（分页/限流/更新时间）。
- [`platform/crossborder_oauth/`](../platform/crossborder_oauth/)（OAuth 安全层 / TokenVault / TokenRefresher）。
- [ADR-0004：能力驱动的 Shopee Adapter](ADR/0004-capability-driven-shopee-adapter.md)。

---

_（P2.5-005 完：Adapter 领域模型 + 能力矩阵（19 API + 2 派生）+ 抽象接口契约 + 错误模型 + Local/CB 差异 + ADR；**仅设计、未实现、未接真实 Key、未做 Sandbox、未联调**；无官方依据项均标 UNVERIFIED，未虚构。）_

---

## 13. P2.6-004 实现记录（Mock，能力驱动）

> 实现位置：`backend/app/adapters/platforms/shopee/**`。**真实 Shopee = NOT VERIFIED（Mock）**。

### 13.1 目录落地
```
client.py        # ShopeeClient 抽象 + RawResponse + map_error + resilient_call(重试)
auth.py          # ShopeeCredentialProvider（平台应用/组织/店铺作用域 + validate/invalidate/refresh）
signer.py        # Shop API v2 HMAC-SHA256 签名（Shop/Merchant/Public）
capabilities.py  # CapabilitySet（require / require_pii 门控，fail-closed）
registry.py      # CapabilityRegistry（元数据驱动；resolve 纯函数，UNVERIFIED/DISABLED fail-closed）
models.py        # ShopIdentity/AccessTokenRef/ShopAuthorizationContext/Capability/PageResult
exceptions.py    # 契约 §7 错误模型（无明文）
adapters/base.py             # BaseShopeeAdapter（单一实现；product/order/inventory 只读）
adapters/local_shop.py       # LocalShopAdapter（仅声明 shop_type）
adapters/cross_border_shop.py# CrossBorderShopAdapter（仅声明 shop_type）
services/{product,order,inventory}.py  # 业务层封装（依赖抽象接口，无 shop_type 分支）
mock/client.py / mock/__init__.py      # MockShopeeClient（全场景）
dto/{__init__,common,product,order,inventory}.py
```

### 13.2 能力矩阵（实现口径）
| Capability | 实现状态 | verification_status | enabled |
|---|---|---|---|
| `product.read` | Mock 只读（list/get/variations） | DOCUMENTED | True |
| `order.read` | Mock 只读（list/get/items；时间窗≤15 天；PII 默认脱敏） | DOCUMENTED | True |
| `inventory.read` | Mock 只读（get/list/by_sku；保留原始 id/status） | DOCUMENTED | True |
| `logistics.read` | 元数据声明（本批未实现方法） | DOCUMENTED | True |
| `product.write` | **DISABLED** | DISABLED | False |
| `inventory.write` | **DISABLED** | DISABLED | False |

> 说明：`DOCUMENTED` = 官方文档核实字段/路径；**真实调用 UNVERIFIED（Mock）**。
> `ORDER_READ` 基础脱敏读照常授予；**未脱敏 PII** 需审批（`CapabilityRequiresApprovalError`）。

### 13.3 关键不变量
- Adapter 只持 `AccessTokenRef`，明文 Secret 仅内部签名使用，不进 DTO/日志/响应。
- 能力按元数据逐项 fail-closed；Local 实现不推断 CB 支持（差异配置化，不复制实现）。
- 时间范围 ≤15 天、page_size≤100 本地前置校验；错误映射/限流退避/重试。
- Mock 通过 ≠ 真实联调通过：所有结果标 `mock:true`/MOCK。

### 13.4 P2.6-004 收口补充（L1/L2/L3 实现说明，commit fffd254）

- **L1 重试**：`resilient_call` 将 `map_error` 纳入重试 try；官方「错误包络」中的 `RateLimitError/TransientError` 亦进入统一退避重试；鉴权/权限/参数/未找到等不可重试错误立即抛出（fail-closed），保留精确次数/退避。
- **L2 脱敏**：`MockShopeeClient.calls` 落记录前对 `access_token/secret/authorization/partner_key/api_key` 等脱敏（`***REDACTED***`，含 `_query` 内）；非敏感参数保留。
- **L3 授权门控（三层模型）**：平台支持（`CapabilityRegistry` 元数据）∩ 店铺授权快照 `granted_capabilities`（**参与授权**，fail-closed）→ 可执行；操作级审批 `pii_approved` 仅影响 `require_pii`。`granted_capabilities` 为空即视为未授权（fail-closed）。

---

## 14. P2.6-BIZ 只读业务层实现记录（Service + REST，Mock 可运行）

> 位置：`backend/app/services/shopee_biz_access.py`、`backend/app/services/catalog_query_service.py`、
> `backend/app/api/{products,orders,inventory}.py`、`backend/app/api/biz_deps.py`、`backend/app/api/schemas/biz.py`。
> **不修改本契约 §13 的 Adapter 冻结实现**；BIZ 仅在其上组合「API → Service → 上下文解析 → Adapter」。

### 14.1 分层与边界

```
Router(products/orders/inventory)         # Query/response_model 校验；仅 GET
  └─ CatalogQueryService                  # 只读业务 Service（复用 Product/Order/InventoryService）
       └─ resolve_biz_access()            # org/store/account/credential → ShopAuthorizationContext + Adapter
            └─ ShopeeShopAdapter          # §6/§13 冻结抽象；入口 require(cap) fail-closed
```

- Router **不直调** Shopee Client/SDK；业务只依赖 `ShopeeShopAdapter` 抽象与既有域服务（`services/{product,order,inventory}.py`）。
- Local/CB 差异：`shop_type → Adapter` 用字典元数据映射（`_ADAPTER_CLASSES`），无 `if shop_type` 分支；差异仍由 `CapabilityRegistry` 元数据驱动。

### 14.2 运行期如何填充 `granted_app_permissions` / `granted_capabilities`

契约 §5 约定 `granted_app_permissions` 来自“配置/管理层”（Shopee v2 无 OAuth scope 字符串）。BIZ 落地口径：

- `granted_app_permissions` = `PlatformCredential.scopes` 解析（店铺授权权限快照，管理端在授权时写入）；
  若为空则回退环境变量 `SHOPEE_GRANTED_APP_PERMISSIONS`（平台 App Console 已获批 API 权限，逗号/空格分隔）；
  **两者皆空 -> 空权限集 -> 所有读能力 fail-closed**（安全默认）。
- `granted_capabilities` = `CapabilityRegistry.resolve(shop_type, region, granted_app_permissions).granted` 快照；
  随后 Adapter 入口按三层模型再次 fail-closed 门控（契约 §13.4）。

### 14.3 多租户与越权（服务端强制）

- `TenantContext` 由 SEC-1 实时成员校验产生，**org 不接受客户端输入**。
- `StoreRepository`（`TenantScopedRepository`）取店：跨租户 -> `TenantAccessError`（403），不存在 -> 404。
- 每次平台调用绑定该店 `ShopIdentity.shop_id`（`get_shop_order/...` 均按 shop 授权），商品/订单/SKU ID 无法跨店铺；跨店/不存在资源 -> 404。
- 凭证：Adapter 仅持 `AccessTokenRef`；明文 token 仅 `ShopeeCredentialProvider` 内部解引用签名，不进 DTO/日志/响应。

### 14.4 Adapter 状态错误 -> HTTP 映射（BIZ）

| Adapter 语义异常 | HTTP | code |
|---|---|---|
| `CapabilityNotSupportedError`（未授权/未验证/禁用） | 403 | `capability_not_supported` |
| `CapabilityRequiresApprovalError` | 403 | `capability_requires_approval` |
| `PermissionDeniedError` | 403 | `permission_denied` |
| `AuthenticationError`/`CredentialMissingError` | 401 | `credential_invalid` |
| `ValidationError`（如订单时间窗 >15 天） | 422 | `validation_error` |
| `NotFoundError` | 404 | `not_found` |
| `RateLimitError` | 429 | `rate_limited` |
| `TransientError`（超时/5xx） | 503 | `upstream_unavailable` |
| 其他 `UpstreamError` | 502 | `upstream_error` |

BIZ 领域错误：`BizStoreNotFound/BizResourceNotFound -> 404`；`BizStoreNotAuthorized -> 409 store_not_authorized`；`BizCredentialUnavailable -> 401 credential_unavailable`。

### 14.5 只读与 PII

- 业务路由**仅 GET**；无写端点/写调用（Phase 3 写能力未进入）。
- 订单收件人地址**默认脱敏**（`***MASKED***`）；BIZ API 不暴露未脱敏明文参数；响应序列化剔除 `raw` 原始块，仅投影声明字段，无 token/secret。
- **真实 Shopee = NOT VERIFIED**：默认低层客户端为 `MockShopeeClient`，响应带 mock 标记；真实数据/限流/错误码未联调。