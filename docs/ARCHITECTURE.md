# CrossBorder AI · 架构设计（ARCHITECTURE）

> 状态：阶段 0（Backend 主笔）。T005 建立工程骨架；**T006 增补领域模型与多租户/共享 Service 边界**。
> 唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。数据库细节见 [`DATABASE.md`](DATABASE.md)，安全见 [`SECURITY.md`](SECURITY.md)。

## 1. 定位与范围

CrossBorder AI 是面向跨境电商卖家的 AI 运营工作台，交付形态为 **DSH Plugin + Web SaaS + CrossBorder Cloud**，首期平台 **Shopee**。

阶段 0（技术验证与工程初始化）仅证明工程可运行、依赖可连通、测试可执行，不实现完整业务功能。

## 2. 总体架构（模块化单体）

```
                   ┌─────────────────────────────┐
   Web SaaS (React/TS)  ──HTTP──▶  FastAPI 后端  │
                   │        (模块化单体, 同进程)   │
   DSH Agent ──MCP──▶  Remote MCP Server ──┐     │
                   │                     ▼     │
                   │              Service 层（Web/MCP 共用）│
                   └──────────────┬──────────────┘
                                  │ SQLAlchemy 2
                        ┌─────────┴──────────┐
                        ▼                    ▼
                     MySQL 8              Redis 7
                                     （缓存 / Celery broker）
                                  │
                              Celery Worker
```

约束（对应 Brief 第五节）：
1. 第一阶段**模块化单体**，不拆微服务。
2. **不使用 Kubernetes**，本地用 Docker Compose 编排。
3. **不修改 DSH 源码**，扩展通过 Plugin / MCP / Skills。
4. **Shopee Token 不暴露给 DSH Agent**。
5. **Agent 不得直接访问业务数据库**，只能经 Service 层。
6. **Web 与 MCP 共用同一 Service 层**，避免逻辑分叉。
7. 所有租户数据必须经**服务端权限校验**。
8. **敏感操作必须有审批机制**。
9. 所有平台 API 必须有**官方文档或真实验证依据**。
10. **禁止编造测试结果**。

## 3. 后端分层

```
backend/app/
├── main.py            # FastAPI 应用装配（路由注册、日志）
├── core/              # 横切关注点
│   ├── config.py      # pydantic-settings 配置单例（含密钥环境变量）
│   ├── logging.py
│   └── crypto.py      # 对称加密（Fernet）
├── db/                # SQLAlchemy 2 基础设施
│   ├── base.py        # Declarative Base + 命名约定
│   ├── session.py     # engine / sessionmaker / get_db 依赖
│   └── types.py       # EncryptedString（透明加密列）
├── models/            # 领域模型（T006，12 张表）
│   ├── enums.py       # 领域枚举
│   ├── mixins.py      # Timestamp/Audit/Tenant Mixin
│   └── *.py           # user/org/license/store/platform/oauth/sync/agent_task/audit/approval
├── security/          # 安全基建
│   ├── license.py     # 激活码 Hash
│   ├── tenant.py      # 多租户权限校验基类（TenantScopedRepository）
│   ├── jwt.py         # HS256 JWT 校验（标准库）
│   ├── auth.py        # Bearer token -> TenantContext
│   ├── context.py     # 请求级 TenantContext contextvar
│   ├── deps.py        # FastAPI 依赖 get_tenant_context / require_role
│   ├── approval.py    # 敏感操作审批守卫（requires_approval 装饰器）
│   └── errors.py      # AuthenticationError / AuthorizationError
├── middleware/
│   └── auth.py        # 统一认证中间件（注入 TenantContext）
├── repositories/      # 租户隔离 Repository（StoreRepository）
├── redis_client.py    # Redis 客户端单例
├── celery_app.py      # Celery 应用 + 测试任务
├── services/          # 业务服务层（Web/MCP 共用）
│   ├── health.py      # DB/Redis/Worker 健康检查
│   ├── store_service.py  # 店铺只读（租户隔离）
│   ├── audit_service.py  # 审计记录（脱敏）
│   └── approval_service.py  # 审批单状态机
└── api/               # HTTP 路由（薄控制器，调用 services）
    ├── health.py
    ├── authz.py       # /api/v1/whoami
    ├── stores.py      # /api/v1/stores
    ├── approvals.py   # /api/v1/approvals
    └── exception_handlers.py  # 401/403/409 统一映射
```

分层规则：
- `api/` 只做参数校验与响应组装，**业务逻辑下沉到 `services/`**。
- `models/` 只表达持久化结构；业务查询经 `security.tenant.TenantScopedRepository` 强制租户过滤。
- `db/` 仅提供会话/类型基础设施。
- MCP Server（由 DSH 任务另建）**复用同一 `services/` 层**，不重复实现业务逻辑。

## 3.1 领域模型与多租户边界（T006）

- 12 个核心模型：`User / Organization / OrganizationMember / License / LicenseActivation / Store / PlatformAccount / PlatformCredential / OAuthState / SyncJob / SyncCursor / AgentTask`（ER 与字段见 [`DATABASE.md`](DATABASE.md)）。
- 租户边界：`Organization` 为租户根，租户级表统一带 `organization_id`（`TenantMixin`）。
- **服务端强制校验**：`TenantContext` + `assert_tenant_access()` + `TenantScopedRepository`；客户端传参不得决定 org。
- 凭证安全：`PlatformCredential.secret_value` 经 `EncryptedString` 加密落库；激活码/state/指纹只存 Hash（见 [`SECURITY.md`](SECURITY.md)）。
- 审计：关键表 `AuditMixin`；敏感操作以 `AgentTask.requires_approval` 表示审批前置。

## 3.2 Web 与 MCP 共用 Service 层

```mermaid
flowchart LR
    Web[Web SaaS / React] -->|HTTP| API[FastAPI api/]
    DSH[DSH Agent] -->|MCP tools| MCP[Remote MCP Server]
    API -->|调用| SVC[Service 层]
    MCP -->|调用| SVC
    SVC -->|TenantScopedRepository| DB[(MySQL 8)]
    SVC -->|cache/broker| REDIS[(Redis)]
```

- 两条入口（Web HTTP、MCP 工具）**只做协议适配**，统一调用 `services/`。
- 认证/租户上下文由各自入口构造为 `TenantContext` 后传入 Service；Service 内部不做协议判断。
- Agent 通过 MCP 工具访问业务数据，**不得直连数据库、不得接触 Token 明文**。

## 3.3 认证中间件与多租户请求链路（P1-003 + SEC-1 实时成员校验）

```mermaid
flowchart LR
    REQ[HTTP 请求] --> MW[AuthMiddleware]
    MW -->|Authorization: Bearer JWT| VERIFY[verify HS256]
    VERIFY -->|ok| ID[TokenIdentity: user_id（org/role 仅提示）]
    VERIFY -->|invalid| E401[401]
    ID --> DEP[get_tenant_context 依赖]
    DEP --> MEM[SEC-1 实时查 organization_members + organizations]
    MEM -->|成员/角色/组织无效| E403[403]
    MEM -->|组织不存在| E404[404 organization_not_found]
    MEM --> CTX[权威 TenantContext -> request.state + contextvar]
    CTX --> SVC[Service]
    SVC --> REPO[TenantScopedRepository —— WHERE organization_id = ctx]
    REPO -->|跨租户存在| E403
```

- **统一入口**：`app/middleware/auth.py`（纯 ASGI）解析 `Authorization: Bearer <jwt>`，校验 HS256 签名与 `exp/nbf/iat/iss/aud`，只产出 `TokenIdentity(user_id)`（org/role 仅作提示）；缺失 token 放行公共路由，受保护路由由依赖拦截。
- **SEC-1 实时成员校验**：`app/security/membership.py` + `get_tenant_context` 在**每个受保护请求**以 JWT `user_id` 为唯一可信身份，实时查 `organization_members`(user_id+org) 与 `organizations.status`，校验成员 `ACTIVE`、角色有效、组织 `ACTIVE`；**org/role 以 DB 为准**，禁止只信 JWT。
- **即时生效**：成员禁用/退组/角色降级后旧 JWT 下次请求即拒绝（默认每次实时查库）。
- **缓存（可选）**：`MEMBERSHIP_CACHE_ENABLED`（默认关闭）；启用时短 TTL `MEMBERSHIP_CACHE_TTL_SECONDS`（默认 30s，≤30）且提供 `membership_cache.invalidate(org,user)`，避免禁用后权限残留。
- **失败语义**：未认证 401；成员无效/禁用/退组/角色不足/组织非激活 403；组织不存在 404（`organization_not_found`，与越权可区分）。
- **强制租户过滤**：`TenantScopedRepository` 的 `list()` 自动 `WHERE organization_id = ctx`；`get()` 读取后校验归属。
- 新增 API：`GET /api/v1/whoami`（身份自省）、`GET /api/v1/stores`、`GET /api/v1/stores/{id}`（租户隔离示例）。
- 说明：JWT 校验为 HS256 标准库实现（无新增依赖）；RS256 留 Phase2。

## 3.4 审计日志与审批流（P1-005）

```mermaid
flowchart LR
    OP[重要/敏感操作] --> AUD[AuditService.record]
    AUD --> ALOG[(audit_logs 脱敏)]
    OP --> GUARD{@requires_approval}
    GUARD -->|缺少/未通过审批| E403[403 ApprovalRequired]
    GUARD -->|approved 且动作/对象匹配| EXEC[执行动作]
    EXEC --> AUD
    REQ[创建审批单] --> APPR[(approval_requests pending)]
    APPR -->|owner/admin approve/reject| STATE[状态流转 + 审计]
```

- 独立审计表 `audit_logs`（不可变）：`AuditService` 统一写入，`detail` 自动脱敏（敏感键 + 密钥明文）。
- 审批表 `approval_requests`：`ApprovalService` 管理 `pending/approved/rejected/cancelled` 状态机，流转写审计；非法流转 409。
- 统一审批入口：`app/security/approval.py` 的 `ApprovalGuard` 与 `@requires_approval(action)` 装饰器，为后续敏感业务预留（本阶段仅框架）。
- API：`/api/v1/approvals`（列表/创建/查看/approve/reject，审批需 owner/admin）。
- 详见 [`SECURITY.md`](SECURITY.md) §6 与 [`DATABASE.md`](DATABASE.md) 表字典 13/14。

## 3.5 OAuth 安全层与回调链路（P1-006）

- **位置**：`platform/crossborder_oauth/`（平台集成层；复用 `app.core.crypto`（P1-004）、`app.security.tenant`（P1-003）与阶段 0 `OAuthState/PlatformAccount/PlatformCredential` 模型；**未改 backend、未改表结构、无迁移**）。
- **边界**：当前为**服务层实现**，由后续把 OAuth 回调路由接入 `backend/app/api/` 的任务调用（遵循 Web/MCP 共用同一 Service 层）；本任务**未新增 HTTP 路由**。
- **回调链路**：

```mermaid
flowchart LR
    CB[OAuth 回调<br/>state/code/redirect_uri/session] --> RW[redirect_uri 白名单校验]
    RW --> ST[state 校验<br/>绑定会话 + 原子单次消费]
    ST --> CD[Authorization Code 一次性消费]
    CD --> EX[Code 兑换<br/>MockShopeeTokenExchanger]
    EX --> TV[Token 加密保存<br/>P1-004 EncryptedString]
    TV --> SV[安全视图<br/>无 token 明文]
```

- **安全点**：state 只存 HMAC 哈希/绑定会话/一次性/有效期；redirect 白名单 fail-closed；code 双层去重（state 单次 + code 幂等）；PKCE 官方未明确→**待验证，默认关闭**；Token 加密落库、不进日志/提示/MCP；刷新轮换 + 指数退避 + 告警占位。
- 详见 [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §39–§45、[`SECURITY.md`](SECURITY.md) §9。

## 3.5 台湾站 PII 合规（P2-002）

- 模型：`app/models/pii.py::OrderBuyerPII`（买家 PII 独立表，PII 列 `EncryptedString` 加密；`retention_expire_at`/`status`）。
- 服务：`app/services/pii_service.py`（加密读取、脱敏、访问控制+审计、导出/删除、到期清理）；Repository：`app/repositories/pii.py`。
- 定时：Celery Beat `app.tasks.pii_cleanup`（每日 03:00）到期删除/永久去标识化。
- 迁移：`0005_buyer_pii`。
- 约束：不持久化含 PII 的物流标签；90 天仅作用于 PII，不连带删除订单业务数据（官方原文适用范围 **NOT VERIFIED**，见 [`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)）。
- **生产禁用自动清理（P2-FIX-05，已实现）**：`PiiRetentionService.run_cleanup` 默认禁用，需 `PII_CLEANUP_ENABLED=true` + `PII_LEGAL_ACK` 齐备才执行；缺失则 no-op + `pii.cleanup_skipped` 审计 + WARN。
- **导出/删除权限设计（SEC-P2，仅设计）**：owner/admin + 租户隔离 + 二次确认 + 申请人≠审批人审批流 + 审计，见 [`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md)。
- **shop_type 模型设计（仅设计）**：Store 增加 `shop_type`(local/cross_border) 与 capabilities 抽象，见 [`SHOPEE_TW_DATA_MODEL.md`](SHOPEE_TW_DATA_MODEL.md)（未实现商品/订单同步）。

## 3.6 平台凭证与店铺授权服务（P2.6-002-03）

- 服务：`app/services/platform_credential_service.py`（token 加密存取/状态/到期/刷新前置，DTO 掩码无明文）、`app/services/store_authorization_service.py`（店铺授权状态机 UNAUTHORIZED→AUTHORIZING→AUTHORIZED→EXPIRED/REVOKED）、`app/services/platform_app_credentials.py`（平台级 Partner ID/Key，卖家不提供，与店铺 token 分离）。
- Repository：`app/repositories/platform_credential.py`（TenantScopedRepository）。
- 模型：`PlatformCredential`（`EncryptedString` 加密、`encryption_key_version`）、`Store`（`shop_type`/`merchant_id`）；`AccountStatus` 扩展 `invalid`，`StoreStatus` 扩展 `authorizing/authorized/expired/revoked`（VARCHAR，无 schema 变更）。
- 安全：DTO/日志/响应绝不含明文 Token/Secret；跨租户经 `assert_tenant_access`/TenantScopedRepository 403。

## 3.7 多租户身份与设备配对（P2.7-001，TASK-02）

- **决策（ADR-0005/0006）**：用户身份 ⟂ 组织（`users` 无 `organization_id`；一用户多组织经 `organization_members`）；**org 权威在 DB（SEC-1）**；MCP 不再用固定 `BIZ_API_TOKEN`，改为「**设备凭证 → 短期用户 JWT**」。
- **信任模型**：Agent/LLM 完全不可信；MCP Server 半可信（持设备凭证，但不得决定 org/role）；Backend 每请求 SEC-1 复核 + 设备状态校验。工具 schema **无 org/user_id 入参**。
- **组件**：
  - 模型 `app/models/device.py`（`Device` / `DevicePairingCode`；用户级跨租户，不套 `TenantMixin`）。
  - 服务 `app/services/identity_service.py`（配对码/设备凭证 HMAC 生成与校验、原子消费、限次、组织切换、设备撤销/轮换、签发用户 JWT）。
  - 工具 `app/security/identity_tokens.py`（HMAC/高熵生成/opaque ref）、`identity_errors.py`（身份错误码）、`identity_deps.py`（用户 JWT / 设备凭证主体解析）。
  - API `app/api/identity.py`（E1–E9，前缀 `/api/v1/identity`）。
- **即时撤销**：MCP 换发的用户 JWT 携带 `dev` claim；`get_tenant_context` 对带 `dev` 的 token **逐请求**校验 `devices.status=active AND expires_at>now`，撤销/过期最迟下一请求即 401（不依赖 token 15 分钟自然过期）。
- **审计 fail-closed**：创建码/配对/签发 token/切换/轮换/撤销等授予性动作审计失败 → 回滚 → 503。
- **最小暴露**：响应只回 `org_ref`(slug)/`user_ref`/`device_ref`；配对码/设备 secret 明文仅返回一次、绝不落库/日志；使用 `PAIRING_CODE_PEPPER`/`DEVICE_CREDENTIAL_PEPPER`（启动期 fail-closed 必填）。
- 详见 [`P2.7_IDENTITY.md`](P2.7_IDENTITY.md)、[`ADR-0005`](ADR/0005-mcp-multi-tenant-identity.md)、[`ADR-0006`](ADR/0006-device-pairing.md)。

## 4. 运行拓扑（Docker Compose）

| 服务 | 镜像 | 作用 | 端口 |
|---|---|---|---|
| `mysql` | mysql:8.0 | 业务数据库（utf8mb4） | 3306 |
| `redis` | redis:7-alpine | 缓存 + Celery broker/result | 6379 |
| `backend` | backend/Dockerfile (python:3.12-slim) | FastAPI 服务 | 8000 |
| `worker` | 同 backend 镜像 | Celery worker | — |

依赖顺序由 `healthcheck` + `depends_on: condition: service_healthy` 保证。

## 5. 健康检查契约

| 端点 | 语义 | 说明 |
|---|---|---|
| `GET /health/live` | 存活探针 | 进程存活即 200 |
| `GET /health` | 就绪检查 | 检查 `db` / `redis` / `worker`，任一失败返回 **503** |

`/health` 响应示例：

```json
{
  "status": "ok",
  "service": "CrossBorder AI Backend",
  "version": "0.1.0",
  "environment": "development",
  "checks": {
    "db":     {"status": "ok", "detail": "SELECT 1 成功"},
    "redis":  {"status": "ok", "detail": "PING -> PONG"},
    "worker": {"status": "ok", "detail": "worker 在线: celery@xxx"}
  }
}
```

## 6. 待补充（后续任务）

- ✅ 领域模型与多租户隔离（T006）→ 见 [`DATABASE.md`](DATABASE.md)。
- ✅ 统一认证中间件与多租户隔离 403（P1-003，见 §3.3）。
- ✅ 审计日志与审批流（P1-005，见 §3.4）。
- ✅ 台湾站 PII 合规（P2-002，见 §3.5）。
- PII 导出/删除受控 API（SEC-P2）——仅设计，见 [`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md)，待后续实现。
- `shop_type`（Local/Cross Border）模型落地——仅设计，见 [`SHOPEE_TW_DATA_MODEL.md`](SHOPEE_TW_DATA_MODEL.md)，未实现商品/订单同步。
- MCP Server 接入与工具注册（T002，由 DSH Agent 主笔）。
- Shopee 同步引擎与 OAuth（Platform Agent）：OAuth 安全层已落地于 `platform/crossborder_oauth/`（P1-006，见 §3.5）；HTTP 回调路由接线与同步引擎待后续。
- Service 层业务实现（订单/商品同步、店铺管理）——阶段 0 不实现。

---

## 7. P2.8-01 身份生产化（增量架构）

- **认证分层**（沿用既有，不重构）：`middleware/auth.py` 解析身份 → `Security/auth.py` 校验 JWT（iss/aud/typ/jti/epo/dev_ver）→
  `security/deps.py::get_tenant_context` 每请求 SEC-1 实时成员校验 + 设备状态/版本校验 + `auth_epoch` 会话撤销校验。
- **服务**：`services/auth_service.py`（注册/登录/刷新/登出/改密/密码重置/令牌签发）、
  `services/organization_service.py`（组织 CRUD/成员/邀请）；路由 `api/auth.py`、`api/organizations.py`。
- **会话撤销**：`users.auth_epoch` 递增即令含旧 `epo` 的访问令牌失效（多实例一致，读 DB）。
- **设备轮换即时性**：访问令牌含 `dev_ver`；`validate_device_for_token` 逐请求比对 `devices.credential_version`，
  轮换后在途 JWT 立即 401，不依赖 900s TTL。
- **限流 fail-closed**：`auth_rate_limit` 支持 `AUTH_RATE_LIMIT_BACKEND=redis`，限流器故障即拒绝（503）。
- **数据最小暴露**：组织/成员端点只返回 `org_ref`/`member_ref`/`user_ref`，不回内部主键/secret。