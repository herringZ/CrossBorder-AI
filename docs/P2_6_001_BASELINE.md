# CrossBorder AI · P2.6-001 现有工程审查与实现基线（Tech Lead 报告）

> 阶段：Phase 2.6（SaaS Core Implementation）第一步 —— 仅审查与规划，**未启动 P2.6-002~006**。
> 基线：HEAD `8c005cf`（工作树 clean）；`pytest qa`=94 passed、`pytest backend`=53 passed/3 skipped。
> 复核命令见 §11。**本报告完成即暂停，等待 CTO 确认实现边界后再启动业务实现。**

---

## 1. 当前数据库模型清单（15 张业务表 + alembic_version）
来源：`backend/app/models/__init__.py` + 各模型文件；迁移链 `0001…0005`（head=`0005_buyer_pii`）。

| 表 | 模型 | 关键字段/说明 | Mixin |
|---|---|---|---|
| organizations | Organization | name, slug, status, plan（租户根） | Audit |
| organization_members | OrganizationMember | user_id, role, status, invited_by, joined_at | Tenant+Audit |
| users | User | 用户主体 | Audit |
| license / license_activations | License, LicenseActivation | 激活码仅存 HMAC Hash | Tenant+Audit |
| stores | Store | platform, name, **external_store_id**, region, status；**无 shop_type / 无 merchant_id 列** | Tenant+Audit |
| platform_accounts | PlatformAccount | store_id(FK), account_type, external_account_id, status | Tenant+Audit |
| platform_credentials | PlatformCredential | credential_type, **secret_value(EncryptedString)**, encryption_key_version, expires_at, scopes, rotated_at, status | Tenant+Audit |
| oauth_states | OAuthState | state_token_hash(仅Hash), code_verifier(加密), status, consumed_at, expires_at | Tenant+Audit |
| sync_jobs / sync_cursors | SyncJob, SyncCursor | 同步任务/游标 | Tenant+Audit |
| agent_tasks | AgentTask | requires_approval, approved_by 等 | Tenant+Audit |
| audit_logs | AuditLog | 操作者/组织/对象/动作/结果/ip/ua/trace_id（**应用层 append-only；DB 级防篡改未实现**） | — |
| approval_requests | ApprovalRequest | action/object/status/requested_by/decided_by/reason/payload（状态机） | Tenant+Audit |
| order_buyer_pii | OrderBuyerPII | PII 加密字段, retention_expire_at, status, encryption_key_version | Tenant+Audit |

Mixin：`TenantMixin(organization_id)`、`AuditMixin(created_by/updated_by/时间)`、`TimestampMixin`、`EncryptedString`(Fernet/MultiFernet)。

## 2. 已有 API 清单（`backend/app/api/*` 注册于 `main.py`）
| 方法/路径 | 说明 | 鉴权 |
|---|---|---|
| GET `/health/live`, GET `/health` | 存活/就绪（db/redis/worker） | 公共 |
| GET `/api/v1/whoami` | 回显 TenantContext（state+contextvar） | 需认证 |
| GET `/api/v1/stores` / `/{store_id}` | 店铺**只读**列表/详情（租户过滤、越权 403、不存在 404） | 需认证 |
| GET/POST `/api/v1/approvals`、GET `/{id}`、POST `/{id}/approve`、POST `/{id}/reject` | 通用审批（创建/查询/审批/驳回，终态不可逆） | 需认证 + 角色 |

> **注意**：以上均无 `/api/v1` 页面级/业务级写接口；店铺为只读 Mock/空库。**无 docs/API_SPEC.md（缺失，需补）**。

## 3. 认证与租户隔离现状
- 统一认证中间件 `app/middleware/auth.py`（纯 ASGI，Bearer JWT HS256，验 exp/nbf/iat/iss/aud）；构造 `TenantContext` 注入 `request.state`+`contextvar`；`app/security/{context,jwt,auth,deps}`。
- org **仅取自 JWT claims**（不信任客户端租户头；已测伪造 `X-Organization-Id` 无效）。
- 越权：`TenantAccessError/AuthorizationError→403`、`AuthenticationError→401`、不存在→404（`exception_handlers`）。
- Repository：`TenantScopedRepository`（`assert_tenant_access`/`get_scoped`）强制 `organization_id` 过滤。
- **缺口**：每请求**未回查 `organization_members`**（SEC-1：成员禁用/角色变更/退组后旧 JWT 仍有效）；无统一「成员+角色」服务端校验中间件。

## 4. Token 管理现状
- 加密：`EncryptedString` + `core/crypto.py`（MultiFernet，密钥来自 `CREDENTIAL_ENCRYPTION_KEY`，旧密钥 `CREDENTIAL_ENCRYPTION_OLD_KEYS`，`encryption_key_version`）。
- 启动 fail-closed：`core/security_checks.py`（缺 `CREDENTIAL_ENCRYPTION_KEY/LICENSE_CODE_PEPPER/AUTH_JWT_SECRET` 拒绝启动）。
- 平台凭证落库：`PlatformCredential`（access/refresh token 加密存储，expires_at/scopes/rotated_at/status）。
- OAuth 服务层：`platform/crossborder_oauth/*`（state/redirect/code_store/tokens/refresh/exchange/pkce/callback）已单测 26 通过。
- **缺口**：①**无 Celery Token 刷新任务**（beat 仅 `pii-cleanup-daily`；`refresh.py` 未接调度/并发锁）；②**无 OAuth HTTP 路由**（回调/授权未接线到 FastAPI）；③无授权状态机文档化（有 status 字段但无状态迁移服务）；④无用户解绑/重授权 API。

## 5. Approval / Audit 现状
- 审批：`approval_requests` 表 + `ApprovalService`（pending→approved/rejected/cancelled，非法流转 409，流转写审计）+ `ApprovalGuard`/`@requires_approval` + `api/approvals.py`。
- 审计：`audit_logs` 表 + `AuditService.record` + `sanitize_detail`（敏感键 REDACTED）；PII/审批流转均写审计。
- **缺口**：①**AUD-1 未实现**：audit_logs 仅应用层 append-only，无 DB 级防篡改（无触发器/独立角色）；②SEC-P2 的 PII 导出/删除 API 未实现（仅设计，见 P2_SECURITY_REVIEW/ADR-0003）。

## 6. 尚未实现的功能（P2.6 范围）
1. 店铺授权管理闭环：绑定/解绑/重授权 API、授权状态机服务、OAuth 回调路由。
2. Token 自动刷新调度（Celery Beat + 并发锁 + 失败状态）。
3. 每请求 membership/角色校验（SEC-1）。
4. SEC-P2 PII 导出/删除 API（导出文件访问期限+下载审计、二次确认、maker-checker 已在设计）。
5. audit_logs DB 级防篡改（AUD-1）。
6. Shopee Adapter 代码（认证/Shop/Product/Order/Inventory/Logistics/Webhook）+ Capability Registry + DTO + Mock Client（仅契约与 ADR-0004 存在）。
7. **业务只读 API（Product/Order/Inventory/Store 业务查询）**（供 Web + MCP 共用）——任务书未单列，见 §9 决策。
8. MCP 业务只读工具（store_list/product_*/order_*/inventory_query/sync_job_status）。
9. `docs/API_SPEC.md`（尚不存在）。
10. store.shop_type 列（P2.5-004 设计草案，迁移未应用）。

## 7. 设计与当前代码不一致 / 差距
| 设计 | 代码现状 | 差距 |
|---|---|---|
| ADAPTER_CONTRACT / ADR-0004（能力驱动 Adapter） | 无 `backend/app/adapters/**` | 全未实现 |
| store.shop_type + capabilities（P2.5-004 数据模型草案 0006） | Store 仅 region/status/external_store_id | 无 shop_type 列/无迁移 |
| SEC-P2 API 契约 / ADR-0003 | 无 `/pii/*` 路由、无导出文件存储 | 未实现 |
| QA SP2-M01~M10 矩阵 | 用例未实现 | 待实现 |
| Token 刷新（P2.5/P2_PLAN） | 仅 service 层，无 beat/锁 | 未接线 |
| audit 防篡改（AUD-1） | 仅应用层 | DB 层未做 |
| Adapter 能力 `verification_status/enabled` | 无 registry | 未实现 |
| API 规范 | 无 API_SPEC.md | 缺失 |

## 8. Phase 2.6 依赖图 / Agent 分工 / 预计修改文件
```
P2.6-001 (基线, 本报告, Tech Lead)
      │
      ▼
P2.6-002 (多租户授权与凭证管理, Backend+Platform)   ← 基础
      ├──► P2.6-003 (SEC-P2 安全 API, Backend+QA)   （依赖 002 的 org/store 授权 + approval/audit）
      ├──► P2.6-004 (Shopee Adapter, Platform+Backend)（依赖 002 的 store.shop_type/credential）
      │        └──► P2.6-BIZ (业务只读 Service+REST, 见决策 D2)
      │                 └──► P2.6-006 (MCP 只读业务工具, DSH+Backend)（依赖 元002+BIZ）
      └──► P2.6-005 (真实 CI, Backend+QA)（依赖 002/003/004/006 代码，无远端=BLOCKED）
      ▼
P2.6-ACCEPT (验收汇总, Docs)
```
| 任务 | Owner | 预计主要修改文件 |
|---|---|---|
| P2.6-002 | Backend(+Platform) | `models/store.py`(+shop_type),`models/platform.py`,新 `models/authorization*`, `alembic/0006+`, `repositories/*`,`services/{store,credential,oauth}*`,`api/stores*`,`api/oauth*`,`celery_app.py`+`tasks/token_refresh.py`, `docs/API_SPEC.md`,`docs/SHOPEE_INTEGRATION.md`,`ADR` |
| P2.6-003 | Backend(+QA) | `api/pii.py`, `services/pii_dsr*`, `models/approval*`(扩), `alembic/0007`, `qa/test_sec_p2_*.py`(SP2-M01~M10) |
| P2.6-004 | Platform(+Backend) | 新 `backend/app/adapters/platforms/shopee/**`(client/auth/signer/capabilities/adapters/services/dto/mock), `capability registry` |
| P2.6-BIZ(D2) | Backend | `api/{products,orders,inventory}.py`, `services/*`(经 adapter), schemas |
| P2.6-006 | DSH(+Backend) | `mcp/server/**`(新增工具), `docs/MCP_TOOLS.md` |
| P2.6-005 | Backend+QA | `.github/workflows/infra-integration.yml`, `scripts/ci/**` |
| P2.6-ACCEPT | Docs | `docs/P2_6_ACCEPTANCE.md`,`P2_TASKS.md`,`API_SPEC.md` |

> 冲突控制：DB 模型/迁移仅 Backend；Adapter 仅 Platform；MCP 契约由 Tech Lead 统一；测试由 QA。跨模块先协调。

## 9. 需要 CTO 决策的事项
1. **实现边界**：是否按上述 DAG 逐任务授权（先 002，通过后 003/004，再 006/005）？本阶段是否允许新增 `P2.6-BIZ`（业务只读 Service+REST，Web 与 MCP 共用）——任务书未单列但为 P2.6-006 前置。
2. **是否在 P2.6-002 应用 `store.shop_type` 迁移（草案 0006）** 并纳入 capabilities？
3. **SEC-1（membership 每请求校验）与 AUD-1（audit DB 防篡改）是否纳入 P2.6-002/003** 一并修？（否则外部卖家 SaaS 存在越权/篡改风险）
4. **BYOK**：仅当 Shopee 官方允许卖家自备凭证才实现——建议本期**暂不实现**，标 UNVERIFIED；可否？
5. **Merchant 级聚合能力**（`get_shop_list_by_merchant` 路径未取）：是否纳入本期或标 UNVERIFIED 延后？
6. **业务只读 API 的鉴权/分页/限流口径**与 `docs/API_SPEC.md` 由谁主笔（建议 Backend 主笔、Tech Lead 审）。
7. **CI**：无 GitHub 远端 → P2.6-005 将 **BLOCKED**；是否提供仓库/远端 + 3 secrets，或本期接受 BLOCKED？
8. **真实 Shopee**：无 Partner 凭证 → OAuth/Adapter 真实联调 = NOT VERIFIED；是否仅做 Mock+契约，待凭证后联调？

## 10. 风险清单
- 多租户越权（SEC-1 未修）+ audit 可篡改（AUD-1）在对外 SaaS 为高危，须优先。
- 并发 Token 刷新（多 Worker）需 Redis 锁，否则重复刷新/失效。
- `store.shop_type` 迁移影响既有数据；需回填/默认值策略。
- 无真实 Shopee 凭证 → Adapter/OAuth 只能 Mock；**不得**将 Mock 等同真实联调。
- 无 GitHub 远端 → CI BLOCKED，不得伪造 Run。
- 跨 Agent 同时改 `store.py`/迁移/`API_SPEC.md` 冲突风险；须按归属串行。
- 能力矩阵大量 UNVERIFIED（限流/TW 全量/错误码），不得写入正式产品承诺。

## 11. 复核命令与结论
```
git rev-parse --short HEAD        # 8c005cf
git status --short                # clean
pytest qa -q                      # 94 passed
cd backend && pytest -q           # 53 passed, 3 skipped
ls docs/API_SPEC.md               # 不存在（需补）
```
**结论**：现有工程具备「多租户模型 + 认证中间件 + 加密凭证 + 审批/审计 + PII 加密清理 + OAuth 服务层 + CI 骨架」基础；Adapter、业务只读 API、Token 刷新调度、SEC-P2 API、MCP 业务工具、API_SPEC、membership/audit 加固 **尚未实现**。按本报告 DAG 分阶段实现，**本任务完成后暂停等 CTO 确认边界**。

---

_（P2.6-001 完；仅审查/规划，未实现业务代码、未启动 002~006。）_
