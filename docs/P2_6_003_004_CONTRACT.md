# CrossBorder AI · P2.6-003 + P2.6-004 公共契约冻结（Tech Lead Freeze）

> 依据：CTO《P2.6-003 + P2.6-004 实施授权》；[`P2_6_002_CONTRACT.md`](P2_6_002_CONTRACT.md)、[`P2_6_002_ACCEPTANCE.md`](P2_6_002_ACCEPTANCE.md)、[`SHOPEE_TW_ADAPTER_CONTRACT.md`](SHOPEE_TW_ADAPTER_CONTRACT.md)、[ADR-0003](ADR/0003-pii-dsr-approval-design.md)、[ADR-0004](ADR/0004-capability-driven-shopee-adapter.md)。
> 本文件为 **P2.6-003 与 P2.6-004 并行实施的公共基线契约（Tech Lead 冻结）**。Backend/Platform/QA 必须据此实现；任何偏离须先报 Tech Lead 修订。
> 基线：HEAD `bcb306f`（P2.6-002 收口，clean）。范围：**仅 P2.6-003（SEC-P2）与 P2.6-004（Shopee Adapter）**。**不含 P2.6-BIZ / P2.6-006**。

---

## 0. 归属、不变量与冲突控制（CTO §三）

### 0.1 文件归属（严格执行 AGENTS.md §三 + 本批冲突控制）
| 归属 | 允许新建/修改 |
|---|---|
| **Backend** | `backend/app/**`（PII API、audit、approval 复用、`main.py` 注册）、`backend/app/db/**`、`backend/alembic/**`、`backend/tests/**`、`docs/API_SPEC.md`、`docs/SECURITY.md`、`docs/DATABASE.md` |
| **Platform** | `backend/app/adapters/platforms/shopee/**`（T1 目录全部）、`platform/**`、`docs/SHOPEE_INTEGRATION.md`、`docs/SHOPEE_TW_ADAPTER_CONTRACT.md`、`docs/MCP_TOOLS.md`、`docs/ADR/0004-capability-driven-shopee-adapter.md` |
| **QA** | `qa/**`、`tests/**`、`docs/QA_STRATEGY_PHASE2.md`、两份 ACCEPTANCE 的测试证据段 |
| **Docs** | `docs/P2_6_003_ACCEPTANCE.md`、`docs/P2_6_004_ACCEPTANCE.md`、`docs/P2_TASKS.md`（状态回填） |
| **Tech Lead** | 本冻结契约、公共接口审核、冲突解决、最终串行提交 |

### 0.2 绝不变量（本批）
1. **DB Migration 唯一所有权 = Backend**。P2.6-004 如需为新字段改表，**先提交变更设计**（写入 output/给 Tech Lead），由 Backend 统一出 Alembic 迁移；**Platform 不得新增/修改 `backend/alembic/**` 或任何 ORM 模型**。
2. **Adapter 不得接触 token/secret 明文**：只经统一 Credential Provider 拿到不透明 `AccessTokenRef`；DTO/日志/MCP 响应/异常均无明文 Secret（Brief 约束 4）。
3. **PII 明文**不入普通日志/审计 detail/MCP/Prompt；仅受控执行路径 + 一次性受控下载可见。
4. **fail-closed**：审计写入失败拒绝执行；能力 UNVERIFIED/DISABLED 拒绝（不静默降级）。
5. **真实 Shopee = NOT VERIFIED**（无凭证）：一切 Mock/Fake 结果显式标 `mock:true`/MOCK，**不得描述为真实平台成功**。
6. **不得进入 Phase 3**；不得实现真实商品发布/调价/库存写入。
7. **不得删除已有测试制造全绿**（QA 回归必须保持已有用例）。
8. 不改 DSH 源码；不把 PII/Secret 扩权给 Agent。

### 0.3 并行与串行
- **P2.6-003（Backend 主线）与 P2.6-004（Platform 主线）并行**：文件集不重叠（0.1 已隔离）。
- **Backend 自身串行**改核心文件（`main.py`/模型/迁移）。
- **QA** 在两条线实现后做独立测试与全量回归（依赖见 DAG）。
- **零共享 Migration**：唯一迁移由 Backend 出（如 P2.6-004 需要加字段）。

---

## 1. P2.6-003：SEC-P2 安全 API 冻结契约

> 端点形态以 **CTO 本批任务书** 为准（覆盖旧 P2_SECURITY_REVIEW 的 `/pii/export` 形态）；复用现有 `PiiService`/`ApprovalService`/`ApprovalGuard`/`AuditService`/`TenantScopedRepository`，**不新造审批/审计引擎**。

### 1.1 端点（Backend `backend/app/api/pii.py`）
| Method | Path | 语义 |
|---|---|---|
| POST | `/api/v1/pii/export-requests` | 发起导出申请（创建 approval，pending） |
| GET | `/api/v1/pii/export-requests/{id}` | 查导出申请状态（脱敏） |
| POST | `/api/v1/pii/export-requests/{id}/confirm` | 审批通过后**二次确认并执行**导出、返回一次性受控下载 |
| GET | `/api/v1/pii/export-requests/{id}/download` | 重新鉴权下载（短时有效、一次性） |
| POST | `/api/v1/pii/deletion-requests` | 发起删除申请（创建 approval，pending） |
| GET | `/api/v1/pii/deletion-requests/{id}` | 查删除申请状态（脱敏） |
| POST | `/api/v1/pii/deletion-requests/{id}/confirm` | 审批通过后二次确认并执行删除 |

> 说明：`{id}` 为 DSR 请求 id（本批采用独立 `pii_dsr_requests` 表，见 1.2）；对应 `approval_id` 关联 `ApprovalRequest`。若实现者选择复用 ApprovalRequest 作唯一载体，须在 output 报 Tech Lead 并保持上述 URL/语义不变。

### 1.2 数据模型（Backend 出迁移 `0007`）
新增 `pii_dsr_requests`（租户隔离，含 `organization_id`）：
| 列 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `organization_id` | int, index, NOT NULL | 服务端解析 |
| `store_id` | int, index, NOT NULL | 归属校验 |
| `external_order_id` | String(128) | 目标对象；导出/删除对象 |
| `action` | Enum(`export`,`delete`) | |
| `status` | Enum(`pending`,`approved`,`executing`,`completed`,`failed`,`expired`,`cancelled`) | 状态机（1.3） |
| `approval_id` | int FK→approval_requests.id, nullable | maker-checker 审批单 |
| `requested_by_user_id` | int | 申请人 |
| `reason` | Text | 必填导出目的/删除原因 |
| `scope` | JSON | 明确的导出/删除数据范围（字段列表/时间范围等） |
| `idempotency_key` | String(128), **UNIQUE(organization_id, idempotency_key)** | 幂等 |
| `confirm_token_hash` | String | 一次性 confirm token 的 hash（不存明文） |
| `download_token_hash` | String, nullable | 下载一次性 token hash |
| `download_expires_at` | DateTime, nullable | 下载短时有效期（导出 ≤15min） |
| `result` | JSON, nullable | 结果摘要（无明文：条数/状态/时间） |
| `requested_at`/`decided_at`/`completed_at`/`expires_at` | DateTime | 生命周期时间 |

- 迁移账号/运行账号分离（见 T4）：迁移在 alembic；应用运行时账号无 DDL 权限。
- 90 天清理策略**继续生产禁用**（`pii_cleanup_enabled` 保持默认关闭；本批不动该开关的启用逻辑）。

### 1.3 DSR 状态机（终态不可变）
```
pending ──approve──▶ approved ──confirm(执行)──▶ executing ──▶ completed
   │                    │                                          │
   │reject/cancel       │ reject/cancel                          failed（可追踪）
   ▼                    ▼
 cancelled          cancelled
pending/approved ──超时──▶ expired
```
- 终态 `completed/failed/expired/cancelled` **不可再流转**（非法流转 409）。
- 幂等：同 `(org, idempotency_key)` 重复提交返回**同一**请求（不重复创建/执行）；重复 confirm 对已 `completed` 返回 200 幂等结果，对 `executing` 返回 409。

### 1.4 授权矩阵（复用 `require_role` + `get_tenant_context`）
| 角色 | 发起 | 审批(approve) | confirm/执行 | download | 读状态 |
|---|---|---|---|---|---|
| owner | ✅ | ✅（非本人） | ✅ | ✅ | ✅ |
| admin | ✅ | ✅（非本人） | ✅ | ✅ | ✅ |
| operator | ❌403 | ❌403 | ❌403 | ❌403 | ✅(脱敏) |
| viewer | ❌403 | ❌403 | ❌403 | ❌403 | ✅(脱敏) |
| 跨租户 | 403(按id)/404(按订单，不泄露) | 403 | 403 | 403 | 403 |

- org/role 仅来自服务端（JWT+Membership SEC-1），客户端 org 头忽略。
- **maker-checker**：`approve` 由 `POST /api/v1/approvals/{id}/approve`（现有 `approvals.py`）完成；**申请人==审批人 → 403**（在 PII 路径强制校验并写 `pii.access_denied`）。审批通过后再 `confirm` 执行前经 `ApprovalGuard.ensure_approved`。

### 1.5 二次确认与下载
- **confirm_token**：发起时可服务端签发（绑定 user+org+action+order，TTL≈5min，一次性消费，存 hash）。confirm/执行必须携带有效 confirm_token。
- **download**：导出成功后签发一次性 `download_token`（TTL≤15min，存 hash，**非永久公开 URL**）；`GET .../download` 重新鉴权（owner/admin + 同租户 + token 未过期/未消费）+ 写 `pii.export_downloaded` 审计；消费后立即失效。

### 1.6 审计事件（fail-closed，无明文）
`pii.export_requested / pii.delete_requested / pii.export_confirmed / pii.delete_confirmed / pii.export_executed / pii.delete_executed / pii.export_downloaded / pii.access_denied / pii.audit_failed`。**审计记录失败 → 拒绝执行，返回 500/503 `audit_failed`**，绝不先执行后补审计。

### 1.7 错误码
400 invalid_request / 401 unauthorized / 403 forbidden / 404 not_found（跨租户按订单不泄露）/ 409 conflict·invalid_transition·replay / 422 validation_error / 429 rate_limited / 500·503 audit_failed。

### 1.8 T4 AUD-1 审计防篡改（DB 层）
- 应用运行账号对 `audit_logs` 仅 **SELECT, INSERT**；**禁止 UPDATE/DELETE**（通过 DB GRANT 实现，随部署/迁移脚本 `scripts/db/*.sql` 或 alembic 后置说明交付）。
- **迁移账号与运行账号分离**（文档 + `.env.example` + 部署说明；真实 MySQL 执行 = NOT VERIFIED，本机无 Docker）。
- 敏感操作审计写入失败 fail-closed（见 1.6）。
- **准确表述**：DB 权限边界只约束**应用运行账号**；**不得宣称管理员/DBA 也无法篡改**（DBA 拥有更高权限）。

---

## 2. P2.6-004：Shopee Adapter 冻结契约（严格遵循 ADR-0004）

### 2.1 目录（Platform，`backend/app/adapters/platforms/shopee/`）
```
client.py  auth.py  signer.py  capabilities.py  registry.py  models.py  exceptions.py
adapters/base.py  adapters/local_shop.py  adapters/cross_border_shop.py
services/product.py  services/order.py  services/inventory.py
mock/client.py  dto/__init__.py (+dto/product.py,order.py,inventory.py,common.py)
```
- **抽象接口**以 `SHOPEE_TW_ADAPTER_CONTRACT.md` §6 为准（**本批实现**：product.list/get/variations、order.list/get/items、inventory.get/list/by_sku；**不实现**真实 update/price/stock 写入——保留 `PRODUCT_UPDATE`/`PRODUCT_STOCK_UPDATE` 为 DISABLED 能力）。
- 业务层只依赖 `Capability` + 抽象接口，**不写 `if shop_type == ...`**。

### 2.2 Credential Provider（不硬编码、不传明文 Secret）
- 统一 `CredentialProvider` 接口：按平台协议加载 `app_id/app_secret/api_key`（平台应用级）与 OAuth `access_token/refresh_token`（店铺级）；**作用域区分 平台应用 / 组织 / 店铺**。
- 读取必须经 org+store 权限校验；Secret 绝不作普通业务参数传递；**Adapter/Agent/MCP 只拿调用结果或 `AccessTokenRef`，不拿明文 Secret**。
- 支持凭证 `validate / invalidate / refresh`（复用 P2.6-002 `PlatformCredentialService`）。**凭证模式由平台配置/官方协议决定，不预设所有平台相同**（本批实现 Shopee 模式 + 可扩展 Provider 抽象）。

### 2.3 Capability Registry（fail-closed）
每项能力元数据：`capability, shop_type, region, required_scopes, required_credentials, verification_status, enabled, unsupported_reason`。
能力键（ASCII，对应契约枚举）：`product.read / order.read / inventory.read / logistics.read / product.write(Disabled) / inventory.write(Disabled)`。
- **UNVERIFIED 或 DISABLED → fail-closed**（`CapabilityNotSupportedError`/`CapabilityRequiresApprovalError`）。
- **不得因 Local Shop 实现了某能力就推断 Cross Border 支持**——每项能力独立按其 `shop_type/region/verification_status/enabled` 判定；差异由配置元数据驱动，不靠代码分支复制。

### 2.4 商品/订单/库存接口
- product：`list_products(q)` / `get_product(item_ids)` / `list_product_variations(item_id)`；支持分页（`PageResult[T]`）、错误映射、限流异常(`RateLimitError`)、重试(`TransientError` 退避)。
- order：`list_orders(q)` / `get_order(order_sns)` / `list_order_items(order_sn)`；处理时间范围(≤15天)、分页、状态映射、平台错误；**买家 PII 默认脱敏**。
- inventory：`get_inventory(item_id, model_id?)` / `list_inventory(item_ids)` / `get_stock_by_sku(sku)`；统一库存 DTO，**保留平台原始 id/status**。

### 2.5 Local / Cross Border 差异
- **单一 Adapter 接口 + 能力配置 + 差异化策略**，不复制两套业务实现。
- `shop_type/region/merchant_id` **不得猜测填充**（来源 `get_shop_info`；无授权→UNKNOWN/None）。
- 真实接口不支持的字段返回明确 `unsupported`/`unavailable` 状态。

### 2.6 Mock Client（可替换）+ 测试
必须覆盖：签名、请求参数、分页、业务错误、Token 失效、限流、网络超时、重试、不支持能力、Local/CB 差异、凭证缺失、Secret 泄露检测。**Mock 通过 ≠ 真实联调通过**。

### 2.7 文档
更新 `SHOPEE_INTEGRATION.md`、`SHOPEE_TW_ADAPTER_CONTRACT.md`、`MCP_TOOLS.md`（仅契约）、`ADR-0004`（状态：Design→Implemented(Mock)）。

---

## 3. 测试与验收（对照 CTO §四）
- **P2.6-003**：SP2-M01~M10 全部有真实测试代码；API 权限、Maker-checker、审计保护、文件期限/下载鉴权、PII 不泄露、全量 QA 回归通过。
- **P2.6-004**：Adapter 接口完成；Credential Provider 集成；Capability Registry 可运行；商品/订单/库存 Mock 可调用；Local/CB 差异可配置；不支持能力正确拒绝；全量 Backend + QA 回归通过。
- **所有未获真实凭证测试标记 MOCK**；真实 Shopee/MySQL8/Redis/Celery = NOT VERIFIED。

## 4. 交付与收口
- 每条线分别出 `P2_6_003_ACCEPTANCE.md` / `P2_6_004_ACCEPTANCE.md`（CTO §六 8 项格式：①编号 ②修改文件 ③Git Commit ④执行命令 ⑤测试输出 ⑥失败/遗留 ⑦达成/部分/NOT VERIFIED ⑧CTO 决策事项）。
- **Tech Lead 串行提交**（避免并发写 index），commit 消息 `P2.6-003-0X: <摘要>` / `P2.6-004-0X: <摘要>`，hash 回填验收报告与 `P2_TASKS.md`。
- 完成 P2.6-003/004 后 **暂停，等 CTO 审核**，再启动 P2.6-BIZ（本批不做）。

---

_（P2.6-003/004 公共契约冻结版；Backend/Platform 据此实现，偏离先报 Tech Lead。范围仅本批，不含 P2.6-BIZ/006。）_
