# P2 安全评审 · PII 导出/删除 API 权限设计（SEC-P2）

> 任务：P2-FIX-05（CTO）。本文为 **设计交付**（SEC-P2 尚未实现 API，仍列后续）。范围：不开发商品/订单业务。
> 关联：[`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)、[`SECURITY.md`](SECURITY.md)。
> 复用现有：`PiiService`、`ApprovalService`、`ApprovalGuard`、`TenantScopedRepository`、`AuditService`。

## 1. 背景与现状
- P2-002 已实现 `PiiService.export_subject_pii()` / `delete_subject_pii()`（Service 层，供数据主体查阅/删除），并写 `pii.export` / `pii.delete` 审计。
- **SEC-P2 缺口**：导出/删除**对外 HTTP API 的角色级授权**尚未实现（当前仅 Service 层）。
- 本文给出 API 权限设计：角色、租户隔离、二次确认、审批流、审计落点，并说明与 `ApprovalService`/`AuditService` 的接入点。**实现留待后续任务。**

## 2. 权限模型
| 维度 | 规则 |
|---|---|
| 角色 | 仅 **owner / admin** 可发起导出/删除；operator/viewer 一律 403 |
| 租户隔离 | 请求经 `get_tenant_context` 注入 org；`PiiRepository`（TenantScopedRepository）强制 `organization_id`；跨租户 → 403（按 id）/ 404（按订单，不泄露） |
| 职责分离（maker-checker） | **申请人 ≠ 审批人**：发起者创建审批单；审批必须由**另一名** owner/admin 完成（禁止自批） |
| 二次确认 | 执行时必须携带 `confirm=true` + `reason`（必填）+ step-up（重新认证或 OTP/二次密码，TBD）；删除额外要求输入订单号后缀确认（如后 4 位） |
| 幂等 | 导出/删除请求带 `request_id`/幂等键，重复提交返回同一审批单状态 |
| 速率限制 | 按 org+user 限流（如 10 次/小时），防批量拖库 |
| 审计 | 全过程落 `audit_logs`（见 §5），detail 不含 PII 明文 |

## 3. 审批流接入（与 ApprovalService）
采用现有 `app/services/approval_service.py::ApprovalService` + `app/security/approval.py::ApprovalGuard`：

1. **发起**：`POST /api/v1/pii/dsr/export|delete`
   - `Depends(require_role("owner","admin"))` → `get_tenant_context`
   - 二次确认校验（confirm/reason/step-up）
   - `ApprovalService.create(action="pii.export"|"pii.delete", object_type="order_buyer_pii", object_id=<order>, payload={"purpose":...})`
   - 返回 `202 Accepted` + `approval_id`（状态 `pending`）
2. **审批**：复用 `POST /api/v1/approvals/{id}/approve|reject`（需 owner/admin，且非申请人）
   - 审批通过 → `ApprovalRequest.status=approved`，写 `approval.approved` 审计
3. **执行**：`POST /api/v1/pii/dsr/{approval_id}/execute`
   - `ApprovalGuard.ensure_approved(approval_id, action=..., object_id=<order>)`
   - 调 `PiiService.export_subject_pii()` / `delete_subject_pii()`
   - 写 `pii.export_executed` / `pii.delete_executed` 审计
4. **状态/查询**：`GET /api/v1/pii/dsr/{approval_id}` 返回审批与执行状态（不返回 PII 明文；导出结果采用**一次性**受控下载/加密交付，见 §6）。

> 全部状态流转复用 `ApprovalStatus`（pending/approved/rejected/cancelled），非法流转 409（已有处理器）。

## 4. 与 AuditService 接入点（审计落点）
现有 `AuditService.record(action, organization_id, actor_user_id, object_type, object_id, result, detail)`：

| 事件 action | 触发点 | detail（不含明文） |
|---|---|---|
| `pii.export_requested` | 发起导出（创建审批单后） | order_id, approval_id, purpose |
| `pii.delete_requested` | 发起删除 | order_id, approval_id, reason |
| `approval.approved` / `approval.rejected` | ApprovalService 流转（已有） | action, reason |
| `pii.export_executed` | 执行导出后 | order_id, approval_id, result |
| `pii.delete_executed` | 执行删除后 | order_id, approval_id, result |
| `pii.access_denied` | 角色/租户/审批校验失败 | reason, order_id（无明文） |
| `pii.cleanup_skipped` | 清理任务因开关/法务未开而跳过（见 §7） | reason, mode |

- 约定：任何 detail **不得**包含姓名/电话/地址明文；导出内容不写审计、不写日志。
- 审计写入失败应视为操作失败（fail-closed），不静默。

## 5. 二次确认（详细）
- `confirm=true` 必填（防止误触）。
- `reason` 必填（自由文本，落审计）。
- **step-up 认证**：要求近期重新认证（如 5 分钟内 re-auth）或 OTP；无 step-up 一律拒绝（TBD 具体机制依赖前端/身份服务）。
- 删除额外：`confirm_order_suffix` 必须匹配订单号后 4 位。
- 前端二次确认弹窗 + 后端强制校验（不能仅依赖前端）。

## 6. 导出交付与删除语义
- 导出：**一次性**、限时（如 15 分钟）受控下载；文件加密或需登录态；导出后记录 `pii.export_executed`。
- 删除：`delete_subject_pii` 清空 PII 并置 `purged`（现状）；同步置 `deidentified_at`。删除不影响订单非 PII 业务数据（对齐 P2-002 口径）。
- 需要保留“删除证明”时，仅记录审计（不含明文）。

## 7. 与“生产禁用自动清理”的关系
- 自动到期清理（Celery Beat `app.tasks.pii_cleanup`）默认 **disabled**：需 `PII_CLEANUP_ENABLED=true` 且 `PII_LEGAL_ACK=<法务确认>` 才执行；否则 no-op + `pii.cleanup_skipped` 审计（见 `SECURITY.md` §6.4 与实现 `PiiRetentionService`）。
- 手工导出/删除（DSR）与自动清理是两条路径；DSR 走审批，自动清理走开关+法务确认。

## 8. 未验证 / 后续
- **SEC-P2 未实现**：本文仅为权限设计；API 端点、step-up、一次性下载均待后续实现与测试。
- step-up 认证机制、法务确认流程、导出加密交付方式待与身份/法务确定。
- 真实 PII 导出/删除仍 NOT VERIFIED（无凭证/Sandbox）。
