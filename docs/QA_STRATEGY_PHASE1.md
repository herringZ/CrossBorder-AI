# CrossBorder AI · Phase 1 统一回归与安全测试策略（QA_STRATEGY_PHASE1）

> 任务：**P1-QA Phase 1 统一回归与安全验证（CTO 质量门）**　执行：**QA & Security Engineer（qa）**
> 规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。阶段 0 策略见 [`QA_STRATEGY.md`](QA_STRATEGY.md)，本文件为其 **Phase 1 增补**。
> 覆盖对象：P1-002（真实基础设施）、P1-004（密钥/Token 加密防泄漏）、P1-005（审计/审批）、P1-006（OAuth 安全）、P1-007（DSH MCP E2E）、以及 P1-003 认证/多租户中间件。
> 原则：**复用阶段 0 qa/ 套件不重复造轮子**；真实运行并记录；**未执行项明确标注，绝不标为通过**。

---

## 1. 质量门目标（对应任务 ①–⑥）

| # | 质量门 | QA 手段 | 结果 |
|---|---|---|---|
| ① | 多租户越权自动化（同租户 200 / 跨租户 403 / 不存在 404） | `qa/test_phase1_tenant_auth.py` 驱动**真实后端** `/api/v1/stores` | 通过 |
| ② | 统一认证中间件接入测试 | 同上：缺/非法/篡改/过期 token→401；org 只来自 token；whoami 双注入；/health 公共 | 通过 |
| ③ | 密钥 fail-closed 启动校验 + 泄露扫描（日志/Prompt/MCP 响应不含 token/secret/授权码） | `test_phase1_security_keys.py` + `test_phase1_token_boundary.py` | 通过 |
| ④ | 审计 audit_logs 与 approval_requests 状态流转 | `test_phase1_audit_approval.py` | 通过 |
| ⑤ | OAuth 安全（state 一次性/回调白名单/code 一次性/防重放/PKCE 结论） | `test_phase1_oauth_policy.py` + 平台 `crossborder_oauth/tests`(26) | 通过 |
| ⑥ | Docker 部署检查 | `test_docker_deploy.py`（含 Phase1 密钥/env 检查）+ `docker compose config` | 通过（静态） |
| — | 真实运行 `pytest qa` 与 `pytest backend` 并给真实输出 | 见 §3 / `qa/PHASE1_RUN.md` | 通过 |
| — | 对全部 Phase1 变更做安全/隔离审查并列出分级 blocker | §5 | 完成 |

---

## 2. 复用与新增（不重复造轮子）

- **直接复用（阶段 0）**：`qa/test_tenant_isolation.py`（TenantScopedRepository 单元 + 403 参考接线）、`test_health_contract.py`、`test_shopee_signature.py`、`test_oauth_security.py`（模型级）、`test_token_leakage.py`、`test_docker_deploy.py`、`run_qa.ps1`。
- **Phase 1 新增**（`qa/`）：
  | 文件 | 覆盖 | 用例 |
  |---|---|---|
  | `test_phase1_tenant_auth.py` | 真实后端 多租户 200/403/404 + 认证中间件 401 全谱 + 伪造租户头无效 + contextvar 注入 | 11 |
  | `test_phase1_security_keys.py` | fail-closed 校验（缺失/齐全/生产占位）、repr 隐藏、日志脱敏、响应泄漏扫描、审计脱敏 | 10 |
  | `test_phase1_token_boundary.py` | MCP system_ping 无 token 字段、DSH 不硬编码 Bearer、OAuth 安全视图无 secret、授权码脱敏 | 6 |
  | `test_phase1_audit_approval.py` | audit_logs 脱敏、审批状态机/角色/跨租户/404/409、requires_approval 守卫 | 6 |
  | `test_phase1_oauth_policy.py` | state Hash+会话绑定、redirect fail-closed、code 一次性、PKCE 结论、Token 加密往返+安全视图 | 9 |
- **平台全量（P1-006 自测，QA 一并纳入回归）**：`platform/crossborder_oauth/tests`（26）——DB 级 state 一次性/重放/过期/跨租户、回调编排、刷新退避告警、Token 加密落库。
- **合计**：`pytest qa` = 81 用例（阶段 0 的 37 + Phase 1 新增 44）；`pytest backend` = 39 passed / 3 skipped；平台 OAuth 26 passed。

---

## 3. 真实运行结果（见 `qa/PHASE1_RUN.md` 原始输出）

| 命令 | 结果 |
|---|---|
| `cd backend && python -m pytest` | **39 passed, 3 skipped**（跳过=集成用例需真实中间件） |
| `python -m pytest qa -q` | **81 passed** |
| `python -m pytest platform/crossborder_oauth/tests -q` | **26 passed** |
| `python platform/mock/test_shopee_sign.py` / `self_test.py` | 11 OK / 5-5 MOCK |
| `docker compose -f docker-compose.yml config --quiet` | **exit 0**（mysql/redis/worker/backend） |
| `& .\qa\run_qa.ps1` | **QA RESULT: ALL PASS** |

---

## 4. 各质量门测试设计要点

### ① 多租户越权（真实后端，非参考应用）
- 内存 SQLite + `app.dependency_overrides[get_db]`；JWT 由 `app.security.jwt.encode_hs256` 签发。
- 断言：列表仅本租户；`GET /stores/{A}`(orgA token)=200；`GET /stores/{B}`(orgA token)=**403**；不存在=**404**；伪造 `X-Organization-Id` 仍 403。
- 关键点：`organization_id` 仅来自 JWT claims（`app/security/auth.py`），不接受任何客户端租户标识。

### ② 统一认证中间件
- `AuthMiddleware` 注入 `scope["state"].tenant_context` + contextvar；`get_tenant_context` 依赖对受保护路由缺失即 **401**。
- 断言：缺 token / 非法 / 篡改签名 / 过期 → 401；`/health/live` 无 token 仍 200；`/whoami` 证明 state 与 contextvar 均为 orgA；`/health`、`/` 保持公共。

### ③ 密钥 fail-closed + 防泄漏
- `validate_security_configuration`：缺 `CREDENTIAL_ENCRYPTION_KEY/LICENSE_CODE_PEPPER/AUTH_JWT_SECRET`（auth 开）→ `SecurityConfigError`，**报错只列变量名**；生产拒绝 change-me；`repr(settings)` 不含密钥。
- 日志：`SecretRedactionFilter` + `install_secret_redaction` 抹除明文。
- 响应泄漏扫描：`/health/live` `/api/v1/stores/1` `/api/v1/whoami` 响应正文不含任何已知密钥明文。
- MCP/Prompt 边界：`mcp/server/app.py` 的 `system_ping` 源码无 token 字段、令牌只从 `os.environ MCP_TOKEN` 读取；OAuth `TokenView`/`OAuthCallbackResult.as_dict` 无 secret 字段；授权码 `code` 在审计脱敏中 → `***REDACTED***`。

### ④ 审计 + 审批
- 审计：`AuditService.record` 脱敏（token/password/已知 pepper）不落库。
- 状态机：pending→approved/rejected/cancelled，终态不可变（二次审批 **409**）；跨租户 **403**、不存在 **404**；审批需 owner/admin（operator → **403**）；流转写 `audit_logs`（approval.create/approved）；`@requires_approval` 未审批/动作不匹配拒绝、审批后放行。

### ⑤ OAuth 安全
- state：`HMAC_SHA256(secret, raw+"\x1f"+session)` 只存 Hash；会话绑定；条件 UPDATE 原子一次性；过期拒绝（平台套件 DB 级验证重放/并发）。
- redirect：绝对地址 + https（回环例外）+ host/URI 白名单；**空白名单 fail-closed**。
- code：`SHA-256` 幂等门 `SETNX`；与 state 单次消费构成双层防重放。
- **PKCE：官方文档未明确 → status=unverified（待验证），默认关闭**；授权链接默认不发 `code_challenge`。依据 `open.shopee.com/developer-guide/20`、`/16`。
- Token：`EncryptedString`（P1-004 MultiFernet）落库；对外仅 `TokenView`/`safe_summary`（无 secret，mask=`***`）。

### ⑥ Docker 部署
- 静态：服务齐全、healthcheck、depends_on、非 root、`compose config` 合法；`.env.example` 完整列出三个必需密钥；compose 不硬编码密钥、引用 `.env`。
- **容器真实启动未执行**（Docker 引擎不可用）——见 §6 与 §5 发现 DEP-1。

---

## 5. Phase 1 安全 / 隔离审查（P1-002~P1-007）

分级：**Blocker（发布前必须修复）> High > Medium > Low**。审查依据：代码走查 + §3 可执行测试；环境类未验证单列 §6。

| ID | 关联 | 发现 | 等级 | 处理建议 |
|---|---|---|---|---|
| **DEP-1** | P1-002/P1-004 | **compose 未强制注入关键密钥**：backend/worker 仅 `env_file: .env (required:false)`，未显式传 `CREDENTIAL_ENCRYPTION_KEY/LICENSE_CODE_PEPPER/AUTH_JWT_SECRET`。P1-004 启动 fail-closed 生效后，**无 .env 或 .env 缺项时后端容器启动即抛 `SecurityConfigError` 崩溃**（静态推导，运行期未观测因 daemon 不可用）。 | **Blocker（部署）** | compose 改为 `env_file` required:true 或显式 `environment: CREDENTIAL_ENCRYPTION_KEY: ${CREDENTIAL_ENCRYPTION_KEY:?err}`；部署文档前置说明。代码 fail-closed 本身正确，问题在编排未保证密钥供给。 |
| **ENV-1** | P1-002 | 真实 MySQL8/Redis/Backend/Worker 容器链路、真实 MySQL 迁移与加密列 at-rest、Redis 去重、Celery 真实执行 **全部未验证**（HypervisorPresent=False、WSL docker-desktop Stopped）。 | **High（验证缺口）** | 在具备 Docker+虚拟化的 CI/宿主重跑 `scripts/verify_infra.ps1`，落库验证 `platform_credentials.secret_value` 为密文、`alembic upgrade head` 0001→0004、worker ping。 |
| SEC-1 | P1-003 | `tenant_context_from_claims` 直接信任 JWT 内 `org/role`，未在服务端校验用户-组织成员关系（membership）。HS256 密钥服务端持有前提下可接受，但令牌一旦由外部/弱签发源产生即可伪造高权限角色。 | Medium | 短期令牌 + 签发侧受控；后续加入 `organization_members` 校验（org 内存在且角色匹配）。 |
| JWT-1 | P1-003/P1-004 | 仅 HS256、单一共享密钥、无 JWT 密钥轮换/`kid`（按 captain 决策先 HS256）。 | Medium | 文档化为后续 RS256 计划；增加密钥轮换/`kid` 与短 TTL。 |
| AUD-1 | P1-005 | `audit_logs` 应用层 append-only，但 DB 无触发器/约束阻止 UPDATE/DELETE；高权限 DB 账户可篡改。 | Medium | 生产限制写权限（仅 INSERT）或加触发器；审计表独立库/只增权限。 |
| AUD-2 | P1-005 | 审计/审批脱敏正则含 `code`，会误脱敏 `country_code/product_code/zipcode` 等合法字段（过度脱敏，非泄漏）。 | Low | 收窄敏感键匹配（精确 `authorization_code`/`*token*`/`secret` 等），避免业务字段丢失。 |
| OAUTH-1 | P1-006 | `RedisCodeConsumptionStore`（生产多实例去重）**未在真实 Redis 验证**；单进程 InMemory 已验证。 | Medium | 具备 Redis 后补 NX/EX 实测；不可用时生产禁用多实例回调或加分布式锁。 |
| OAUTH-2 | P1-006 | Token 刷新退避/告警为**占位**：attempt/next_retry 未持久化、无 Celery 调度接线，进程重启丢失。 | Medium | 接入 Celery 定时任务 + 持久化 attempt；生产前补齐。 |
| OAUTH-3 | P1-006 | PKCE 官方支持未核实，默认关闭（`status=unverified`）。 | Low（如实标注） | 保留 unverified；官方确认后再启用，勿假设支持。 |
| API-1 | P1-005/P1-003 | 未配置 CORS / 安全响应头 / 关闭生产 `/docs`；Web SaaS 跨域与生产信息面需网关处理。 | Low | 网关层加 CORS 白名单、HSTS、CSP；生产 `docs_url=None`。 |
| MCP-1 | P1-007 | MCP 认证为静态 Bearer + 无 TLS（阶段 0 遗留，P1-007 沿用）。 | Low | 生产换 OAuth2/短期令牌 + TLS；`system_ping` 已确认无敏感字段。 |

**判定：**
- **代码级安全能力通过**：多租户 403、认证 401、fail-closed、脱敏/防泄漏、审计/审批状态机、OAuth 五项不变量均以真实用例验证。
- **发布级 Blocker 1 项：DEP-1（compose 密钥注入）** 必须修复后才可执行真实 `docker compose up` 全链路（与 ENV-1 联动）。
- **High 1 项：ENV-1（真实中间件未验证）** —— 属环境限制，需在可用环境补跑，**不得视为已通过**。

---

## 6. 未执行 / 环境限制（如实，禁止标为通过）

| 项 | 原因 | 归属 |
|---|---|---|
| `docker compose up --build`（MySQL8/Redis/Backend/Worker） | 本机 Docker 引擎不可用（HypervisorPresent=False，WSL docker-desktop Stopped，pipe not found） | P1-002 遗留 |
| 真实 MySQL 迁移 + 加密列 at-rest | 同上；仅 SQLite 替身执行 | P1-002/P1-004 |
| `RedisCodeConsumptionStore` 真实 Redis | 无真实 Redis | P1-006 |
| Celery Worker 真实执行 | 无 broker/worker | P1-002 |
| DSH 插件层 `system_ping` 真实调用 | DSH Agent（P1-007）已在隔离 profile 端到端验证，QA 不重复执行；QA 仅做 Token 边界静态/视图审查 | P1-007 |
| 真实 Shopee 授权/Token 兑换 | 无 Partner App/授权（Mock） | P1-006 |

---

## 7. 运行手册（本地 / CI）

```powershell
# 0) venv + 依赖
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r backend/requirements-dev.txt

# 1) 后端套件（39 passed, 3 skipped）
cd backend; python -m pytest; cd ..

# 2) QA 统一回归（81 passed）
python -m pytest qa -v

# 3) 平台 OAuth 安全层（26 passed）
python -m pytest platform/crossborder_oauth/tests -q

# 4) 平台签名 + Docker 静态校验
python platform/mock/test_shopee_sign.py
python platform/mock/self_test.py
docker compose -f docker-compose.yml config --quiet

# 5) 一键
& .\qa\run_qa.ps1

# 6) 具备 Docker/MySQL/Redis 时补真实链路（ENV-1）
pwsh -File scripts\verify_infra.ps1      # 由 P1-002 提供
```

CI 建议：Gate-0 运行步骤 1/2/3/4；Gate-Release 额外在带 Docker 的 runner 运行步骤 6，并把 `alembic upgrade head` 与 `platform_credentials.secret_value` 密文断言纳入。

---

## 8. 交付物

- 本文档：`docs/QA_STRATEGY_PHASE1.md`（质量门映射 + 六大领域策略 + 真实结果 + 分级审查/Blocker）。
- 运行记录：`qa/PHASE1_RUN.md`（真实命令与输出）。
- Phase 1 用例：`qa/test_phase1_tenant_auth.py`、`test_phase1_security_keys.py`、`test_phase1_token_boundary.py`、`test_phase1_audit_approval.py`、`test_phase1_oauth_policy.py`；`qa/test_docker_deploy.py` 增补 2 项。
- 复用：阶段 0 `qa/` 套件 + `qa/run_qa.ps1`（已加入平台 OAuth 步骤）。
