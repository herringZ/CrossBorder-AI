# CrossBorder AI · API 规范（API_SPEC）

> 任务：P2.6-002-07（Backend 主笔，Tech Lead 最终审核）。
> 依据：`docs/P2_6_002_CONTRACT.md` §7。本文与**实际 FastAPI 路由**核对生成（核对方式见 `scripts/ci/check_api_spec.py`）。
> 状态：**真实 Shopee OAuth/API/Token 刷新 = NOT VERIFIED**（无凭证/Sandbox）；部分能力（PII DSR API、标准分页）尚未实现，见 §11。

## 1. 基础约定

| 项 | 说明 |
|---|---|
| Base URL | 由部署决定（本地 `http://127.0.0.1:8000`）；下文路径为绝对路径 |
| 编码 | 请求/响应 `application/json`（UTF-8） |
| 版本 | 路径前缀 `/api/v1`；健康/根路由除外 |
| 认证 | `Authorization: Bearer <JWT>`（HS256），见 §2 |
| 错误结构 | `{"detail": "<不含内部细节的描述>", "code": "<机器码>"}` |

## 2. 认证方式（Bearer JWT / HS256）

- 算法：HS256（标准库实现，无外置 JWT 依赖）；密钥 `AUTH_JWT_SECRET`（缺失时服务 fail-closed，受保护请求 401）。
- Claims：
  - `sub`（**必需**，user_id；唯一可信身份）
  - `org` / `organization_id`（可选，**仅作 org 提示**，仍需 SEC-1 实时校验）
  - `exp/nbf/iat` 必须有效；`iss/aud` 若服务端配置则校验。
- **org 由服务端解析**：忽略客户端 `X-Organization-Id`；最终 org/role 以 `organization_members` + `organizations` 实时校验为准（见 §3）。
- 未携带 token：公共路由（`/`、`/health*`）可用；受保护路由 401。

## 3. 组织与成员权限（SEC-1 实时校验）

- 每受保护请求以 JWT `user_id` 实时查 `organization_members`(user_id+org) + `organizations.status`，要求：成员存在且 `status=ACTIVE`、`role ∈ {owner,admin,operator,viewer}`、组织 `ACTIVE`。
- **禁止只信 JWT 内 role/org**；成员禁用/退组/角色降级后旧 JWT 下次请求即失效（默认无缓存）。
- 缓存（可选，`MEMBERSHIP_CACHE_ENABLED` 默认 false）：短 TTL ≤30s + `invalidate`，避免残留。
- 失败语义：未认证 401；成员无效/禁用/退组/角色不足/组织非激活 **403**；组织不存在 **404 `organization_not_found`**。

## 4. 通用规范

### 4.1 分页
- 约定参数：`limit`（默认 20，最大 **100**）、`offset`（默认 0，≥0）；响应 `{"items":[...], "total": n}`。
- **实现现状**：`GET /api/v1/stores`、`GET /api/v1/approvals` 当前返回全量 `items + total`，尚未接入 limit/offset（后续统一）；契约以本规范为准。

### 4.2 幂等（Idempotency-Key）
- 写操作（当前：`POST /api/v1/stores/{id}/unbind`、`/reauth`）支持 `Idempotency-Key` 请求头。
- 服务端用 Redis `SET NX`（TTL 24h）占用键并缓存响应；同键重复请求返回**同一响应**，不重复执行副作用。
- 无 Redis 时按 fail-closed 处理（生产启用共享存储）。

### 4.3 错误码表
| HTTP | code（示例） | 场景 |
|---|---|---|
| 400 | `invalid_request` / `invalid_redirect_uri` / `state_expired` / `state_not_found` | 参数错误、重定向非法、state 过期/不存在 |
| 401 | `unauthorized` | 未认证/令牌无效/过期 |
| 403 | `forbidden` / `approval_required` | 角色不足、跨租户、成员无效、审批未通过 |
| 404 | `not_found` / `organization_not_found` / `state_not_found` | 资源/组织不存在（与越权区分） |
| 409 | `conflict` / `invalid_transition` / `state_replayed` / `code_replayed` | 状态冲突、非法流转、重放 |
| 422 | `validation_error` | 请求体校验失败（FastAPI 默认） |
| 429 | `rate_limited` | 触发限流（如 PII DSR 设计） |
| 502 | `exchange_failed` / `persist_failed` | 下游/持久化失败（OAuth 回调，不泄露细节） |
| 500/503 | `audit_failed` | 审计写入失败 → fail-closed（敏感操作拒绝执行） |

## 5. 接口清单（与代码一致）

> 实际路由核对结果（`app.routes`）：完整清单见 §10 附录（本批 P2.6-BIZ 新增 7 条只读业务路由）。

### 5.1 元信息 / 健康
| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| GET | `/` | 否 | 服务元信息 |
| GET | `/health/live` | 否 | 存活探针（200） |
| GET | `/health` | 否 | 就绪检查 db/redis/worker；任一失败 **503** |

`/health` 响应：`{"status":"ok|down","service":..,"version":..,"environment":..,"checks":{"db":{status,detail},"redis":..,"worker":..}}`。

### 5.2 身份自省
| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| GET | `/api/v1/whoami` | 是 | 返回 `organization_id,user_id,role,contextvar_organization_id`（org/role 来自 SEC-1 DB 校验） |

### 5.3 店铺管理（Backend）
| 方法 | 路径 | 认证/角色 | 说明 |
|---|---|---|---|
| GET | `/api/v1/stores` | 是（任意） | 当前租户店铺列表 `{"items":[...],"total":n}` |
| GET | `/api/v1/stores/{store_id}` | 是（任意） | 店铺详情；不存在 404；跨租户 403 |
| GET | `/api/v1/stores/{store_id}/authorization` | 是（任意） | 授权状态：`{store_id,status,shop_type,has_merchant_id,updated_at}` |
| POST | `/api/v1/stores/{store_id}/unbind` | 是 | 解绑：撤销/清空该店铺所有平台凭证（REVOKED+secret 置空）→ 店铺 `UNAUTHORIZED` → 审计；支持 `Idempotency-Key`。响应：`{store_id,status:"unauthorized",credentials_revoked,platform_revoke:"NOT_VERIFIED"}` |
| POST | `/api/v1/stores/{store_id}/reauth` | 是 | 重授权：店铺 → `AUTHORIZING`，返回 `{store_id,status:"authorizing",authorize_endpoint:"/api/v1/oauth/authorize",binding:"existing_store",platform_oauth:"NOT_VERIFIED"}`；支持 `Idempotency-Key` |

- `GET /stores/{id}` 当前返回字段：`id, platform, name, external_store_id, region, status`（不返回内部 `organization_id`；`shop_type/merchant_id` 经 authorization 接口暴露）。
- 解绑后凭证**立即不可用**（内部读取抛 `CredentialUnusableError`）；Shopee 官方 revoke **NOT VERIFIED**（不声称平台侧已撤销）。

### 5.4 审批（敏感操作）
| 方法 | 路径 | 认证/角色 | 说明 |
|---|---|---|---|
| GET | `/api/v1/approvals` | 是 | 当前租户审批单列表 `{"items":[...],"total":n}` |
| POST | `/api/v1/approvals` | 是 | 创建审批单（`action, object_type?, object_id?, payload?, expires_at?`）→ 201 `pending` |
| GET | `/api/v1/approvals/{request_id}` | 是 | 审批单详情；不存在 404；跨租户 403 |
| POST | `/api/v1/approvals/{request_id}/approve` | 是（owner/admin） | 审批通过（`{reason?}`）；非终态流转非法 409 |
| POST | `/api/v1/approvals/{request_id}/reject` | 是（owner/admin） | 驳回（`{reason?}`） |

审批单状态：`pending/approved/rejected/cancelled`。

### 5.5 OAuth（Platform，`/api/v1/oauth`）
| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| GET | `/api/v1/oauth/authorize` | 是 | 生成一次性 state（绑定 user+org），返回 `{"authorize_url","state"}`（**不含 token**）；`redirect_uri` 可选（须白名单）；缺 Partner ID/回调 → 400 |
| GET | `/api/v1/oauth/callback` | 是 | 回调：校验 state（一次性/未过期/绑定一致）→ code 一次性 → **Mock** 兑换 → 加密保存 Token → 绑定/更新 Store；返回 `{"store_id","status","mock":true}`。错误：state 非法/过期 400、重放 409、下游 502 |
| GET | `/api/v1/oauth/status` | 是 | 查询 state 状态：`{"state_status","authorized","expires_at"}`；不存在 404 |

> OAuth 为 **Mock**（`MockShopeeTokenExchanger`），真实 Shopee 授权/兑换 **NOT VERIFIED**；`shop_type/merchant_id` 解析当前返回 `unknown/None`（禁止猜测）。

## 5.6 PII 导出/删除受控 API（SEC-P2，P2.6-003）

> 复用 `PiiService`/`ApprovalService`/`ApprovalGuard`/`AuditService`/`TenantScopedRepository`。载体为独立表 `pii_dsr_requests`（迁移 `0007_pii_dsr_requests`）。`{id}` 为 DSR 请求 id，`approval_id` 关联 `approval_requests`。

| 方法 | 路径 | 认证/角色 | 说明 |
|---|---|---|---|
| POST | `/api/v1/pii/export-requests` | owner/admin | 发起导出申请（创建 approval，`pending`）。body `{store_id, external_order_id, reason(必填), scope?}`；`Idempotency-Key` 头幂等。**首次响应返回一次性 `confirm_token` 明文**（仅此一次）。org+store 归属校验；跨租户 store 403 / 店铺或订单不存在 404 |
| GET | `/api/v1/pii/export-requests/{id}` | 任意（脱敏） | 查导出申请状态；跨租户 403 / 不存在 404 |
| POST | `/api/v1/pii/export-requests/{id}/confirm` | owner/admin | 审批通过后二次确认并执行导出。body `{confirm_token}`（**绑定发起人，他人使用 403**）；成功返回一次性 `download_token` 与 `download_url`（短时 ≤15min）。未审批 403、token 无效/过期/非本人 403、`executing` 409、已完成 200 幂等（不再签发下载令牌） |
| GET | `/api/v1/pii/export-requests/{id}/download?token=` | owner/admin | 重新鉴权下载（同租户+token 未过期/未消费）；写 `pii.export_downloaded` 审计；**消费后立即失效**（二次下载 403）。非永久公开 URL。过期/失败态惰性清理临时文件 |
| POST | `/api/v1/pii/deletion-requests` | owner/admin | 发起删除申请（创建 approval，`pending`）；语义同 export，首次返回 `confirm_token` |
| GET | `/api/v1/pii/deletion-requests/{id}` | 任意（脱敏） | 查删除申请状态 |
| POST | `/api/v1/pii/deletion-requests/{id}/confirm` | owner/admin | 审批通过后二次确认并执行删除（置 PII `purged`，清空加密 PII 字段） |

- **maker-checker**：审批走既有 `POST /api/v1/approvals/{id}/approve`；执行前 `ApprovalGuard.ensure_approved` + **申请人==审批人 → 403 且写 `pii.access_denied` 审计**。
- **幂等**：同 `(org, Idempotency-Key)` 重复提交返回同一 DSR；重复 confirm 对 `completed` 返回 200 幂等、对 `executing` 返回 409。
- **状态机**：`pending → approved → executing → completed/failed`；审批通过后 `GET` 反映 `approved`；`pending/approved` 可 `cancelled/expired`；终态不可变（非法流转 409）。
- **审计 fail-closed + 顺序**：审计写入失败 → **503 `audit_failed`**，且不执行任何 PII 操作（先审计成功再执行）；成功审计（export_executed/delete_executed）失败时删除已写明文文件并回滚，**绝不留孤儿文件**。
- **导出明文落盘**：明文仅写入受限私有目录（0700 dir / 0600 file），按 `download_expires_at` 惰性清理，所有失败路径删除临时文件。
- **限流**：按 `(org,user)` 固定窗口，超限 **429 `rate_limited`**（`PII_DSR_RATE_LIMIT_PER_WINDOW`/`..._WINDOW_SECONDS`；默认进程内计数，生产可切 Redis；故障 fail-open）。
- **无明文**：PII 明文仅经一次性受控下载可见；日志/审计 detail/结果摘要/错误信息均不含明文。`confirm_token`/`download_token` 仅存 hash（SHA-256）。
- 角色：operator/viewer 发起/审批/确认/下载均 **403**（可读状态，脱敏）。

## 5.7 商品/订单/库存只读业务 API（P2.6-BIZ）

> 复用既有 Shopee Adapter（`ShopeeShopAdapter`）+ `CapabilityRegistry` + `CredentialProvider` + `TenantContext`；
> 分层：`Router → Schema 校验 → CatalogQueryService → Store/Org 权限校验 → Adapter`。**全部 GET 只读**，无写端点（Phase 3 未进入）。
> 多租户：`store` 必须属当前 org（跨租户 **403**、不存在 **404**）；平台调用绑定该店 `shop_id`，商品/订单/SKU ID 无法跨店。
> 能力门控：`granted_app_permissions`（店铺授权快照，来源 `PlatformCredential.scopes`，缺失回退 env `SHOPEE_GRANTED_APP_PERMISSIONS`，默认空=fail-closed）→ `CapabilityRegistry` → `granted_capabilities`；未授权/未验证/禁用 **403 `capability_not_supported`**。
> PII：订单收件人默认脱敏；本 API 不提供未脱敏明文参数。**真实 Shopee = NOT VERIFIED（Mock）**。

| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| GET | `/api/v1/stores/{store_id}/products` | 是（任意） | 商品列表。Query：`offset`(≥0)、`page_size`(1..100)、`item_status`(逗号分隔,默认 NORMAL)、`item_id`(精确)、`keyword`(名称或 ID，当前页内)。响应 `{items,page:{more,next_offset,total_count,mock}}` |
| GET | `/api/v1/stores/{store_id}/products/{product_id}` | 是 | 商品详情；不存在 404 |
| GET | `/api/v1/stores/{store_id}/orders` | 是 | 订单列表。Query：`time_range_field`(create_time/update_time)、`time_from`/`time_to`(Unix 秒，**≤15 天**，超限 **422**)、`page_size`(1..100)、`cursor`、`order_status`；未传时间默认最近 15 天 |
| GET | `/api/v1/stores/{store_id}/orders/{order_id}` | 是 | 订单详情（买家 PII **默认脱敏**）；不存在 404 |
| GET | `/api/v1/stores/{store_id}/inventory` | 是 | 库存列表（派生分页：商品分页 → 批量查库存）。Query：`offset`、`page_size`(1..100)、`item_status` |
| GET | `/api/v1/stores/{store_id}/inventory/sku/{sku}` | 是 | 按 SKU 查库存；未命中 404 |
| GET | `/api/v1/stores/{store_id}/inventory/{item_id}` | 是 | 库存详情；可选 `model_id` |

- **错误映射**：越权/跨租户 403 `forbidden`；店铺不存在/资源不存在 404 `not_found`；店铺未授权 409 `store_not_authorized`；凭证缺失/失效 401 `credential_unavailable`；能力不满足 403 `capability_not_supported`；参数/时间窗非法 422 `validation_error`；上游限流 429 `rate_limited`；上游超时/抖动 503 `upstream_unavailable`。
- **只读保证**：业务路由仅 GET；POST/PUT/DELETE/PATCH → 405。

## 5.8 MCP 只读工具映射（P2.6-006）

> MCP Server（`mcp/server`）通过**内部只读业务 REST API（本规范 §5.7）**对外提供 6 个 MCP 只读工具；
> 复用同一 Service 层，MCP **不直连 DB、不自带业务逻辑**。组织隔离/店铺权限/PII/能力门控均由后端强制。

| MCP 工具 | 调用的后端 REST | 说明 |
|---|---|---|
| `list_stores` | `GET /api/v1/stores` | 当前租户店铺 |
| `list_products` | `GET /api/v1/stores/{store_id}/products` | 商品列表 |
| `get_product` | `GET /api/v1/stores/{store_id}/products/{product_id}` | 商品详情 |
| `list_orders` | `GET /api/v1/stores/{store_id}/orders` | 订单列表（≤15 天，PII 脱敏） |
| `get_order` | `GET /api/v1/stores/{store_id}/orders/{order_id}` | 订单详情（PII 脱敏） |
| `get_inventory` | `GET /api/v1/stores/{store_id}/inventory/{item_id}` | 库存详情（可选 model_id） |

- **认证**：Agent→MCP 用 Bearer `MCP_TOKEN`；MCP→后端用**服务端凭证** `BIZ_API_TOKEN`（后端 JWT，org 由后端解析）。
  MCP 工具**无 org 参数**，Agent 无法切换租户；店铺归属由后端校验（跨租户 403 / 不存在 404）。
- **返回**：统一结构化信封 `{ok,tool,request_id,source,data|error}`；错误沿用本规范 `code`（not_found/forbidden/...），
  超时映射 `upstream_timeout`；`request_id` 经 `X-Request-Id` 透传用于追踪。
- 工具契约详见 `docs/MCP_TOOLS.md` §12，验收见 `docs/P2_6_006_ACCEPTANCE.md`。**真实 Shopee/MySQL8/Redis = NOT VERIFIED。**

## 6. 店铺授权状态机

```
UNAUTHORIZED ──begin──> AUTHORIZING ──mark_authorized──> AUTHORIZED
                                   └──unbind──> UNAUTHORIZED
AUTHORIZED ──mark_expired──> EXPIRED ──reauth──> AUTHORIZING
AUTHORIZED ──revoke──> REVOKED ──reauth──> AUTHORIZING
任意非 UNAUTHORIZED ──unbind──> UNAUTHORIZED（合法集合内）
```
- 非法流转 → **409 `invalid_transition`**。
- `EXPIRED/REVOKED` 可重新授权（→ AUTHORIZING）。

## 7. Token 生命周期

- **存储**：`platform_credentials.secret_value` 使用 `EncryptedString`（Fernet/MultiFernet）**加密落库**；`encryption_key_version` 记录密钥版本；DTO/响应/日志**绝不返回明文**，仅 `masked_value`（`***末4`）。
- **到期**：`expires_at` 判定 effative status；`refresh_precheck` 返回 `should_refresh/reason`。
- **自动刷新**：Celery Beat `token-refresh`（每 30 分钟，默认 `TOKEN_REFRESH_ENABLED=false`）；Redis 锁 `lock:token_refresh:{credential_id}`（SET NX EX 60s）防并发；**原子更新**按 `rotated_at` 条件写（rowcount==1），禁止旧覆盖新（`skipped_stale`）。
- **失败**：指数退避 + Redis `refresh:state:{id}` 记录 `refresh_status/failure_reason/attempts/next_retry_at`；`refresh_token` 失效 → 凭证 `EXPIRED`、店铺授权 `EXPIRED`（需重授权）。
- **轮换**：MultiFernet（主密钥+旧密钥回退）；轮换后重加密并递增 `encryption_key_version`。
- **审计**：`token.refresh_success/failed/skipped_locked/skipped_stale`（无明文）。
- **真实 Shopee 刷新 = NOT VERIFIED**。

## 8. 平台级应用凭证

- Partner ID/Key 由平台统一配置（`SHOPEE_PARTNER_ID/KEY`，`repr=False`），**不要求卖家提供**，与店铺 Token 分离。
- 对外仅掩码/存在布尔；`require()` 仅服务端内部；缺失 fail-closed。

## 9. 安全限制（强制）

- 响应/日志/审计 detail/MCP 输出**不得包含明文 Token/Secret/PII**；凭证以掩码形式呈现。
- 错误信息不泄露内部细节（不返回堆栈/SQL/密钥/token）。
- 租户隔离：所有租户数据经 `TenantScopedRepository`/`assert_tenant_access`，跨租户 403（按 id）/404（按订单，不泄露）。
- 敏感操作（审批）走 maker-checker；审计写入失败 → fail-closed。

## 10. 附录：实际路由核对（`app.routes`）

| 方法 | 路径 | 处理函数 |
|---|---|---|
| GET | `/` | root |
| GET | `/health/live` | liveness |
| GET | `/health` | health |
| GET | `/api/v1/whoami` | whoami |
| GET | `/api/v1/stores` | list_stores |
| GET | `/api/v1/stores/{store_id}` | get_store |
| POST | `/api/v1/stores/{store_id}/unbind` | unbind_store |
| POST | `/api/v1/stores/{store_id}/reauth` | reauth_store |
| GET | `/api/v1/stores/{store_id}/authorization` | get_store_authorization |
| GET | `/api/v1/approvals` | list_approvals |
| POST | `/api/v1/approvals` | create_approval |
| GET | `/api/v1/approvals/{request_id}` | get_approval |
| POST | `/api/v1/approvals/{request_id}/approve` | approve |
| POST | `/api/v1/approvals/{request_id}/reject` | reject |
| GET | `/api/v1/oauth/authorize` | authorize |
| GET | `/api/v1/oauth/callback` | callback |
| GET | `/api/v1/oauth/status` | oauth_status |
| POST | `/api/v1/pii/export-requests` | create_export_request |
| GET | `/api/v1/pii/export-requests/{dsr_id}` | get_export_request |
| POST | `/api/v1/pii/export-requests/{dsr_id}/confirm` | confirm_export_request |
| GET | `/api/v1/pii/export-requests/{dsr_id}/download` | download_export_request |
| POST | `/api/v1/pii/deletion-requests` | create_deletion_request |
| GET | `/api/v1/pii/deletion-requests/{dsr_id}` | get_deletion_request |
| POST | `/api/v1/pii/deletion-requests/{dsr_id}/confirm` | confirm_deletion_request |
| GET | `/api/v1/stores/{store_id}/products` | list_products |
| GET | `/api/v1/stores/{store_id}/products/{product_id}` | get_product |
| GET | `/api/v1/stores/{store_id}/orders` | list_orders |
| GET | `/api/v1/stores/{store_id}/orders/{order_id}` | get_order |
| GET | `/api/v1/stores/{store_id}/inventory` | list_inventory |
| GET | `/api/v1/stores/{store_id}/inventory/sku/{sku}` | get_inventory_by_sku |
| GET | `/api/v1/stores/{store_id}/inventory/{item_id}` | get_inventory_item |
| POST | `/api/v1/identity/devices/pairing-codes` | create_pairing_code |
| POST | `/api/v1/identity/devices/pair` | pair_device |
| POST | `/api/v1/identity/mcp/token` | issue_mcp_token |
| GET | `/api/v1/identity/orgs` | list_orgs |
| POST | `/api/v1/identity/orgs/{org_ref}/switch` | switch_org |
| GET | `/api/v1/identity/devices` | list_devices |
| POST | `/api/v1/identity/devices/{device_ref}/rotate` | rotate_device |
| DELETE | `/api/v1/identity/devices/{device_ref}` | revoke_device |
| GET | `/api/v1/identity/me` | get_me |

> 自动核对：`python scripts/ci/check_api_spec.py`（校验上述路径/方法存在于 `app.routes` 且本文含对应路径）。

## 11. 未实现 / NOT VERIFIED
- **MCP 只读业务工具（P2.6-006）**：**已实现**（见 §5.8；`list_stores/list_products/get_product/list_orders/get_order/get_inventory`）；经内部只读业务 REST API（§5.7）调用，复用 Service 层。真实后端集成以 **Mock 平台客户端 + SQLite** 验证（`mcp/tests/verify_biz_live.py` 16/16）；**真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。
- **商品/订单/库存只读业务 API（P2.6-BIZ）**：**已实现**（见 §5.7；`backend/tests/test_biz_api.py` 26 项）；真实 Shopee / 真实 MySQL8/Redis 运行 **NOT VERIFIED**（无 Docker/无凭证）。
- **PII 导出/删除受控 API（SEC-P2）**：**已实现**（P2.6-003，见 §5.6；单测覆盖）；真实 MySQL8/Redis 运行 **NOT VERIFIED**。
- **标准分页（limit/offset）**：约定存在，stores/approvals 列表尚未接入。
- **真实 Shopee OAuth / 数据 API / Token 刷新**：Mock，**NOT VERIFIED**（无凭证/Sandbox）。
- **真实 MySQL8 / Redis / Celery Beat 触发**：本机无法真跑，**NOT VERIFIED**（见 runlogs）。
- 店铺 `shop_type/merchant_id` 真实解析（get_shop_info）：**NOT VERIFIED**，当前 `unknown/None`，禁止猜测。

## 12. 多租户身份 API（P2.7-001，TASK-02）

> 契约唯一权威：[`P2.7_IDENTITY.md`](P2.7_IDENTITY.md) §9（冻结 v1）+ [`ADR-0005`](ADR/0005-mcp-multi-tenant-identity.md)/[`ADR-0006`](ADR/0006-device-pairing.md)。前缀 `/api/v1/identity`。
> 原则：**身份=设备凭证→用户；org=服务端 SEC-1 权威解析；Agent 无法传 org/user_id**。响应**不含内部主键**（只回 `org_ref`=organizations.slug / `user_ref` / `device_ref`）。

### 12.1 认证方案
| 方案 | 头 | 用于 |
|---|---|---|
| 用户 JWT | `Authorization: Bearer <user JWT>` | E1/E4/E6/E7/E8，及 E5/E9 |
| 设备凭证 | `Authorization: Device <device_credential>` | E3，及 E5/E9（设备模式） |
| 无认证（body 带码） | — | E2 兑换 |

### 12.2 端点（E1–E9）
| # | 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|---|
| E1 | POST | `/identity/devices/pairing-codes` | 用户 JWT | 生成一次性配对码（明文仅返回一次；201） |
| E2 | POST | `/identity/devices/pair` | 无（body 带 code） | 配对码换设备凭证（secret 仅返回一次；201） |
| E3 | POST | `/identity/mcp/token` | 设备凭证 | 设备凭证换短期用户 JWT + 组织列表（200） |
| E4 | GET | `/identity/orgs` | 用户 JWT | 列出当前用户有效组织（`is_active` 标记） |
| E5 | POST | `/identity/orgs/{org_ref}/switch` | 用户 JWT 或设备凭证 | 切换活动组织（校验成员，返回新 JWT） |
| E6 | GET | `/identity/devices` | 用户 JWT | 列出自己的设备（无 secret） |
| E7 | POST | `/identity/devices/{device_ref}/rotate` | 用户 JWT | 轮换设备凭证（新 secret 仅返回一次） |
| E8 | DELETE | `/identity/devices/{device_ref}` | 用户 JWT | 撤销设备（即时生效） |
| E9 | GET | `/identity/me` | 用户 JWT 或设备凭证 | 当前主体 / 活动组织 / 组织列表 |

### 12.3 身份专用错误码（§9.4）
`invalid_request`(400) · `invalid_pairing_code`(400) · `unauthorized`(401) · `invalid_device_credential`(401) · `device_revoked`(401) · `device_expired`(401) · `forbidden`(403) · `not_a_member`(403) · `device_locked`(403) · `organization_not_found`(404) · `device_not_found`(404) · `pairing_code_replayed`(409) · `device_already_revoked`(409) · `validation_error`(422) · `rate_limited`(429) · `too_many_attempts`(429) · `audit_failed`(503，fail-closed；`identity_unavailable` 为身份密钥缺失的 fail-closed 配置错误)。

### 12.4 用户 JWT claims（`aud=mcp-backend|web`）
`sub`=user_id（唯一可信身份）· `org`=organization_id（**仅提示**，SEC-1 每请求复核）· `role`（**仅提示**）· `dev`=devices.id（MCP 换发时存在，后端逐请求校验设备状态）· `aud` · `typ=user` · `jti` · `iat/nbf/exp`（`exp-iat ≤ 900s`）。
> 带 `dev` 的 token 由 `get_tenant_context` 逐请求校验 `devices.status=active AND expires_at>now` → **撤销/过期即时生效**，不依赖 token 自然过期。

### 12.5 安全边界
- 配对码/设备凭证**只存 HMAC-SHA256(value, pepper)**（`PAIRING_CODE_PEPPER`/`DEVICE_CREDENTIAL_PEPPER`，缺失 fail-closed），明文仅创建时返回一次，不进日志/审计/MCP 输出。
- 配对码原子消费（重放 409）、短 TTL（默认 300s，夹取 [60,600]）、per-client 失败限次（超限 429）。
- 组织列表/切换仅返回用户**有效成员关系**；越权/跨租户/未认证一律拒绝。
- **NOT VERIFIED**：真实 MySQL8 InnoDB 并发原子性、真实 Redis 限流、真实 TLS/反代、真实 DSH 桌面 GUI 配对端到端（本机以 SQLite + 进程内限流验证逻辑）。

---

## 13. P2.8-01 Web 身份生产化（新增）

> 详见 [`P2.8_IDENTITY.md`](P2.8_IDENTITY.md)。以下为对外契约摘要（`/api/v1`）。

### 13.1 认证 `/auth`
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/auth/register` | 邀请制注册：`{email,password,invite_token?,display_name?}` → 访问+刷新令牌 |
| POST | `/auth/login` | `{email,password}` → 令牌；失败限次/锁定（429 account_locked） |
| POST | `/auth/refresh` | `{refresh_token}` → 轮换；重放整族撤销（401 token_revoked） |
| POST | `/auth/logout` | `{refresh_token?}` 撤销 |
| GET | `/auth/me` | 当前用户 + 组织 + 活动组织 |
| POST | `/auth/change-password` | `{current_password,new_password}` → 撤销全部会话 |
| POST | `/auth/password-reset/request` | `{email}` → 202 统一响应（防枚举） |
| POST | `/auth/password-reset/confirm` | `{reset_token,new_password}` |
| POST | `/auth/accept-invite` | 已登录用户 `{invite_token}` |

### 13.2 组织/成员/邀请 `/orgs`
`POST /orgs`、`GET /orgs`、`GET|PATCH|DELETE /orgs/{org_ref}`、
`GET /orgs/{org_ref}/members`、`PATCH|DELETE /orgs/{org_ref}/members/{member_ref}`、
`POST|GET /orgs/{org_ref}/invites`、`DELETE /orgs/{org_ref}/invites/{invite_ref}`。
组织切换沿用 `POST /identity/orgs/{org_ref}/switch`。

### 13.3 访问令牌 claims
`sub`(user_id) · `typ=access`(Web)/`user`(MCP，向后兼容) · `aud=web|mcp-backend` · `iss` · `jti` ·
`epo`(auth_epoch，撤销) · `org`/`role`(仅提示) · `dev`/`dev_ver`(设备与版本) · `iat/nbf/exp`。
**refresh token（`typ=refresh`）不可用于访问**。配置 `AUTH_JWT_ISSUER/AUTH_JWT_AUDIENCE` 后强校验；错误 aud/iss 401。