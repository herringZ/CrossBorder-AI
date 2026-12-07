# CrossBorder AI · 安全设计（SECURITY）

> 状态：阶段 0 **T006** 定稿；Phase1 **P1-003** 增补统一认证中间件与多租户 403；**P1-004** 增补密钥管理（启动 fail-closed、密钥轮换、日志脱敏与防泄漏）；**P1-005** 增补独立审计日志与审批流；**P1-006** 增补 OAuth 安全（state 一次性/绑定会话、redirect 白名单、code 一次性、PKCE 核实、Token 防泄漏与刷新轮换）。涵盖凭证加密、密钥管理、审计、认证/授权、多租户权限校验、审批、OAuth 安全。**P2-002** 增补台湾站买家 PII 合规（详见 [`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)）。
> 唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。

## 1. 安全目标（对应 Brief 第五节）

- Shopee Token **不暴露给 DSH Agent**：Token 仅存在于 Service 层与加密数据库列，Agent 经受控工具间接调用。
- Agent **不直连业务数据库**：所有数据访问经 Service 层，服务端统一做租户校验与审计。
- **多租户服务端校验**：以认证上下文 org 为准，绝不信任客户端传入的租户标识。
- **敏感操作审批**：高风险动作经 `AgentTask` 审批流后执行。
- **平台 API 官方依据**、**禁止编造测试结果**。

## 2. 平台 Token 加密（实现）

- 位置：`backend/app/core/crypto.py` + `backend/app/db/types.py`。
- 算法：对称加密 **Fernet**（AES-128-CBC + HMAC-SHA256，cryptography 库）。
- 实现方式：`EncryptedString(TypeDecorator)` 透明加密——ORM 写入自动加密、读取自动解密；**库内只存密文**。
- 加密后端：`cryptography.fernet.MultiFernet`——加密用当前主密钥（列表首位），解密可回退到旧密钥，支持平滑轮换。
- 使用列：
  - `platform_credentials.secret_value`（access/refresh token），附 `encryption_key_version`
  - `oauth_states.code_verifier`（PKCE），附 `encryption_key_version`
- 单元测试（真实执行，内存 SQLite）：插入明文后直接查库为密文、ORM 读回为明文（见 `tests/test_models.py`、`tests/test_security_hardening.py`）。

## 3. 密钥管理

| 密钥 | 环境变量 | 要求 |
|---|---|---|
| Token 加密主密钥 | `CREDENTIAL_ENCRYPTION_KEY` | 生产由 KMS/密钥系统下发 Fernet key；支持轮换（旧密文需重加密迁移） |
| 旧加密密钥（轮换期） | `CREDENTIAL_ENCRYPTION_OLD_KEYS` | 逗号分隔；仅供 MultiFernet 回退解密，轮换完成后清空 |
| 当前密钥版本号 | `CREDENTIAL_KEY_VERSION` | 与模型 `encryption_key_version` 对应，轮换时递增 |
| 激活码 Hash pepper | `LICENSE_CODE_PEPPER` | 高熵、保密、稳定；更换会导致历史 Hash 失效 |
| JWT 签名密钥（HS256） | `AUTH_JWT_SECRET` | 高熵、保密；缺失则拒绝启动/受保护请求 401（fail-closed） |
| 严格校验开关 | `SECURITY_CONFIG_STRICT` | 默认 true：关键密钥缺失即拒绝启动；仅本地临时调试可 false |
| DB/Redis 口令 | `.env` / 环境变量 | `.env` 不提交，仅提供 `.env.example` 占位 |

- 生成 Fernet key：`python -c "from app.core.crypto import generate_encryption_key; print(generate_encryption_key())"`。
- 缺失 `CREDENTIAL_ENCRYPTION_KEY` 时，加解密函数直接抛错（**fail-closed**，不会退化为明文）。
- 禁止在代码/仓库硬编码任何密钥；`Settings` 从环境注入；密钥字段标注 `repr=False`，不会出现在 `repr(settings)` 中。

## 3.1 启动 fail-closed、密钥轮换与防泄漏（P1-004）

### 3.1.1 启动期 fail-closed 校验
- 位置：`app/core/security_checks.py::validate_security_configuration`，在 FastAPI `lifespan` 启动时调用。
- 必需密钥：`CREDENTIAL_ENCRYPTION_KEY`、`LICENSE_CODE_PEPPER`、`AUTH_JWT_SECRET`（`AUTH_ENABLED=true` 时）。
- 缺失即抛 `SecurityConfigError`，进程**拒绝启动**；报错只列**环境变量名**，不含密钥值。
- 生产环境（`APP_ENV=production`）额外拒绝 `change-me` 等占位值。
- 本地临时调试可 `SECURITY_CONFIG_STRICT=false` 跳过（会在日志记录告警）。

### 3.1.2 密钥轮换方案（Fernet / MultiFernet）
1. 生成新 Fernet key（`generate_encryption_key()`）。
2. 设置 `CREDENTIAL_ENCRYPTION_KEY=<new>`、`CREDENTIAL_ENCRYPTION_OLD_KEYS=<old,...>`（旧密钥保留用于解密）、`CREDENTIAL_KEY_VERSION=<n+1>`。
3. 后台重加密任务：逐条读取 `platform_credentials` / `oauth_states`，读出明文（MultiFernet 用旧 key 解密）→ 用新主密钥重新加密 → 更新 `encryption_key_version`。
4. 全部重加密完成后，从 `CREDENTIAL_ENCRYPTION_OLD_KEYS` 移除旧 key。
> 模型可扩展点：`platform_credentials.encryption_key_version`、`oauth_states.encryption_key_version`（迁移 `0003_encryption_key_version`）用于记录密文版本，便于按版本选择密钥与审计。

### 3.1.3 日志脱敏与防泄漏
- 位置：`app/core/redaction.py`。
- `SecretRedactionFilter`：把日志消息中出现的任意已配置密钥明文替换为 `***REDACTED***`；`configure_logging`/启动时通过 `install_secret_redaction()` 挂到 root handler。
- `Settings` 密钥字段 `repr=False`，避免被日志/异常打印。
- 泄漏扫描：`scan_for_secrets(text, secrets)` 用于测试，断言 `/health/live`、`/api/v1/stores`、`/api/v1/whoami` 响应与日志中均不含密钥明文（见 `tests/test_security_hardening.py`）。
- 约定：Token/Secret/授权码不得进入日志、Prompt、MCP 响应；MCP 工具返回亦不得回显凭证。

## 4. 激活码 / 一次性令牌：只存 Hash

- 位置：`backend/app/security/license.py`。
- 激活码：`HMAC-SHA256(normalize(code), LICENSE_CODE_PEPPER)` → 存 `licenses.code_hash`（UK）。**明文绝不落库**；`verify_activation_code` 用 `hmac.compare_digest` 常量时间校验。
- OAuth `state`：只存 `oauth_states.state_token_hash`（UK），防重放/CSRF；`status` 一次性（pending→consumed）。
- 机器指纹：`license_activations.machine_fingerprint_hash` 只存 Hash。

## 5. 认证与多租户权限校验（服务端强制）

### 5.1 认证中间件（JWT / HS256，P1-003）

- 位置：`backend/app/middleware/auth.py`（纯 ASGI 中间件）、`backend/app/security/{jwt,auth,context,deps,errors}.py`。
- 流程：读取 `Authorization: Bearer <jwt>` → 校验 HS256 签名与 `exp/nbf/iat`（可选 `iss/aud`）→ 产出 **`TokenIdentity`（仅 user_id 可信；org/role 仅提示）** → 由 `get_tenant_context` 经 **SEC-1 实时成员校验**解析权威 `TenantContext` → `request.state.tenant_context` 与 contextvar。
- 身份与租户：**JWT 内 org/role 不作为权威**；org/role 以服务端实时查询 `organization_members`/`organizations` 为准；**绝不接受客户端传入的租户标识**（`X-Organization-Id` 忽略，已加测试）。
- 缺失凭证：中间件放行（公共路由可用），受保护路由由 `get_tenant_context` 依赖返回 **401**；非法/过期/签名错误：**401**（`AUTH_JWT_SECRET` 未配置时 fail-closed 一律 401）。
- 密钥：`AUTH_JWT_SECRET`（环境变量），算法 `AUTH_JWT_ALGORITHM`（默认 HS256）。HS256 为**标准库实现**，未引入新依赖；RS256/完整 JWT 库需引入 PyJWT（交环境任务）。
- 依赖：`get_tenant_context`（必需上下文）、`require_role(*roles)`（RBAC）。

### 5.2 租户强制过滤与状态码

- 位置：`backend/app/security/tenant.py`。
- `TenantContext`：由 **SEC-1 实时成员校验**根据 JWT `user_id` + DB `organization_members`/`organizations` 构造（`organization_id`、`user_id`、`role`），**不来自请求体/查询参数**。
- `assert_tenant_access(ctx, obj)`：对象 `organization_id` 与上下文不一致 → `TenantAccessError`。
- `TenantScopedRepository`：业务 Repository 基类；`list()` 自动追加 `WHERE organization_id = ctx.organization_id`；`get()` 读取后校验归属；`add()` 强制归属当前租户；另提供 `get_scoped()`（严格按租户过滤，跨租户当不存在）。**任何绕过该层的直查都视为越权缺陷。**
- **状态码语义（统一异常处理器 `app/api/exception_handlers.py`）**：
  - `AuthenticationError` → **401**（未认证）
  - `TenantAccessError` / `AuthorizationError` → **403**（跨租户 / 角色不足）
  - 对象不存在 → **404**（与 403 可区分）
- 角色：`owner/admin/operator/viewer`（`organization_members.role`），`require_role()` 做 RBAC 粗粒度控制。

### 5.3 SEC-1 组织成员实时校验（每请求）

- 位置：`backend/app/security/membership.py`（`TokenIdentity` / `resolve_tenant_context` / `MembershipCache`）、`app/security/deps.py::get_tenant_context`、`app/middleware/auth.py`（仅解析身份）。
- 规则：以 JWT `user_id`（`sub`）为**唯一可信身份**；实时查 `organization_members`（user_id+organization_id）+ `organizations.status`，校验成员 `ACTIVE`、`role ∈ {owner,admin,operator,viewer}`、组织 `ACTIVE`；**org/role 以 DB 为准，禁止只信 JWT**。
- **即时生效**：成员被禁用/退组/角色降级后，旧 JWT 下一请求即被拒（默认每次实时查库，无缓存）。
- **缓存（可选）**：`MEMBERSHIP_CACHE_ENABLED`（默认 false）；启用时 `MEMBERSHIP_CACHE_TTL_SECONDS`（默认 30，≤30s），并提供 `membership_cache.invalidate(organization_id,user_id)`；测试覆盖“缓存残留 + 失效后立即拒绝”。
- **失败语义**：未认证 401；成员不存在/禁用/退组/角色无效/组织非激活 403；组织不存在 **404 `organization_not_found`**（与越权可区分）。
- 客户端 `X-Organization-Id` 一律忽略；org 由 token 提示的 org（经成员校验）或唯一 ACTIVE 成员关系解析。

### 5.4 平台凭证与店铺授权服务（P2.6-002-03）

- **平台凭证**：`app/services/platform_credential_service.py::PlatformCredentialService`
  - 加解密复用 `EncryptedString` 列（底层 `core.crypto`），**库内密文**；`get_plaintext_internal()` 仅供服务端内部（刷新）使用。
  - 状态：`connected / expired / invalid / revoked`（`AccountStatus` 扩展 `invalid`）；`expires_at` 判定生效状态；`refresh_precheck()` 返回 `should_refresh/reason`（不含 secret）。
  - **DTO 仅 status/expires_at/rotated_at/encryption_key_version/masked_value，绝不返回明文 Token/Secret**；异常消息不含 token/内部细节。
- **店铺授权状态机**：`app/services/store_authorization_service.py::StoreAuthorizationService`
  - `UNAUTHORIZED → AUTHORIZING → AUTHORIZED → EXPIRED/REVOKED`；EXPIRED/REVOKED 可重授权；`unbind()` 置 `UNAUTHORIZED`；非法流转抛 `InvalidAuthorizationTransition`。
  - DTO 仅 `status/shop_type/has_merchant_id`（不含 merchant_id 明文/凭证）。
- **平台级应用凭证**：`app/services/platform_app_credentials.py::PlatformAppCredentialService`
  - Partner ID/Key 由**平台统一配置**（`SHOPEE_PARTNER_ID`/`SHOPEE_PARTNER_KEY`，`repr=False`），**不要求卖家提供**，与店铺 Token 分离；`get_masked()` 只返回掩码/存在布尔，`require()` 仅内部使用，缺失 fail-closed。
- 租户隔离：PlatformAccount/Store 访问经 `assert_tenant_access`/`TenantScopedRepository`；跨租户 403。
- 说明：`AccountStatus`/`StoreStatus` 新增取值写入既有 VARCHAR 列（`native_enum=False`），**无 schema 变更、无需迁移**。

### 5.5 Token 自动刷新（P2.6-002-05）

- 任务/调度：`app/tasks/token_refresh.py`（`app.tasks.token_refresh`），Celery Beat `token-refresh` 每 30 分钟扫描临期 access token（默认 `TOKEN_REFRESH_ENABLED=false` 不运行）。
- **分布式锁**：`lock:token_refresh:{credential_id}`，Redis `SET NX EX`（`TOKEN_REFRESH_LOCK_TTL_SECONDS` 默认 60s），拿不到跳过本轮（审计 `token.refresh_skipped_locked`）。
- **原子更新**：仅当 `rotated_at` 未变（无并发更新）才写入新 token（`UPDATE ... WHERE id=? AND rotated_at=?`，rowcount==1）；否则 `skipped_stale`，**禁止旧覆盖新**（审计 `token.refresh_skipped_stale`）。
- **失败/退避**：指数退避 `base*2^(attempts-1)`（上限），状态记录于 Redis `refresh:state:{credential_id}`（`refresh_status/failure_reason/attempts/next_retry_at`，避免 DB schema 变更）；`refresh_token` 失效（invalid_grant 等）→ 凭证 `EXPIRED` + 店铺授权 `EXPIRED`（需重授权）。
- **审计**：`token.refresh_success/refresh_failed/refresh_skipped_locked/refresh_skipped_stale`，detail 不含 token 明文。
- 刷新调用经 `Refresher` 协议注入；默认 `UnconfiguredRefresher`（fail-closed，不伪造成功）。**真实 Shopee 刷新、真实 Redis 锁/Beat 触发 = NOT VERIFIED**（无凭证/Redis/Worker）。

## 6. 审计与审批（P1-005）

### 6.1 独立审计日志 `audit_logs`
- 模型：`app/models/audit.py::AuditLog`；服务：`app/services/audit_service.py::AuditService.record(...)`。
- 字段：`organization_id`(可空)、`actor_user_id`、`action`、`object_type/object_id`、`result`(success/failure/denied)、`detail`(JSON, **脱敏**)、`ip_address/user_agent/trace_id`、`created_at`；不可变，与业务表解耦。
- **脱敏**：`sanitize_detail` 将敏感键（token/secret/password/credential/api_key/cookie/code 等）整体替换为 `***REDACTED***`，并抹除已配置密钥明文；禁止凭证进入 detail。
- 约定：所有重要操作（创建/变更/审批/敏感动作）应调用 `AuditService.record`；审计记录只增不改。

### 6.2 审批流 `approval_requests`
- 模型：`app/models/approval.py::ApprovalRequest`（租户级）；服务：`app/services/approval_service.py::ApprovalService`。
- 状态机：`pending → approved / rejected / cancelled`（后三者为终态）；非法流转抛 `InvalidApprovalTransition`（HTTP **409**）。
- 字段：`action`、`object_type/object_id`、`status`、`requested_by_user_id`、`decided_by_user_id`、`requested_at/decided_at/expires_at`、`reason`、`payload`(JSON, 脱敏)。
- 审批动作写审计（approval.create / approval.approved / approval.rejected / approval.cancelled）。
- API（最小框架）：`GET/POST /api/v1/approvals`、`GET /api/v1/approvals/{id}`、`POST /api/v1/approvals/{id}/approve|reject`（审批需 owner/admin）。
- **统一审批入口**：`app/security/approval.py` 提供 `ApprovalGuard.ensure_approved(...)` 与 `@requires_approval(action)` 装饰器——敏感业务方法须携带 `approval_id`，校验审批单已 approved、动作/对象匹配、同租户，否则 `ApprovalRequiredError`（HTTP 403）。
- 说明：本任务仅提供框架与状态机，不实现具体业务动作；业务接入时在方法上标注 `@requires_approval(...)`。

### 6.3 关键表内嵌审计字段（遗留说明）
- `AuditMixin` 为关键表注入：`created_at`、`updated_at`、`created_by_user_id`、`updated_by_user_id`（FK→users，`ON DELETE SET NULL`）。
- 覆盖：organizations、organization_members、licenses、license_activations、stores、platform_accounts、platform_credentials、oauth_states、sync_jobs、sync_cursors、agent_tasks。

### 6.4 台湾站买家 PII 合规（P2-002）

- 位置：模型 `app/models/pii.py::OrderBuyerPII`；服务 `app/services/pii_service.py`；任务 `app/tasks/pii_cleanup.py`；迁移 `0005_buyer_pii`；专项文档 [`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)。
- **独立存储 + 加密**：买家姓名/电话/地址独立表 `order_buyer_pii`，均 `EncryptedString` 加密落库（库内密文）；`encryption_key_version` 支持轮换。
- **保留期限**：`retention_expire_at = collected_at + PII_RETENTION_DAYS(默认90)`；到期由 `PiiRetentionService` 删除或永久去标识化（`deidentify`/`purge`），Celery Beat `app.tasks.pii_cleanup` 每日执行。
  - ⚠️ **90 天规则适用范围未核实**：按“仅 PII、非全部订单业务数据”谨慎实现；必须由官方台湾开发者指南原文确认（见 P2-002 文档 §1，NOT VERIFIED）。
- **不持久化物流标签**：`forbidden_label_columns()` 巡检禁止标签/面单字段；标签只在内存生成，不落库/日志/响应。
- **访问控制 + 审计**：经 `PiiService` + `TenantScopedRepository` 强制租户隔离；跨租户 `get_by_id` → 403；每次 read/export/delete/denied 写 `audit_logs`（不含 PII 明文）。
- **脱敏**：`mask_name/mask_phone/mask_address`。
- **数据主体权利**：`export_subject_pii`（导出）、`delete_subject_pii`（删除并置 purged）。
- 状态：机制已实现并以合成数据单测验证；真实 PII 处理/真实清洗/真实 MySQL/Celery 触发 **NOT VERIFIED**（无凭证/Sandbox/Docker）。

### 6.5 PII 导出/删除权限设计与生产禁用开关（P2-FIX-05）

- **导出/删除 API 权限设计**（SEC-P2，**仅设计未实现**）：仅 `owner/admin`；租户隔离；**二次确认**（confirm+reason+step-up）；**职责分离审批**（申请人≠审批人，复用 `ApprovalService`/`ApprovalGuard`）；全过程写 `audit_logs`（不含 PII 明文）。详见 [`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md)。
- **自动清理生产禁用开关**（已实现）：`PiiRetentionService.run_cleanup` 默认 **disabled**；必须 `PII_CLEANUP_ENABLED=true` **且** `PII_LEGAL_ACK=<法务确认凭据>` 齐备才执行；缺失时 **no-op** + `pii.cleanup_skipped` 审计 + WARN 日志。**严禁在无法务确认时对真实 PII 启用自动清理。**
- 配置：`PII_CLEANUP_ENABLED`(默认 false)、`PII_LEGAL_ACK`(默认空)、`PII_RETENTION_DAYS`(90)、`PII_CLEANUP_MODE`(deidentify)。

## 7. 传输 / 会话 / 容器

- 生产强制 HTTPS（反代终止 TLS）；Cookie `HttpOnly/Secure/SameSite`。
- 后端镜像非 root（uid 10001）运行；依赖固定版本降低供应链漂移。
- MySQL/Redis 默认仅内网/本地暴露。

## 8. 验证状态（如实）

| 项 | 状态 |
|---|---|
| Token 列加密读写（透明加密） | **已验证**（pytest 内存 SQLite：库内密文、ORM 明文） |
| 激活码只存 Hash / 校验 | **已验证**（pytest） |
| 多租户守卫拒绝跨租户 | **已验证**（pytest） |
| 认证中间件 JWT 解析 + TenantContext 注入（state/contextvar） | **已验证**（pytest：whoami 返回 contextvar org） |
| 同租户 200 / 跨租户 403 / 不存在 404 / 缺 token 401 | **已验证**（pytest `test_tenant_isolation.py` 10 项） |
| 客户端伪造租户头无效（org 仅取 token） | **已验证**（pytest） |
| 启动期 fail-closed：缺失关键密钥拒绝启动 | **已验证**（pytest：validate 缺失抛 SecurityConfigError） |
| 生产环境拒绝占位密钥 | **已验证**（pytest） |
| 日志脱敏（密钥明文 → REDACTED） | **已验证**（pytest：filter/handler） |
| 响应/日志泄漏扫描（无密钥明文） | **已验证**（pytest `scan_for_secrets`） |
| 密钥轮换（MultiFernet 旧 key 回退解密） | **已验证**（pytest） |
| 独立审计日志写库 + 脱敏 | **已验证**（pytest：detail 中 token/password 被 REDACTED，密钥明文不落库） |
| 审批状态机 pending/approved/rejected/cancelled + 非法流转 409 | **已验证**（pytest） |
| 审批 API 角色校验 / 跨租户 403 / 不存在 404 | **已验证**（pytest） |
| `@requires_approval` 守卫（未审批拒绝、通过放行、动作不匹配拒绝） | **已验证**（pytest） |
| 密钥经环境变量注入、缺失 fail-closed | **已实现**（缺 key 抛 `EncryptionError` / 认证 401） |
| RS256 / 完整 JWT 库支持 | **未实现**（需引入 PyJWT，交环境任务；Phase1 维持 HS256） |
| 独立审计日志表 / 审批流 API（P1-005） | **已实现并验证**（pytest `test_audit_approval.py`） |
| PII 独立表 + 加密落库（库内密文/ORM 明文） | **已验证**（pytest `test_pii_compliance.py`） |
| PII 脱敏 / 访问控制（跨租户 403）/ 审计 | **已验证**（pytest） |
| 90 天到期清理/去标识化（合成数据） | **已验证逻辑**；真实定时运行 **NOT VERIFIED** |
| 不持久化物流标签（巡检测试） | **已验证**（无标签字段） |
| 90 天规则官方原文适用范围 | **NOT VERIFIED**（官方 SPA 抓不到正文，须回填官方 URL） |
| PII 自动清理生产禁用开关（PII_CLEANUP_ENABLED + PII_LEGAL_ACK 缺一即 no-op + 审计） | **已验证**（pytest） |
| PII 导出/删除 API 权限设计（SEC-P2） | **仅设计**（P2_SECURITY_REVIEW.md），未实现 |
| SEC-1 成员实时校验：JWT role/org 不可信（以 DB 为准） | **已验证**（pytest `test_membership_enforcement.py`） |
| SEC-1 禁用/退组/角色降级即时生效 | **已验证**（pytest） |
| SEC-1 组织不存在 404 / 组织非激活 403 / 伪造 X-Organization-Id 忽略 | **已验证**（pytest） |
| SEC-1 缓存（短 TTL≤30s + 失效，避免残留） | **已验证**（pytest 缓存残留/失效用例） |
| 平台凭证加密落库/解密 + DTO 掩码无明文 | **已验证**（pytest `test_credential_auth_services.py`） |
| 凭证状态/到期判定/刷新前置/非法流转 | **已验证**（pytest） |
| 店铺授权状态机（合法/非法流转/解绑/重授权） | **已验证**（pytest） |
| 平台应用凭证掩码/内部 require/缺失 fail-closed + 与店铺 token 分离 | **已验证**（pytest） |
| Token 刷新：Redis 锁互斥 / 原子更新不覆盖 / 失效→凭证&店铺 EXPIRED / 退避 / 审计无明文 | **已验证逻辑**（pytest `test_token_refresh.py`）；真实 Redis/Beat/Shopee 刷新 **NOT VERIFIED** |
| 真实 MySQL 8 加密列落库 | **未验证**（本机无 MySQL，见迁移说明） |

## 9. OAuth 安全加固（P1-006，实现）

> 位置：`platform/crossborder_oauth/`（平台集成层；复用 P1-003 租户上下文、P1-004 加密接口与阶段 0 `OAuthState/PlatformCredential` 模型，**未改表结构、无迁移**）。
> 详细说明见 [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) 第四部分（§39–§45）。

### 9.1 OAuth State（CSRF / 重放）
- `state_token_hash = HMAC_SHA256(state_secret, raw_state + "\x1f" + session_id)`：**只存 Hash**，原始 state 不落库。
- **绑定会话**：哈希含 `session_id`，回调会话不同即无效。
- **一次性**：条件 `UPDATE ... WHERE status='pending'` 原子置 `consumed`（`rowcount==1` 才成功），并发/重放仅一次成功。
- **有效期**：`expires_at`（默认 600s），过期置 `expired` 并拒绝；回调 redirect 须与创建时绑定值一致。

### 9.2 回调 redirect_uri 白名单
- 规则：绝对地址；`require_https` 下须 https（本地回环例外）；host/URI 命中白名单；**空白名单 fail-closed**，拒绝开放重定向。
- 回调编排**先校验白名单再兑换 code**。

### 9.3 Authorization Code 一次性 + 防回调重放（双层）
- 第 1 层：state 单次消费 → 整段回调重放被拒（`StateConsumedError`）。
- 第 2 层：`SHA-256(code)` 幂等门 → 换 state 复用同 code 被拒（`CodeReplayError`）。
- 生产多实例用 `RedisCodeConsumptionStore`（`SET NX EX`）；该 Redis 实现**未在真实 Redis 验证**。

### 9.4 PKCE 支持性核实
- 结论：**官方文档未明确支持 PKCE**（授权链接仅 partner_id/auth_type/redirect_uri/response_type/state；全文检索无 `code_challenge/code_verifier`）→ 标 **「待验证」**，默认 `pkce_enabled=False`，授权链接默认不发 `code_challenge`。
- 依据：[Authorization and Authentication](https://open.shopee.com/developer-guide/20)、[API calls](https://open.shopee.com/developer-guide/16)。

### 9.5 Token 加密保存与防泄漏 / 刷新
- 加密：`TokenVault` 经 `PlatformCredential.secret_value`（`EncryptedString`，P1-004）加密落库；库内密文、ORM 明文；`crypto.decrypt(库内密文)==明文` 已测。
- 防泄漏：对外仅 `TokenView`/`safe_summary()`（无 secret）；`mask_secret()` 恒 `***`；回调结果 JSON 不含 token 明文；Token 不进日志/提示/MCP 响应。
- 刷新：成功**轮换**保存新 access/refresh（更新 `rotated_at`）；失败**指数退避**并达阈值触发**告警占位**（不含 token）+ 置凭证 `EXPIRED`。

### 9.6 验证状态（P1-006，如实）

| 项 | 状态 |
|---|---|
| state 只存 Hash / 绑定会话 / 一次性 / 过期 / 跨租户 | **已验证**（pytest 26 项中相关用例） |
| redirect 白名单（https/空白名单 fail-closed/回环例外/绑定一致） | **已验证**（pytest） |
| Authorization Code 一次性 + 回调重放拒绝 | **已验证**（pytest） |
| Token 加密落库（P1-004）+ 安全视图无明文 + 跨租户拒绝 | **已验证**（pytest，内存 SQLite） |
| 刷新轮换 + 指数退避 + 告警占位（无 token） | **已验证**（pytest） |
| PKCE 官方支持性 | **待验证**（官方文档未明确；默认不启用） |
| Redis 多实例 code 去重 | **未验证**（无真实 Redis） |
| 真实 Shopee OAuth 联调 / MySQL 加密列落库 | **未验证**（无真实授权/MySQL，仅 Mock） |
