# ADR-0005：MCP 多租户身份——用户身份与组织分离 + 服务端权威解析 org + 用户级身份传递

- **状态**：提议（Proposed，待 Tech Lead / CTO 审核；本轮仅设计，不改代码）
- **日期**：2026-12-08
- **决策者**：Security Agent（主笔）→ 待 Tech Lead 统一、CTO 批准；实现：Backend（TASK-02）/ MCP（TASK-02M / TASK-06）
- **关联任务**：TASK-01（本 ADR）、TASK-02（多租户身份后端）、TASK-02M（MCP 用户级认证）、TASK-04（安全整改 L1–L4）、TASK-06（MCP/DSH 用户级身份集成）
- **关联文档**：[`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md)（架构 + 威胁模型 + 冻结接口契约）、[`docs/ADR/0006-device-pairing.md`](0006-device-pairing.md)、[`docs/P2.7_BASELINE.md`](../P2.7_BASELINE.md)、[`docs/SECURITY.md`](../SECURITY.md)、[`docs/API_SPEC.md`](../API_SPEC.md)
- **Supersedes**：无（本 ADR 覆盖 MCP 段落中「单一服务凭证 `BIZ_API_TOKEN` + 固定 org」的历史模型；该历史行为见 `MCP_TOOLS.md` §12.1 / §13，被本决策替代）
- **被替代时**：保留本原件，新 ADR 标注 `Supersedes: ADR-0005`

---

## 一、背景（Context）

P2.6 交付的 MCP Server（`mcp/server`）是**技术验证形态**：Agent → MCP 用静态 `MCP_TOKEN`，MCP → 后端用**单一服务凭证 `BIZ_API_TOKEN`（后端 JWT，固定 org）**。代码证据 `mcp/server/biz_client.py` 明确「Agent 传入的 org 一律无效」。这带来两个后果：

- **安全性**：无法区分「哪个用户」在调用工具——所有经 MCP 的访问都被解析为同一个服务身份/组织。这也意味着没有任何用户级越权边界可言（任何持 `MCP_TOKEN` 的 Agent 都只见那个固定 org）。
- **产品性**：正式多租户 SaaS 要求「一个用户可属于多个组织、可切换组织、不同用户各见各自组织数据」，并且要能**按用户撤销**。当前模型无法满足，**不能作为正式多租户 SaaS**（见 `P2.7_BASELINE.md` §6/§8）。

现有系统已具备可复用的身份基础（**不重复造轮子**）：

| 能力 | 现有实现 | 复用方式 |
|---|---|---|
| 全局用户 | `models/user.py::User`（`email` UK，跨租户） | 身份主体，**不带 organization_id** |
| 租户根 | `models/organization.py::Organization` | 组织；`slug` UK 可作对外 `org_ref` |
| 会员关系（多组织） | `models/organization.py::OrganizationMember`（`(org,user)` UK，`role`/`status`） | **一个用户多组织**的权威来源；RBAC |
| JWT（HS256） | `security/jwt.py`、`middleware/auth.py` | `sub`=user_id 为唯一可信身份；org/role 仅提示 |
| 实时成员校验（SEC-1） | `security/membership.py::resolve_tenant_context`、`security/deps.py::get_tenant_context` | **org/role 以 DB 为准**，每请求实时校验，禁用/退组/降级即时生效 |
| 多租户隔离 | `security/tenant.py::TenantContext / TenantScopedRepository` | 强制 `WHERE organization_id = ctx` |
| 审计 | `services/audit_service.py::AuditService.record` + `sanitize_detail` | 身份敏感操作审计（无明文） |

**缺口**：MCP 侧用户级身份映射、设备配对、组织切换（服务端会话/签名凭证）、设备撤销——均未实现。

本决策要回答**一个核心问题**：*当 DSH Agent 通过 MCP 访问业务数据时，如何把"这是哪个用户、以哪个组织的身份"可信地传到后端，且 Agent 既不能伪造 org 也不能伪造 user_id？*

## 二、决策（Decision）

采用「**用户身份与组织分离 + 服务端权威解析 org + 用户级身份传递**」。核心决策 8 条：

1. **用户身份 ⟂ 组织（Identity ⟂ Tenant）。** `User` 是全局实体，**不携带 `organization_id`**；用户与组织的关系只由 `OrganizationMember` 表达，从而天然支持「**一个用户多组织**」。RBAC 角色（owner/admin/operator/viewer）与成员状态（invited/active/disabled）以 `OrganizationMember` 为唯一权威。

2. **org 只能由服务端权威解析，客户端永不决定 org。** JWT 中的 `org`/`role` 仅作**提示**；受保护请求一律经 SEC-1 `resolve_tenant_context` 以 `sub`(user_id) 实时查 `organization_members` + `organizations` 复核，校验成员 `ACTIVE`、角色合法、组织 `ACTIVE`。客户端请求头 `X-Organization-Id`（及任何 body/query 中的 org）**一律忽略**（已有测试基线）。**不信任客户端租户标识**（AGENTS.md 工程约束 7）。

3. **MCP 由「单一服务身份」改为「用户级身份」。** MCP Server 不再用固定的 `BIZ_API_TOKEN` 代表单一 org。每个 DSH 设备在配对后获得一个**设备凭证（device credential）**；MCP Server 用该设备凭证向 Backend 换取**短期用户级 JWT**（`aud=mcp-backend`，`sub`=该设备绑定的 user_id），据此调用后端只读业务 REST API。后端仍按第 2 条做 SEC-1 权威解析。**MCP 不再持有/传递固定 org。**

4. **禁止 Agent 传 org / 内部 user_id（硬不变量）。** MCP 工具签名**不含** `org`/`organization_id`/`user_id`/`device_id` 参数；Agent 无法通过参数切换租户或冒充他人。工具调用的用户身份由 MCP Server 从**设备凭证**解析，org 由**设备记录上的「活动组织」**（服务端维护、经成员校验后写入）决定。**组织切换是人在 UI（Web / DSH 插件设置）上的显式动作，不是 Agent 可调用的工具参数。**

5. **组织切换 = 服务端校验后签发「签名凭证」。** 采用「签名凭证（JWT）」而非长连接会话表：用户请求切换组织 → 服务端校验其为目标组织 `ACTIVE` 成员（否则 403）→ 签发**新的短期用户 JWT**，其 `org` 提示=目标组织；对 MCP 设备则同时更新设备记录的「活动组织」。由于后端每请求仍 SEC-1 复核，`org` 提示被篡改/复用无法越权。（服务端会话表作为备选，见 §三。）

6. **设备可撤销、可轮换、会过期。** 设备凭证有独立生命周期（默认 90 天到期、可轮换、可撤销）；**撤销/过期即时生效**：MCP 换发的用户 JWT 携带 `dev`(device_id) 声明，后端对该类 token **每请求额外校验设备状态为 active 且未过期**，因此设备撤销后最迟在下一请求即被拒（不依赖短期 token 自然过期）。

7. **所有身份敏感操作审计、fail-closed、无明文。** 配对码创建/消费、设备配对、凭证轮换、设备撤销、组织切换、token 签发、越权拒绝均写 `audit_logs`（detail 经 `sanitize_detail` 脱敏，**绝不含配对码明文/设备凭证/明文 token**）。审计写入失败即拒绝执行（503 `audit_failed`），绝不「先执行后补审计」。

8. **对外只暴露不透明公共标识，不暴露内部主键。** Agent/前端可见标识使用 `org_ref`（= `organizations.slug`，稳定、UK、非顺序主键）、`device_ref`、`user_ref`（不透明）；**内部 `organization_id`/`users.id`/`devices.id` 仅存在于服务端与 JWT 内部声明，绝不返回给 Agent**（与 TASK-04 的 L2 一致）。

> 设备配对的具体机制（一次性短时哈希配对码 + 高熵设备凭证）见 [`ADR-0006`](0006-device-pairing.md)；完整数据模型、数据流、威胁模型与**冻结接口契约**（路径/字段/错误码/JWT claims）见 [`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md)。

## 三、备选方案与取舍（Alternatives）

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 维持「单一服务凭证 + 固定 org」 | 零改动、最简单 | 无用户粒度、无越权边界、不能多租户、不能按用户撤销——违背产品与安全目标 | **否决**（基线已确认缺陷） |
| B. Agent 每次调用显式传 `org_id`/`user_id` | 实现直白 | **直接违背「禁止 Agent 传 org/内部 user_id」**；Agent/LLM 可任意伪造→越权；不可接受 | **否决** |
| C. MCP 直连 DB/自己校验 org | 少一跳 | 违背「Agent 不直连 DB / Web 与 MCP 共用 Service 层」；校验逻辑分叉、易漏 | **否决** |
| D. 每用户/每设备一个后端 JWT（本决策）| 复用现有 SEC-1；org 仍服务端权威；可撤销；最小暴露 | 需新增设备/配对模型与 MCP 改造；需短期 token 轮换 | **采纳** |
| E. 组织切换用「服务端会话表」（session id in JWT，org 完全不入 JWT） | 撤换/切换更集中，org 完全不外露 | 引入有状态会话存储（Redis/DB）与并发一致性；与现有无状态 JWT+SEC-1 模型偏离；多实例需共享会话 | **备选**（安全更强但复杂；本阶段选 D，保留 E 作为后续增强） |
| F. mTLS / OAuth2 device flow / SPIFFE 等企业级设备身份 | 标准化、强身份 | 本阶段 DSH 客户端与部署环境不支持；过度设计；无凭证项无法验证 | **推迟**（记为长期演进方向） |

**采纳 D、暂不采纳 E 的理由**：D 完全复用已验证的 JWT + SEC-1 权威解析路径，改动面最小且可在无真实 Infra 的本环境以单测验证；E 的收益（org 不入 JWT）在「SEC-1 每请求复核 + 后端忽略客户端 org」前提下增益有限，却引入有状态存储与多实例一致性成本。E 留作后续多实例/强会话需求时以新 ADR 引入。

## 四、后果（Consequences）

**正面**
- **用户粒度多租户**：不同用户按各自 org 见各自数据；一个用户可属多组织并切换。
- **越权边界成立**：Agent 无 org/user_id 入参，MCP 从设备凭证解析用户，后端再 SEC-1 复核——三重收敛。
- **可撤销**：设备撤销/过期即时生效（`dev` 声明逐请求校验），不再存在「一把服务 token 泄露即全局」的问题。
- **最小暴露**：Agent 只见 `org_ref`/`device_ref`/`user_ref`，内部主键不外泄。
- **可审计**：身份全流程审计、fail-closed、无明文，满足「敏感操作可追溯」。
- **复用优先**：不新造认证引擎，复用 JWT/SEC-1/TenantScopedRepository/AuditService。

**负面 / 风险 / 代价**
- **新增模型与迁移**：`devices`、`device_pairing_codes` 两表（迁移 `0009`，由 TASK-02 落地）与相应服务/端点；增加实现与测试成本。
- **MCP 需改造**：`mcp/server/auth.py`（静态 `MCP_TOKEN`）与 `biz_client.py`（固定 `BIZ_API_TOKEN`）须改为**按设备凭证解析用户 + 换取短期用户 JWT**（TASK-02M/TASK-06）。改造期须保证**fail-closed**：无设备凭证/未配对/设备失效 → 拒绝，绝不回退到匿名或固定 org。
- **短期 token 轮换**：MCP 需缓存并在临期前用设备凭证换新用户 JWT；实现不当会导致抖动或过期窗口——需明确 `expires_in` 刷新阈值。
- **设备凭证即长期秘密**：泄露等价于该用户该设备的身份。**缓解**：高熵（≥256 bit）、仅存哈希、可轮换/撤销、默认 90 天到期、逐请求设备状态校验、异常锁定与审计。
- **org 提示在 JWT 内**：若未来某路径错误地「只信 JWT org 而不 SEC-1 复核」会破防。**缓解**：本 ADR 与实现强制「SEC-1 每请求复核」，reviewer 必检；禁止任何只信 JWT org 的捷径。
- **依赖短期 token 撤销的边界**：Web 侧普通 user JWT（无 `dev`）不具备逐请求设备校验；Web 会话吊销依赖既有 `is_active`/成员实时校验（已具备）。设备撤销的即时性**专指 MCP 设备**（`dev` 声明路径）。
- **NOT VERIFIED**：真实 MySQL8/Redis 下的配对码原子消费与并发、真实 DSH 桌面 GUI 配对端到端、真实限流——在无真实环境的本阶段标为 **NOT VERIFIED**，以单测/隔离进程验证逻辑正确性。

## 五、与现有实现的关系（Compatibility）

- **不删除、不破坏**现有 `User/Organization/OrganizationMember`、JWT、SEC-1、`TenantContext`、`TenantScopedRepository`、审计、审批。本决策是**在其上叠加**设备/配对与用户级传递。
- **JWT claims 向后兼容**：保留 `sub`（唯一可信）；新增可选 `dev`/`aud`/`jti`/`typ`。旧 token（无 `dev`）行为不变（SEC-1 照常）。
- **`X-Organization-Id` 忽略**语义保持（已有测试）。
- **MCP 历史单组织路径废弃**：`BIZ_API_TOKEN`（固定 org）在 P2.7 后**仅限本地技术验证**且必须默认关闭/不得用于正式环境；正式路径为设备凭证 + 用户 JWT。此点与 `MCP_TOOLS.md` §13「MCP 调用方身份→后端 JWT 的多身份透传……未实现」闭环。

## 六、落地任务与验收映射

| 任务 | 落地内容 | 验收要点 |
|---|---|---|
| TASK-02（backend） | `devices`/`device_pairing_codes` 模型 + 迁移 `0009`；身份映射服务；配对/换 token/组织列表/切换/设备列表/轮换/撤销 API；`get_tenant_context` 支持 `dev` 声明逐请求设备校验 | 迁移 upgrade/downgrade 通过；多组织/切换/撤销/配对过期重放/未认证/跨租户测试通过；无固定单组织兜底 |
| TASK-02M（mcp） | MCP 接受设备凭证→解析用户→换短期用户 JWT；工具无 org/user_id 参数；DSH 插件配对与健康检查 | 多用户不同 org 各见各自数据；无 org 参数越权；未认证/失效拒绝 |
| TASK-04（security） | L1–L4 + 额外检查；本 ADR 的「最小暴露/无明文/fail-closed/设备逐请求校验」纳入安全测试 | L1–L4 全覆盖测试；Reviewer 无 Critical/High |
| TASK-06（mcp/qa） | 用户级身份端到端：Agent 不传 org/user_id；MCP 从上下文解析；后端再校验 Membership | 多组织/无权限场景正确拒绝 |

> **冻结契约的唯一权威**在 [`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md) §9（接口契约）。t2/t3 若需偏离（字段/路径/错误码），须**先**更新本 ADR 与 P2.7_IDENTITY 契约并经 Tech Lead 统一，禁止各自私改。

## 七、参考资料（References）

- [`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md) — 架构、数据流、威胁模型（STRIDE）、冻结接口契约
- [`docs/ADR/0006-device-pairing.md`](0006-device-pairing.md) — 设备配对决策
- [`docs/P2.7_BASELINE.md`](../P2.7_BASELINE.md) §6/§8/§11 — 现状与缺陷
- [`docs/SECURITY.md`](../SECURITY.md) §5（认证与多租户）、§6（审计/审批）、§6.5（DSR 受控 API 的 token/fail-closed 参考模式）
- [`docs/API_SPEC.md`](../API_SPEC.md) §2/§3/§4.3 — JWT、SEC-1、错误码基线
- 代码：`backend/app/security/{jwt,membership,tenant,deps}.py`、`backend/app/middleware/auth.py`、`backend/app/models/{user,organization}.py`、`mcp/server/{auth,biz_client}.py`

---

_（ADR-0005：设计定稿 → 待 Tech Lead/CTO 审核。本 ADR 仅设计，不改代码。真实 MySQL8/Redis/DSH GUI 相关项 NOT VERIFIED。）_
