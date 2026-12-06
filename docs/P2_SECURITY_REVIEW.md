# P2 安全评审 · PII 导出/删除 API 契约与数据流（SEC-P2）

> 任务：P2-FIX-05 + P2.5-004（CTO）。**本文为设计交付（API 契约 + 数据流），本轮不实现代码，待 CTO 审核后再实现。**
> 关联：[`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)、[`SECURITY.md`](SECURITY.md)、[`ADR/0003-pii-dsr-approval-design.md`](ADR/0003-pii-dsr-approval-design.md)。
> 范围：不开发商品/订单业务。

## 0. 复用现有实现（先检查，不重复造轮子）
| 能力 | 现有实现 | 复用方式 |
|---|---|---|
| 审批状态机 | `app/services/approval_service.py::ApprovalService`（create/approve/reject/cancel；pending→approved/rejected/cancelled；非法流转 409） | 直接创建/流转审批单 |
| 审批守卫 | `app/security/approval.py::ApprovalGuard.ensure_approved` / `@requires_approval` | 执行前校验 approved + 动作/对象匹配 + 同租户 |
| 审计 | `app/services/audit_service.py::AuditService.record` + `sanitize_detail`（脱敏） | 全过程审计，禁止明文 |
| PII 服务 | `app/services/pii_service.py::PiiService.export_subject_pii/delete_subject_pii`；`get_by_order(masked=True)` | 执行层调用 |
| 租户隔离 | `app/security/tenant.py::TenantScopedRepository` / `TenantContext` / `assert_tenant_access` | 强制 org 过滤 |
| 授权依赖 | `app/security/deps.py::get_tenant_context` / `require_role` | 端点鉴权 |
| 异常映射 | `app/api/exception_handlers.py`（401/403/409） | 统一错误码 |

> 结论：**不新增审批/审计引擎**；仅新增 PII DSR 端点、二次确认 token、幂等/限流与编排。

## 1. 端点契约

### 1.1 POST /api/v1/pii/export — 发起买家 PII 导出
- 鉴权：`require_role("owner","admin")` + `get_tenant_context`（org 仅来自 JWT）。
- Headers：`Authorization: Bearer <jwt>`；`Idempotency-Key: <uuid>`（必填）。
- Request Body：
```json
{
  "store_id": 101,
  "external_order_id": "250101ABCDEF",
  "reason": "data_subject_request #DSR-1234",
  "confirm_token": "<server-issued short-lived nonce>",
  "step_up_token": "<re-auth/OTP token>"
}
```
- Response `202 Accepted`：
```json
{
  "request_id": "<uuid>",
  "approval_id": 123,
  "status": "pending",
  "action": "pii.export",
  "idempotency_key": "<uuid>",
  "next": "/api/v1/approvals/123",
  "expires_at": "2026-12-06T00:00:00Z"
}
```
- 说明：本端点**只创建审批单**（pending），不立即导出；审批通过后再执行（§3.3）。

### 1.2 POST /api/v1/pii/delete — 发起买家 PII 删除
- 同上鉴权/头。
- Request Body：同上，另加
```json
{ "confirm_order_suffix": "CDEF" }   // 必须匹配 external_order_id 后 4 位
```
- Response：`202`，`action: "pii.delete"`，`approval_id`。

### 1.3 辅助端点（同契约一并评审）
- `POST /api/v1/pii/requests/{approval_id}/execute`：审批通过后执行（`ApprovalGuard.ensure_approved` → PiiService）。返回 `200` 执行结果摘要（不含明文）。
- `GET /api/v1/pii/requests?limit=20&cursor=<opaque>`：列当前租户 DSR 请求（分页，返回 approval 状态，不含明文）。
- `GET /api/v1/pii/requests/{approval_id}`：查状态（不含明文）。
- `POST /api/v1/pii/confirm-token`：签发一次性 `confirm_token`（短 TTL ~5 分钟，绑定 user+org+action+order），供上述请求使用。

### 1.4 错误码
| HTTP | code | 场景 |
|---|---|---|
| 400 | `invalid_request` | 参数缺失/confirm_token 无效/订单号后缀不匹配 |
| 401 | `unauthorized` | 未认证/令牌无效 |
| 403 | `forbidden` | 角色不足（operator/viewer）；跨租户（按 id）；审批未通过/动作不匹配 |
| 404 | `not_found` | 订单/审批单不存在（跨租户按订单查询不泄露存在性 → 404） |
| 409 | `conflict` / `invalid_transition` | 状态冲突；重复执行；非法状态流转 |
| 422 | `validation_error` | 请求体校验失败 |
| 429 | `rate_limited` | 超过限流（org+user） |
| 500/503 | `audit_failed` | **审计写入失败 → fail-closed（拒绝执行并报错）** |

### 1.5 幂等与分页
- **幂等键**：`Idempotency-Key` header（或 body `idempotency_key`）。服务端以 Redis `SET NX`（TTL 24h）占用 key→`approval_id`；重复提交返回**同一** approval（`200`/`202` 一致，不重复创建）。
- 幂等落点复用现有 Redis 基础设施（与 OAuth code `SET NX` 同模式），并对齐 `approval_requests.idempotency_key`（`ApprovalRequest` 已有 payload；如需要可后续加列，本轮不改表）。
- **分页**：`GET /api/v1/pii/requests?limit<=100&cursor=<opaque>`，返回 `{"items":[...],"next_cursor":...}`；默认按 `requested_at desc`。

## 2. 授权矩阵
| 角色 | 导出/删除发起 | 审批 | 执行 | 读状态 |
|---|---|---|---|---|
| owner | ✅ | ✅（非本人） | ✅ | ✅（同租户） |
| admin | ✅ | ✅（非本人） | ✅ | ✅（同租户） |
| operator | ❌ 403 | ❌ 403 | ❌ 403 | ✅（脱敏状态） |
| viewer | ❌ 403 | ❌ 403 | ❌ 403 | ✅（脱敏状态） |
| 跨租户 | ❌ 403（按 id）/ 404（按订单，不泄露） | ❌ | ❌ | ❌ |

- 角色来自 JWT claims（服务端可信来源），**不接受客户端传入 org/role**。

## 3. 流程

### 3.1 二次确认
1. 客户端先 `POST /api/v1/pii/confirm-token` 获取一次性 `confirm_token`（绑定 user+org+action+order，TTL≈5min，一次性消费）。
2. 发起导出/删除时必须携带：`confirm_token` + **`reason`（必填）** + **`step_up_token`（重新认证 / OTP）**；删除另需 `confirm_order_suffix`。
3. 任一缺失/过期/不匹配 → 400/403，且写 `pii.access_denied` 审计。

### 3.2 maker-checker 审批（申请人≠审批人）
1. 发起端点调用 `ApprovalService.create(action="pii.export"|"pii.delete", object_type="order_buyer_pii", object_id=<order>, payload={"reason":...,"request_id":...})`。
2. 审批复用 `POST /api/v1/approvals/{id}/approve|reject`（owner/admin，**且非申请人**；否则 403）。
3. 审批通过 → `ApprovalRequest.status=approved` + `approval.approved` 审计。

### 3.3 执行
1. `POST /api/v1/pii/requests/{approval_id}/execute`。
2. `ApprovalGuard.ensure_approved(approval_id, action=..., object_id=<order>)`（校验 approved、动作/对象匹配、同租户）。
3. 调 `PiiService.export_subject_pii()`（导出）或 `delete_subject_pii()`（删除）。
4. 导出结果通过**一次性、短时（≤15min）受控下载**交付（加密或需登录态）；不落库、不落日志。
5. 写 `pii.export_executed` / `pii.delete_executed` 审计（不含明文）。

### 3.4 幂等 + 限流
- 幂等：`Idempotency-Key` + Redis `SET NX`；重复请求返回同一 approval。
- 限流：按 `org_id + user_id` 限速（建议 10 次/小时/用户；审批、执行同样限速），超限 429；可用 Redis 计数器。

## 4. 数据流图
```mermaid
sequenceDiagram
    autonumber
    participant U as owner/admin(申请人)
    participant API as FastAPI (/api/v1/pii)
    participant AUTH as require_role + TenantContext
    participant CF as confirm-token/step-up
    participant IDEM as Redis SET NX (幂等)
    participant AS as ApprovalService
    participant AUD as AuditService
    participant APR as approver(另一 owner/admin)
    participant G as ApprovalGuard
    participant PII as PiiService

    U->>API: POST /pii/export|delete (Idempotency-Key, confirm_token, step_up, reason[, suffix])
    API->>AUTH: 校验角色(owner/admin)+租户
    AUTH-->>API: TenantContext
    API->>IDEM: SET NX idempotency_key (TTL 24h)
    alt 重复幂等键
        IDEM-->>API: 已有 approval_id
        API-->>U: 202 (同一 approval)
    else 新请求
        API->>CF: 校验 confirm_token/step-up
        CF-->>API: ok
        API->>AS: create(action, object_id, payload)
        AS->>AUD: pii.export_requested/delete_requested
        Note over AUD: 审计写失败 => fail-closed(500 audit_failed)
        AS-->>API: approval_id (pending)
        API-->>U: 202 approval_id
    end
    APR->>API: POST /approvals/{id}/approve (非申请人)
    API->>AS: approve
    AS->>AUD: approval.approved
    U->>API: POST /pii/requests/{id}/execute
    API->>G: ensure_approved(id, action, object)
    G-->>API: ok
    API->>PII: export_subject_pii / delete_subject_pii
    PII->>AUD: pii.export_executed/delete_executed
    API-->>U: 200 结果摘要(无明文)
```

## 5. 审计事件与 fail-closed
| action | 触发 | detail（无明文） |
|---|---|---|
| `pii.export_requested` | 创建导出审批单后 | order_id, approval_id, request_id, reason |
| `pii.delete_requested` | 创建删除审批单后 | order_id, approval_id, request_id, reason |
| `pii.export_executed` | 导出执行后 | order_id, approval_id, result |
| `pii.delete_executed` | 删除执行后 | order_id, approval_id, result |
| `pii.access_denied` | 角色/租户/confirm/审批校验失败 | reason, action, order_id |
| `pii.audit_failed` | 审计写入失败 | action, error_class（不含明文） |

- **审计写入失败 → fail-closed**：`AuditService.record` 抛错时，端点**拒绝执行** PII 操作并返回 `500/503 code=audit_failed`；绝不“先执行后补审计”。
- 所有 detail 经 `sanitize_detail` 脱敏，**禁止 PII 明文**。

## 6. 明文 PII 与日志
- 明文 PII **不进入普通日志/Prompt/MCP 响应/审计 detail**；仅允许在**受控内部路径**（执行导出的内存处理）与**受控一次性下载**中出现。
- 日志使用 `redaction` 机制；异常信息不得回显 PII（`PiiService` 已避免）。
- `get_by_order(masked=True)` 为默认；明文仅在 `masked=False` + owner/admin + purpose + 审计（SEC-P1 已实现）。

## 7. 可独立验收的任务拆分（供后续实现）
| # | 任务 | 验收标准 |
|---|---|---|
| T1 | DSR API 骨架与 schema | OpenAPI 暴露 4 端点；请求/响应模型校验；422 生效 |
| T2 | 授权与租户隔离 | operator/viewer 403；跨租户 403/404 可区分；单测覆盖 |
| T3 | confirm-token + step-up | token 一次性/过期/绑定；缺失→400/403 |
| T4 | maker-checker 审批接入 | 申请人≠审批人；非申请人审批 403；approve 后可执行 |
| T5 | 幂等 + 限流 | 重复 Idempotency-Key 返回同一 approval；超限 429 |
| T6 | 审计 fail-closed | 审计写入失败→500 audit_failed 且未执行 PII 操作 |
| T7 | 执行与导出交付 | ApprovalGuard 校验；导出一次性下载；删除置 purged |
| T8 | 测试与安全回归 | 正/负向单测 + 审计无明文断言 + 覆盖矩阵 |
| T9 | 文档/ADR 定稿 | 契约、数据流、错误码与实现一致 |

## 8. 未验证 / 待确认
- step-up 认证具体实现（re-auth/OTP 提供方）待身份服务确认。
- 导出一次性下载的存储/加密方案待定（对象存储/KMS）。
- `Idempotency-Key` 与 `approval_requests` 是否新增列（本轮不改表，先用 payload/Redis）。
- 全部为设计，**API 未实现**；真实 PII 导出/删除仍 NOT VERIFIED。
