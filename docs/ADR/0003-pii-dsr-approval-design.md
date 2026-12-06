# ADR-0003：PII 导出/删除（DSR）采用二次确认 + maker-checker 审批 + 幂等

- **状态**：提议（Proposed，待 CTO 审核；本轮仅设计不实现）
- **日期**：2026-12-06
- **决策者**：Backend（待 Tech Lead/CTO 批准）
- **相关**：P2-FIX-05 / P2.5-004；`docs/P2_SECURITY_REVIEW.md`；`app/services/approval_service.py`、`app/security/approval.py`、`app/services/audit_service.py`、`app/services/pii_service.py`
- **Supersedes**：无

---

## 一、背景（Context）
QQ买家 PII（姓名/电话/地址）属于敏感个人资料。数据主体可能请求**导出**或**删除**。若仅提供 Service 层能力，缺少对外 API 的角色授权与防滥用控制，存在：
- 越权/跨租户泄露风险；
- 内部人员单点即可批量导出（拖库）风险；
- 误操作/重放导致重复删除或重复导出；
- 审计缺失或审计失败时仍执行，导致不可追溯。

现有系统已具备：`ApprovalService`（审批状态机）、`ApprovalGuard`（执行前校验 approved）、`AuditService`（脱敏审计）、`PiiService`（导出/删除）、`TenantScopedRepository`（租户隔离）。本决策只确定**如何编排**这些能力，不新增审批/审计引擎。

## 二、决策（Decision）
PII 导出/删除对外 API 采用以下组合控制：

1. **角色授权**：仅 `owner/admin` 可发起/审批/执行；`operator/viewer` 403；租户隔离（跨租户按 id 403，按订单 404 不泄露）。
2. **二次确认**：发起必须携带一次性 `confirm_token`（服务端签发、短 TTL、绑定 user+org+action+order）+ 必填 `reason` + `step_up_token`（重新认证/OTP）；删除额外要求 `confirm_order_suffix` 匹配订单号后 4 位。
3. **maker-checker 审批**：发起创建 `ApprovalRequest`（`action=pii.export|pii.delete`），审批必须由**另一名** owner/admin 完成（禁止自批）；执行前 `ApprovalGuard.ensure_approved` 校验。
4. **幂等**：`Idempotency-Key`（或 body idempotency_key）+ Redis `SET NX`(TTL 24h) 占用；重复请求返回同一 approval，不重复创建/执行。
5. **限流**：按 org+user 限速（建议 10 次/小时/用户），超限 429。
6. **审计 fail-closed**：全过程写 `audit_logs`（`pii.export_requested/delete_requested/export_executed/delete_executed/access_denied/audit_failed`，均不含明文）；**审计写入失败则拒绝执行并返回 `audit_failed`（500/503）**，绝不“先执行后补审计”。
7. **明文不入日志**：明文 PII 仅在受控执行路径与一次性受控下载中出现；日志/Prompt/MCP/审计 detail 均禁止明文。

## 三、备选方案与取舍
| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| 仅角色授权 + 直接执行 | 简单 | 单点可拖库、误操作、无复核 | 否决 |
| 仅审批不复用现有 ApprovalService（另造流程） | 定制 | 重复造轮子、状态机分叉 | 否决（复用） |
| 二次确认 + maker-checker + 幂等 + 审计 fail-closed | 防滥用、可追溯、可审计、抗重放 | 流程较长、需 step-up 与前端配合 | **采纳** |

## 四、后果（Consequences）
- **正面**：满足“敏感操作审批 + 多租户 + 审计”；内部滥用与批量导出风险显著降低；幂等保证重试安全。
- **负面/风险**：
  - 流程较长（发起→审批→执行），需前端引导；需 step-up 身份能力。
  - 依赖 Redis 做幂等/限流（单点故障需降级策略：Redis 不可用应 fail-closed 拒绝而非放行）。
  - 审计写入耦合执行（fail-closed 可能降低可用性）——这是有意取舍：PII 操作宁可不可用不可失审计。
- **缓解**：step-up 与一次性下载方案后续确认；Redis 不可用→503；实现后补充分级限流与告警。

## 五、落地任务
见 `docs/P2_SECURITY_REVIEW.md` §7 的 T1–T9 拆分；本轮仅设计，不实现代码。实现须补充：契约测试、负向安全测试、审计失败注入测试、租户隔离测试、幂等/限流测试。
