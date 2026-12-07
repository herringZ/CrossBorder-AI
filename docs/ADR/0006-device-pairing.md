# ADR-0006：设备配对采用「一次性短时哈希配对码 + 高熵设备凭证（可轮换/可撤销）」

- **状态**：提议（Proposed，待 Tech Lead / CTO 审核；本轮仅设计，不改代码）
- **日期**：2026-12-08
- **决策者**：Security Agent（主笔）→ 待 Tech Lead 统一、CTO 批准；实现：Backend（TASK-02）/ MCP（TASK-02M）
- **关联任务**：TASK-01（本 ADR）、TASK-02（后端配对模型/API）、TASK-02M（MCP 设备凭证接入）、TASK-04（安全整改）
- **关联文档**：[`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md)、[`docs/ADR/0005-mcp-multi-tenant-identity.md`](0005-mcp-multi-tenant-identity.md)、[`docs/SECURITY.md`](../SECURITY.md) §4（Hash-only 先例）、§6.5（一次性 token 绑定/fail-closed 先例）
- **Supersedes**：无

---

## 一、背景（Context）

ADR-0005 决定 MCP 走「用户级身份」，前提是**每个 DSH 设备能安全地拿到"我是谁"的凭据**。这需要一个**设备配对（device pairing）**过程：用户在已登录的 Web 工作台证明「我是这个账号」，并授权某台设备（DSH 桌面）代表自己调用 MCP。若配对机制设计不当，会出现：

- **配对码被猜测/暴力枚举** → 攻击者把自己的设备绑定到受害者账号；
- **配对码泄露/重放** → 同一码被多次兑换、或过期后仍可用；
- **设备凭证明文落库/落日志** → 库或日志泄露即全量设备沦陷；
- **无法撤销/轮换** → 设备丢失后无法止损；
- **配对过程不可审计** → 无法追责「哪台设备在何时被谁配对」。

现有系统已有可借鉴的安全先例（**复用模式，不新造引擎**）：
- **Hash-only**：激活码 `code_hash = HMAC-SHA256(code, LICENSE_CODE_PEPPER)`、OAuth `state_token_hash` 只存 Hash（`SECURITY.md` §4）。
- **一次性 + 原子消费**：OAuth state `UPDATE ... WHERE status='pending'` 原子置 consumed（`rowcount==1` 才成功，防重放，`SECURITY.md` §9.1）。
- **一次性 token 绑定**：PII DSR 的 `confirm_token` 存 hash、短 TTL、绑定 user+org+action、**仅发起人可用**（`SECURITY.md` §6.5）。
- **审计 fail-closed**：`AuditService.record` + `sanitize_detail`（`SECURITY.md` §6.1）。

## 二、决策（Decision）

采用「**一次性短时哈希配对码换取高熵设备凭证**」的两段式配对。核心决策 7 条：

1. **两段式**：① 用户在已登录（Web JWT）的会话中**生成一次性配对码**；② DSH/MCP 客户端**提交配对码换取设备凭证**。配对码只负责「一次性把一台设备绑到当前用户」，兑换后即作废。

2. **配对码：一次性 / 短时 / 只存 Hash / 限次 / 防重放**
   - 高熵：≥ 40 bit（如 8 字符 Crockford Base32，形如 `XXXX-XXXX`），配合限次与短 TTL，枚举不可行。
   - **只存 Hash**：`code_hash = HMAC-SHA256(code, PAIRING_CODE_PEPPER)`（constant-time 比较）；明文仅在创建响应中返回一次。
   - **短 TTL**：默认 **300s（最大 600s）**（`PAIRING_CODE_TTL_SECONDS`）。
   - **限次**：默认最多 **5 次**兑换尝试（`PAIRING_CODE_MAX_ATTEMPTS`）；超限即锁定/作废，写 `identity.pairing_failed` 审计。
   - **防重放（原子消费）**：兑换成功时以 `UPDATE ... SET status='consumed', consumed_at=..., consumed_device_id=... WHERE id=:id AND status='pending'` 原子置位，**`rowcount==1` 才算成功**；并发/重放仅一次成功，其余返回 409 `pairing_code_replayed`。
   - **绑定签发人**：配对码记录 `user_id`（签发人），兑换出的设备只绑定该 user。

3. **设备凭证：高熵 / 仅存 Hash / 可轮换 / 可撤销 / 会过期**
   - 高熵：≥ 256 bit 随机（32 字节 base64url，形如设备 secret），**仅返回一次**。
   - **只存 Hash**：`credential_hash = HMAC-SHA256(secret, DEVICE_CREDENTIAL_PEPPER)`；另存 `credential_prefix`（末 4 位）仅用于展示，不足以重建。
   - **轮换**：`POST /devices/{device_ref}/rotate` 生成新 secret 并递增 `credential_version`，**旧 secret 立即失效**（写 `identity.device_credential_rotated` 审计）。
   - **撤销**：`DELETE /devices/{device_ref}` 置 `status=revoked` 并清空 `credential_hash`；撤销即时生效（MCP 换 token 立即 401；已签发含 `dev` 的用户 JWT 由后端逐请求校验设备状态后拒绝）。
   - **过期**：`expires_at`（默认 90 天，`DEVICE_CREDENTIAL_TTL_DAYS`）；过期即拒，需重新配对或轮换。

4. **设备为「用户级」实体（非严格租户级）。** `devices.user_id` 为归属；`devices.organization_id` 表示**活动组织**（可空，配对后可经组织切换写入），**不套 `TenantMixin`**（与 `User` 一样属于跨租户的用户级实体）。访问控制以「设备归属该 user」为准；org 校验仍由 SEC-1 独立完成。

5. **失败不泄露、不降级（fail-closed）。** 配对码无效/过期/已消费/超限一律**统一拒绝且不区分"码是否存在"**（避免探测）；无有效设备凭证的 MCP 请求**拒绝**，绝不回退到匿名/固定 org；审计写入失败则拒绝执行。

6. **全程审计、无明文。** 事件：`identity.pairing_code_created / identity.pairing_failed / identity.device_paired / identity.device_credential_rotated / identity.device_revoked`。`detail` 仅含 `code_ref/device_ref/user_ref/platform/attempts/reason` 等，**绝不记录配对码明文、设备 secret、token 明文**（`sanitize_detail`）。

7. **限流 / 锁定。** 按 `user_id`（生成配对码）与 `client`（兑换）限流；设备凭证兑换失败累计 `failed_attempts`，达阈值 `locked_until` 临时锁定；超限 429 `rate_limited` / `too_many_attempts`。

> 数据模型（`devices`、`device_pairing_codes`）、状态机、接口契约（路径/字段/错误码）与威胁建模的权威定义见 [`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md) §4/§8/§9/§13。

## 三、备选方案与取舍（Alternatives）

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 用户直接粘贴明文长期 `API Key` 到 DSH | 实现最简 | 明文易泄露（贴进配置/日志/剪贴板）、无一次性、无轮换体验、泄露即长期沦陷 | **否决** |
| B. 6 位纯数字配对码、不存 Hash、不限期次 | 用户友好（易输入） | 仅 ~20 bit，短时窗内可枚举；明文存库风险；无防重放设计 | **否决**（不满足安全基线） |
| C. 一次性短时哈希配对码 + 高熵设备凭证（本决策）| 一次性绑定、不可枚举、仅存 Hash、可轮换/撤销、可审计 | 需两表 + 兑换端点 + 原子消费/限次实现；用户需两步操作 | **采纳** |
| D. OAuth2 Device Authorization Grant（RFC 8628）标准设备流 | 标准、成熟、有 `user_code`/`device_code` 分离 | DSH 客户端与后端均未接入；实现与联调成本高；本阶段无真实环境可验证 | **推迟**（记为长期演进，接口设计已尽量对齐其思想） |
| E. 预共享密钥（PSK）/ 运维手工下发设备凭证 | 简单 | 无法自助撤销、无用户自助配对、分发渠道不安全 | **否决** |

**采纳 C 的理由**：C 在**不引入新协议栈**的前提下满足「一次性/短时/hash/限次/防重放/审计」全部要求，且可**完全以单测验证**（atomic UPDATE、constant-time、限次、重放）。D 是长期方向，但本阶段无真实 DSH/后端联调条件，标 **NOT VERIFIED** 风险高，故推迟。

## 四、后果（Consequences）

**正面**
- 设备绑定安全：配对码一次性 + 短 TTL + ≥40bit + 限次 → 暴力/重放不可行。
- 秘密不落明文：配对码/设备凭证均只存 HMAC 哈希，库/日志泄露不直接可用。
- 可运维：轮换/撤销/过期齐备，设备丢失可即时止损。
- 可追溯：配对/轮换/撤销全程审计（无明文），fail-closed。

**负面 / 风险 / 代价**
- **两表 + 端点 + 原子消费**：实现与测试成本；原子消费依赖 DB 条件更新（`rowcount==1`）。
- **配对码可用性窗口**：若用户 5 分钟内未输入则过期，需重新生成（UX 代价，可接受）。
- **设备凭证是长期秘密**：一旦泄露等价该用户该设备身份。缓解见 §二.3（高熵/哈希/轮换/撤销/过期/逐请求校验/锁定）。
- **算法/哈希依赖 pepper 管理**：`PAIRING_CODE_PEPPER`/`DEVICE_CREDENTIAL_PEPPER` 缺失必须 **fail-closed**（拒绝配对/兑换），不得退化为无 pepper 的裸哈希或明文；纳入启动期密钥校验清单。
- **NOT VERIFIED**：真实 MySQL8 InnoDB 下原子消费并发正确性、真实 Redis 限流/锁定、真实 DSH GUI 配对端到端——本阶段以**并发单测 + 隔离进程**验证逻辑，上述项如实标 **NOT VERIFIED**。

## 五、与现有实现的关系（Compatibility）

- 复用 `SECURITY.md` §4 的 **Hash-only** 与 §9.1 的**原子一次性消费**模式，以及 §6.1 的**审计脱敏**，不新造加密/审计引擎。
- 新增 `devices`、`device_pairing_codes` 两表（迁移 `0009`，TASK-02 落地），不改动既有表。
- MCP 侧 `mcp/server/auth.py` 的静态 `MCP_TOKEN` 由「设备凭证解析」替代（TASK-02M），`mcp/server/biz_client.py` 的固定 `BIZ_API_TOKEN` 由「短期用户 JWT」替代（ADR-0005）。
- 本地技术验证若仍需静态 token，必须**显式开关**且默认关闭、不得用于正式环境，并在文档标识为 dev-only。

## 六、落地任务与验收映射

| 任务 | 落地内容 | 验收要点 |
|---|---|---|
| TASK-02（backend） | `devices`/`device_pairing_codes` 模型 + 迁移 `0009`；配对码生成/兑换、设备列表/轮换/撤销、token 换取端点；原子消费/限次/锁定/审计 | 一次性（重放 409）、过期 400、限次 429/锁定、撤销即时 401、轮换旧凭证失效、跨用户越权拒绝、无明文落库/日志 |
| TASK-02M（mcp） | DSH 设备凭证配对接入；设备凭证→用户 JWT；撤销后拒绝 | 未配对/失效设备拒绝；多设备互不影响；撤销即时生效 |
| TASK-04（security） | 配对重放/暴力/限次/撤销/Secret 泄露/日志脱敏纳入安全测试 | 与 L1–L4 一并回归 |

## 七、参考资料（References）

- [`docs/P2.7_IDENTITY.md`](../P2.7_IDENTITY.md) — 设备配对状态机、数据模型、接口契约、威胁模型
- [`docs/ADR/0005-mcp-multi-tenant-identity.md`](0005-mcp-multi-tenant-identity.md) — 用户级身份与组织权威解析
- [`docs/SECURITY.md`](../SECURITY.md) §4（激活码/state 只存 Hash）、§6.1（审计脱敏）、§6.5（一次性 token 绑定/fail-closed）、§9.1（state 原子消费）
- `backend/app/security/license.py`（HMAC Hash + `compare_digest` 先例）、`backend/app/services/audit_service.py`（脱敏审计）

---

_（ADR-0006：设计定稿 → 待 Tech Lead/CTO 审核。本轮仅设计，不改代码。真实 MySQL8/Redis/DSH GUI 相关项 NOT VERIFIED。）_
