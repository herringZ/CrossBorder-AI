# P2.6-BIZ 验收报告：商品 / 订单 / 库存只读 Service + REST API

> 任务：**P2.6-BIZ**（Backend）。团队：`p26-005-biz-006`。基线 HEAD：`477d59a`（clean）。
> 范围：在 `backend/app` 新增**只读**业务层（API Router → Schema 校验 → 业务 Service → Store/Org 权限校验 → Adapter），
> 复用既有 Adapter / CapabilityRegistry / CredentialProvider / TenantContext。**禁止 Phase 3 写能力**。
> 状态：**Mock 可运行；真实 Shopee Open Platform = NOT VERIFIED**（无 Partner Key / 未联调）。
> 本文所有测试结果均为**真实执行**（见 §六），未把未执行测试标为通过。

---

## 一、任务基本信息

| 项 | 值 |
|---|---|
| 任务编号 | P2.6-BIZ（团队任务 t3） |
| 任务名称 | 商品/订单/库存只读 Service + REST API + 测试 + 验收 |
| 执行 Agent | Backend Agent（`backend`） |
| 任务状态 | 已完成（Mock 全绿；真实平台/真实 Infra = NOT VERIFIED） |

## 二、任务目标

1. **API**：`GET /api/v1/stores/{store_id}/products`（列表 + 详情）、`.../orders`（列表 + 详情）、`.../inventory`（列表 + 详情 + SKU 查询）。
2. **架构**：`API Router → Schema 校验 → 业务 Service → Store/Org 权限校验 → Adapter`；禁止 Router 直调 Shopee SDK、禁止业务绕过 Adapter、禁止 Web/MCP 拿明文凭证；复用 `CapabilityRegistry` + `granted_capabilities`（未授权/未验证/禁用一律拒绝）；Local/CB 元数据驱动、无硬编码分支。
3. **多租户**：org 仅服务端解析；store 必须属当前 org；不信任客户端 org；防改 URL `store_id` 越权；防商品/订单/SKU ID 越权。
4. **测试**：正常查/分页/时间窗/店铺不存在/跨租户拒绝/ID 越权/凭证失效/能力未授予/未验证/禁用/限流/超时/PII 脱敏/Secret 不泄露。
5. **交付**：`docs/P2_6_BIZ_ACCEPTANCE.md` + 更新 `API_SPEC` / `SHOPEE_TW_ADAPTER_CONTRACT` / `QA_STRATEGY_PHASE2`。

## 三、实际完成内容（区分实现状态）

### 3.1 已实际实现（可运行、有测试）

| 能力 | 端点 | 说明 |
|---|---|---|
| 商品列表 | `GET /api/v1/stores/{store_id}/products` | `offset`、`page_size`(1..100)、`item_status`(逗号分隔)、`item_id`(精确)、`keyword`(名称或 ID，当前页内)。复用 `ProductService.list_products` |
| 商品详情 | `GET /api/v1/stores/{store_id}/products/{product_id}` | 复用 `ProductService.get_product`；不存在 404 |
| 订单列表 | `GET /api/v1/stores/{store_id}/orders` | `time_range_field`(create_time/update_time)、`time_from`/`time_to`(Unix 秒, **≤15 天**)、`page_size`、`cursor`、`order_status`；未传时间默认最近 15 天 |
| 订单详情 | `GET /api/v1/stores/{store_id}/orders/{order_id}` | 复用 `OrderService.get_order`；**买家 PII 默认脱敏**；不存在 404 |
| 库存列表 | `GET /api/v1/stores/{store_id}/inventory` | 派生分页：先取商品 item_ids（分页/状态），再批量查库存；保留平台原始 id/status |
| 库存详情 | `GET /api/v1/stores/{store_id}/inventory/{item_id}` | 支持 `model_id`；复用 `InventoryService.get_inventory` |
| SKU 查询 | `GET /api/v1/stores/{store_id}/inventory/sku/{sku}` | 复用 `InventoryService.get_stock_by_sku`；未命中 404 |

> 说明：全部为 **GET 只读**；业务路由内**不存在** POST/PUT/DELETE/PATCH（写方法返回 405），未进入 Phase 3。

### 3.2 关键约束落实

- **架构分层**：`app/api/{products,orders,inventory}.py`（Router + Pydantic）→ `app/services/catalog_query_service.py`（只读业务 Service）→ `app/services/shopee_biz_access.py`（org/store/account/credential → `ShopAuthorizationContext` + Adapter）→ `ShopeeShopAdapter`（既有抽象）。Router **不直调** Shopee SDK/Client；业务层只依赖 Adapter 抽象与既有域服务。
- **能力门控（fail-closed）**：`granted_app_permissions`（店铺授权权限快照，来源 `PlatformCredential.scopes`，缺失回退 env `SHOPEE_GRANTED_APP_PERMISSIONS`，默认空=fail-closed）→ `CapabilityRegistry.resolve` 得 `granted_capabilities` 快照；Adapter 入口 `require(capability)` 再次 fail-closed。**未授权/未验证/禁用一律 403 `capability_not_supported`**。
- **多租户**：`TenantContext` 由 SEC-1 实时成员校验产生（org 不来自客户端）；`StoreRepository`（`TenantScopedRepository`）按 org 取店，跨租户 403、不存在 404；所有平台调用绑定该店 `identity.shop_id`，天然限定店铺内，商品/订单/SKU ID 无法跨店。
- **凭证隔离**：Adapter 仅持 `AccessTokenRef`（不透明引用）；明文 token 仅 `ShopeeCredentialProvider` 内部解引用用于签名，**不进 DTO/日志/响应**（响应序列化仅投影声明字段，剔除 `raw`）。
- **PII**：订单收件人默认 `***MASKED***`（Adapter 端脱敏）；BIZ API 不提供未脱敏明文读取参数。
- **Local/CB 无硬编码分支**：`shop_type → Adapter` 用字典元数据映射（`_ADAPTER_CLASSES`），差异由 `CapabilityRegistry` 元数据驱动；复用单一 `BaseShopeeAdapter` 实现。

### 3.3 仅设计 / 尚未实现（如实标注）

- **真实 Shopee Open Platform 调用**：本批低层客户端默认为 `MockShopeeClient`（真实 HTTP 客户端未实现）；真实数据/字段值/限流/错误码 **NOT VERIFIED**。
- **未脱敏订单 PII 读取**：BIZ 只读 API **不暴露** `include_pii` 参数；如需受控明文应走既有审批流（P2.6-003），本批不做。
- **应用层入库/审计**：BIZ 读操作默认不写审计（读操作不做 maker-checker；敏感 PII 导出/删除仍走 P2.6-003 受控路径）。

## 四、代码变更

| 文件路径 | 变更内容 |
|---|---|
| `backend/app/services/shopee_biz_access.py` | **新增**：`TenantContext + store_id → ShopAuthorizationContext + Adapter`；多租户/越权/凭证/能力 fail-closed；领域错误 `BizStoreNotFound/BizStoreNotAuthorized/BizCredentialUnavailable/BizResourceNotFound` |
| `backend/app/services/catalog_query_service.py` | **新增**：只读业务 Service（商品/订单/库存），复用既有域服务；JSON 就绪投影序列化（无 raw/secret，PII 脱敏）；订单时间窗 ≤15 天 |
| `backend/app/api/schemas/biz.py` | **新增**：Pydantic v2 响应模型（分页/商品/订单/库存/SKU） |
| `backend/app/api/schemas/__init__.py` | **新增**：子包 |
| `backend/app/api/biz_deps.py` | **新增**：共享依赖（tenant context、低层客户端、能力矩阵、CatalogQueryService），默认 Mock 客户端/默认 Registry，可被测试覆盖 |
| `backend/app/api/products.py` | **新增**：商品只读路由 |
| `backend/app/api/orders.py` | **新增**：订单只读路由（时间窗） |
| `backend/app/api/inventory.py` | **新增**：库存只读路由（列表/详情/SKU） |
| `backend/app/api/exception_handlers.py` | **修改**：新增 BIZ 领域错误与 `ShopeeAdapterError` 的统一 HTTP 映射（401/403/404/409/422/429/502/503） |
| `backend/app/main.py` | **修改**：注册 products/orders/inventory 路由 |
| `backend/tests/test_biz_api.py` | **新增**：26 项 API 测试（内存 SQLite + Mock 客户端） |

> 未修改任何 Adapter 实现（`backend/app/adapters/**` 保持 P2.6-004 冻结契约不变）；未修改 config.py / 依赖文件。

## 五、技术方案

1. **分层**：Router（Query/response_model 校验）→ `CatalogQueryService`（组装查询、序列化）→ `resolve_biz_access`（身份/凭证/能力解析）→ `ShopeeShopAdapter`（既有抽象，入口 `require(cap)`）。
2. **上下文解析**（`resolve_biz_access`）：`StoreRepository.get` 取店（org 强隔离）→ 校验 `platform==shopee` → 查该店 `PlatformAccount` → 查 `ACCESS_TOKEN` 凭证 → `ShopeeCredentialProvider.validate`（过期/撤销即拒）→ 由 `store.shop_type/region/external_store_id/merchant_id` 构造 `ShopIdentity` → 由凭证 scopes 解析 `granted_app_permissions` → `CapabilityRegistry.resolve` 生成 `granted_capabilities` 快照 → 构造 Adapter（`client + provider + registry`）。
3. **能力三层模型沿用**：平台支持（Registry 元数据）∩ 店铺授权快照（`granted_capabilities`，fail-closed）→ 可执行；Adapter 入口再门控。
4. **错误映射**：BIZ 领域错误（404/409/401）与 Adapter 语义错误（`CapabilityNotSupportedError→403`、`ValidationError→422`、`NotFoundError→404`、`RateLimitError→429`、`TransientError→503`、`AuthenticationError→401`、`UpstreamError→502`）统一在 `exception_handlers` 映射，响应不含内部细节。
5. **只读**：业务路由仅 GET；无写端点、无写方法调用（Phase 3 未进入）。

## 六、测试结果（真实执行）

| 命令 | 结果 |
|---|---|
| `cd backend ; .\.venv\Scripts\python.exe -m pytest tests/test_biz_api.py -q` | **26 passed**（新增 BIZ 全场景） |
| `cd backend ; .\.venv\Scripts\python.exe -m pytest` | **215 passed, 3 skipped**（基线 189 passed/3 skipped + 26 新增；0 failed/error） |
| `.\.venv\Scripts\python.exe -m pytest qa` | **235 passed, 2 skipped**（无回归） |
| `python -c "import app.main"` | 导入通过；实际注册 BIZ 路由 7 条 |

环境：Python **3.13.16**、pytest 8.3.4、FastAPI 0.115.6、pydantic 2.10.4、SQLAlchemy 2.0.36。

**覆盖矩阵（`backend/tests/test_biz_api.py`）**

| 场景 | 用例 |
|---|---|
| 正常查 / 分页 | `test_products_list_and_pagination`、`test_inventory_list` |
| 状态筛选 | `test_products_status_filter_passed_to_adapter`（断言进入 Adapter 请求参数） |
| 名称或 ID 过滤 | `test_products_item_id_filter`、`test_products_keyword_name_filter` |
| 商品详情 / 不存在 | `test_product_detail`、`test_product_detail_not_found_404` |
| 订单列表 / 时间窗 | `test_orders_list_within_window`、`test_orders_time_range_over_15_days_422` |
| 订单详情 / PII 脱敏 | `test_order_detail_pii_masked`、`test_order_detail_not_found_404` |
| 库存详情 / SKU | `test_inventory_item`、`test_inventory_by_sku_and_not_found` |
| 店铺不存在 | `test_store_not_found_404` |
| 跨租户拒绝 | `test_cross_tenant_store_forbidden_403` |
| 店铺未授权 | `test_store_not_authorized_409` |
| ID 越权（跨店/不存在） | `test_product_detail_not_found_404`、`test_order_detail_not_found_404`（绑定 store 上下文，不串店） |
| 凭证失效 | `test_credential_revoked_401` |
| 能力未授予 | `test_capability_not_granted_order_403` |
| 未验证 | `test_capability_unverified_403` |
| 禁用 | `test_capability_disabled_403` |
| 限流 | `test_upstream_rate_limit_429` |
| 超时 | `test_upstream_timeout_503` |
| Secret 不泄露 | `test_no_secret_leak_in_responses` |
| 只读（无写能力） | `test_write_methods_absent`、`test_products_require_auth_401`、`test_products_page_size_validation` |

## 七、未解决问题

- 无阻断项。
- `keyword` 名称过滤为**当前页内**过滤（Shopee `get_item_list` 无服务端名称检索，官方无此参数）；跨页名称检索需上游支持或全量拉取，本批不做。
- 库存列表为**派生的分页**（商品分页 → 批量查库存），非平台独立库存分页接口（官方无独立“库存列表”API）。

## 八、技术风险

- **第三方 API（最高）**：真实 Shopee 全部 **NOT VERIFIED**（无 Partner Key/未联调）；Mock 通过 ≠ 真实联调通过。限流 QPS、错误码明细、TW 站点逐接口可用性均 UNVERIFIED。
- **权限来源设计**：`granted_app_permissions` 取 `PlatformCredential.scopes`（店铺授权快照）或 env `SHOPEE_GRANTED_APP_PERMISSIONS`。这是本批实现口径（Shopee v2 无 OAuth scope 字符串）；默认空=fail-closed。若后续管理端引入独立“店铺能力快照”字段，应改为读取该字段。
- **数据安全 / 多租户**：已服务端解析 org、store 归属校验、ID 绑店；跨租户 403、跨店 404。风险主要在平台侧 ID 语义（同一 item_id 跨店是否复用）——已通过绑定 `shop_id` 调用规避。
- **性能**：库存列表与 `keyword` 名称过滤会额外触发 `get_item_base_info` 批量调用（每页一次），存在额外上游调用成本；真实 QPS 限流下需评估（NOT VERIFIED）。
- **PII**：BIZ 一律默认脱敏，无明文通道；未脱敏读取需走 P2.6-003 审批流（本批不接入）。

## 九、需要 CTO 决策的问题

- 无阻断性决策。可选项：① BIZ 读操作是否需要写访问审计（当前不写，避免读放大审计量）；② 是否对 operator/viewer 之外的读角色做更细粒度限制（当前“认证即读”，与既有 `GET /stores` 一致）；③ `granted_app_permissions` 的管理端配置落点（当前为凭证 scopes/env 回退）。

## 十、下一步建议

- 接入真实 Shopee Sandbox/Partner Key 后补真实联调与限流实测（替换 `get_shopee_client` 为真实 HTTP 客户端）。
- 若 BIZ 需供 MCP 复用，可直接复用 `CatalogQueryService`（同一 Service 层，凭证不外泄）。
- 视需要在管理端固化“店铺能力快照”，替代 scopes/env 回退口径。

## 十一、交付物

- 代码：`backend/app/services/shopee_biz_access.py`、`backend/app/services/catalog_query_service.py`、`backend/app/api/{biz_deps,products,orders,inventory}.py`、`backend/app/api/schemas/**`、`backend/app/api/exception_handlers.py`、`backend/app/main.py`。
- 测试：`backend/tests/test_biz_api.py`（26 项，全部通过）。
- 文档：本文；`docs/API_SPEC.md`（§5.7/§10/§11 增补）、`docs/SHOPEE_TW_ADAPTER_CONTRACT.md`（§14 实现记录）、`docs/QA_STRATEGY_PHASE2.md`（§12 BIZ 覆盖）。
- **NOT VERIFIED**：真实 Shopee Open Platform、真实 MySQL8 / Redis / Celery、Python 3.12（仅 3.13.16 可用）。

---

_（P2.6-BIZ 完：只读 Service + REST API + 26 项测试；未进入 Phase 3，无写能力；真实平台/真实 Infra = NOT VERIFIED。）_
