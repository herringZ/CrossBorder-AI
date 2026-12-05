# CrossBorder AI · Phase 1 验收报告（ACCEPTANCE_PHASE1）

> 任务：**P1-ACCEPT Phase 1 验收报告与 CTO 提交材料**　执行：**Docs Agent（docs）**
> 规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)、CTO Phase 1 指令「四、阶段验收」。阶段 0 验收见 [`ACCEPTANCE_STAGE0.md`](ACCEPTANCE_STAGE0.md)。
> 原则：**真实结果为准**；环境受限未执行项**绝不计为通过**；未验证项如实标注。

| 项 | 内容 |
|---|---|
| 阶段 | Phase 1 — 工程加固与真实能力验证 |
| 汇总日期 | 2026-12-05（Asia/Shanghai） |
| 执行环境 | Windows / PowerShell；**Python 3.12.13**（`backend/.venv`）；Docker CLI 28.3.0 / Compose v2.38.1；Node v24.15.0 |
| 覆盖任务 | P1-001 ~ P1-008、P1-QA、P1-FIX-01（共 11 项），本报告=P1-ACCEPT |
| 当日复跑 | backend `39 passed/3 skipped`；QA `81 passed`；平台 OAuth `26 passed`；签名 `11 OK` + `5/5` MOCK；compose 校验见 §③ |

---

## 一、验收结论摘要

**结论：Phase 1 代码/契约/安全能力层验收通过（多租户 403、认证 401、密钥 fail-closed、防泄漏、审计/审批状态机、OAuth 五项不变量、DSH 真实端到端调用均已真实用例验证）；真实容器链路（ENV-1：MySQL8/Redis/Backend/Worker、at-rest 加密、Redis 去重、Celery）因本机 Docker 引擎不可用仍未验证，如实保留为环境受限项。**

- 任务：**11 项全部完成（含 P1-FIX-01 修复已生效并收口，t21），0 项失败**。
- 部署 Blocker **DEP-1**：**已定位 + 已修复（P1-FIX-01 t21，compose 采用 `${VAR:?}` 显式注入）**，见 §③/§⑦。
- **ENV-1**（真实中间件链路）：**未验证**，需 CTO 提供启用虚拟化的验证机或 CI，见 §③/§⑤/§⑩。
- 真实测试**当日复跑全部通过**，与各任务原始记录一致，无编造。

---

## 二、① 任务完成情况（P1-001 ~ P1-008 + P1-QA + P1-FIX-01）

| 任务 | 名称 | 归属 | 状态 | 判定 | 证据（路径） |
|---|---|---|---|---|---|
| **P1-001** | 统一 Python 3.12 环境与依赖锁定 | Backend | 已完成 | **达成** | `backend/.venv`（CPython 3.12.13）、`backend/requirements.lock.txt`(48 行)、`backend/constraints.txt`(13 行)、`scripts/setup_env.ps1`、`backend/README.md` |
| **P1-002** | 真实基础设施运行（MySQL8/Redis/Backend/Worker+迁移+Celery） | Backend | 已完成（容器链路未验证） | **部分达成** | [`docs/runlogs/P1-002-summary.md`](runlogs/P1-002-summary.md)、`P1-002-docker-attempt.log`、`P1-002-local-partial.log`、`scripts/verify_infra.ps1` |
| **P1-003** | 统一认证中间件与多租户隔离（越权 403） | Backend | 已完成 | **达成** | `app/middleware/auth.py`、`app/security/auth.py`、`app/security/context.py`、`app/security/deps.py`、`app/api/authz.py`、`app/api/stores.py`、`qa/test_phase1_tenant_auth.py` |
| **P1-004** | 安全密钥管理与 Token 加密/防泄漏 | Backend | 已完成 | **达成** | `app/core/security_checks.py`、`app/core/redaction.py`、`app/core/crypto.py`(MultiFernet)、`app/core/logging.py`、`alembic/versions/0003_encryption_key_version.py`、`qa/test_phase1_security_keys.py`、`qa/test_phase1_token_boundary.py` |
| **P1-005** | 审计日志与审批流（audit_logs/approval_requests） | Backend | 已完成 | **达成** | `app/models/audit.py`、`app/models/approval.py`、`app/services/audit_service.py`、`app/services/approval_service.py`、`app/security/approval.py`、`app/api/approvals.py`、`alembic/versions/0004_audit_approval.py`、`backend/tests/test_audit_approval.py` |
| **P1-006** | OAuth 安全加固（State/白名单/一次性Code/PKCE核实/Token加密） | Platform | 已完成 | **达成**（安全层；PKCE=unverified） | `platform/crossborder_oauth/*`（state/redirect/code_store/tokens/refresh/pkce/callback…）、`platform/crossborder_oauth/tests/test_oauth_security.py`(26)、`docs/SHOPEE_INTEGRATION.md §39–45`、`docs/SECURITY.md §9` |
| **P1-007** | DSH 受控会话 MCP 端到端验证（system_ping） | DSH | 已完成 | **达成（真实端到端）** | [`mcp/e2e/e2e-run.events.txt`](../mcp/e2e/e2e-run.events.txt)、`mcp/e2e/e2e-run.jsonl`、`mcp/e2e/install_e2e_profile.ps1`、`mcp/e2e/rollback_e2e.ps1`、`mcp/e2e/overlay.p1e2e.yml` |
| **P1-008** | Shopee 真实接入准备（资质/站点/权限/凭证清单） | Platform | 已完成 | **达成（准备层，M0 Mock）** | [`platform/prep/PHASE1_SHOPEE_PREP.md`](../platform/prep/PHASE1_SHOPEE_PREP.md)、`platform/prep/CREDENTIALS_CHECKLIST.md`、`docs/SHOPEE_INTEGRATION.md §31–38` |
| **P1-QA** | Phase 1 统一回归与安全验证 | QA | 已完成 | **达成** | [`docs/QA_STRATEGY_PHASE1.md`](QA_STRATEGY_PHASE1.md)、`qa/test_phase1_*.py`、`qa/PHASE1_RUN.md`、`qa/run_qa.ps1` |
| **P1-FIX-01** | 修复 DEP-1：compose 显式注入必需密钥（fail-closed） | Backend | **已完成（t21 收口）** | **达成（修复已生效，captain 已复验 fail-closed）** | [`docker-compose.yml`](../docker-compose.yml) 第 58–60 / 91–93 行 `${VAR:?}`；静态校验见 §③ |
| **P1-ACCEPT** | Phase 1 验收报告与 CTO 提交材料 | Docs | 已完成 | **达成** | 本文件 |

> 「达成」= 该任务目标在本环境可达且已验证；「部分达成」= 契约/协议/文档层已验证但真实中间件端到端受环境限制未执行；「未达成」= 无有效证据（本阶段无）。

---

## 三、② 文件变更清单（按任务 / 路径）

> 仅列关键新增/变更；完整以各任务报告为准。所有路径位于工作区 `E:\Project\crossborder-ai`。

### P1-001（环境/依赖）
`backend/requirements.lock.txt`、`backend/constraints.txt`、`scripts/setup_env.ps1`、`backend/README.md`（环境章节）、`backend/.venv/`（3.12.13，本地）、根 `.gitignore`（核对）

### P1-002（基础设施运行/留证）
`scripts/verify_infra.ps1`、`docs/runlogs/P1-002-docker-attempt.log`、`docs/runlogs/P1-002-local-partial.log`、`docs/runlogs/P1-002-summary.md`

### P1-003（认证/多租户）
`app/middleware/auth.py`、`app/security/auth.py`、`app/security/context.py`、`app/security/deps.py`、`app/security/errors.py`、`app/security/jwt.py`、`app/api/authz.py`、`app/api/stores.py`、`app/repositories/store.py`、`app/services/store_service.py`、`backend/tests/test_tenant_isolation.py`

### P1-004（密钥/加密/防泄漏）
`app/core/security_checks.py`、`app/core/redaction.py`、`app/core/crypto.py`、`app/core/logging.py`、`app/core/config.py`、`app/models/platform.py`、`app/models/oauth.py`、`alembic/versions/0003_encryption_key_version.py`、`backend/tests/test_security_hardening.py`、`.env.example`

### P1-005（审计/审批）
`app/models/audit.py`、`app/models/approval.py`、`app/models/enums.py`、`app/services/audit_service.py`、`app/services/approval_service.py`、`app/repositories/approval.py`、`app/security/approval.py`、`app/api/approvals.py`、`app/api/exception_handlers.py`、`app/db/types.py`、`alembic/versions/0004_audit_approval.py`、`backend/tests/test_audit_approval.py`

### P1-006（OAuth 安全）
`platform/crossborder_oauth/`：`state.py`、`redirect.py`、`code_store.py`、`tokens.py`、`refresh.py`、`exchange.py`、`pkce.py`、`callback.py`、`config.py`、`common.py`、`errors.py`、`README.md`、`tests/test_oauth_security.py`

### P1-007（DSH E2E）
`mcp/e2e/install_e2e_profile.ps1`、`mcp/e2e/overlay.p1e2e.yml`、`mcp/e2e/run_e2e.ps1`、`mcp/e2e/rollback_e2e.ps1`、`mcp/e2e/e2e-run.events.txt`、`mcp/e2e/e2e-run.jsonl`、`mcp/README.md`

### P1-008（Shopee 准备）
`platform/prep/PHASE1_SHOPEE_PREP.md`、`platform/prep/CREDENTIALS_CHECKLIST.md`、`docs/SHOPEE_INTEGRATION.md`（第三部分 §31–38）

### P1-QA（回归/安全）
`docs/QA_STRATEGY_PHASE1.md`、`qa/PHASE1_RUN.md`、`qa/test_phase1_tenant_auth.py`、`qa/test_phase1_security_keys.py`、`qa/test_phase1_token_boundary.py`、`qa/test_phase1_audit_approval.py`、`qa/test_phase1_oauth_policy.py`、`qa/test_docker_deploy.py`（增补）、`qa/conftest.py`、`qa/run_qa.ps1`

### P1-FIX-01（DEP-1 修复）
`docker-compose.yml`（backend/worker 增加 `CREDENTIAL_ENCRYPTION_KEY/LICENSE_CODE_PEPPER/AUTH_JWT_SECRET: ${VAR:?}`）、`README.md` / `.env.example`（密钥必填说明，随 t21 收口）

---

## 四、③ Docker 运行记录（如实：环境限制）

来源：[`docs/runlogs/P1-002-summary.md`](runlogs/P1-002-summary.md) + `P1-002-docker-attempt.log`。

**环境事实（真实采集）**：`HypervisorPresent = False`（未启用硬件虚拟化）；WSL `docker-desktop` 发行版 Stopped（启动报 `HCS_E_SERVICE_NOT_AVAILABLE`）；`docker info` Server 段：`open //./pipe/dockerDesktopLinuxEngine: ... not found`。

| 命令 | 真实结果 |
|---|---|
| `docker compose config --quiet`（无密钥变量） | **fail-closed 生效**：报 `required variable CREDENTIAL_ENCRYPTION_KEY is missing` |
| `docker compose config --quiet`（三密钥齐备） | **exit 0**（本次复跑确认，`mysql/redis/backend/worker` 4 服务） |
| `docker compose build` | **exit 1** — pipe dockerDesktopLinuxEngine not found（引擎未运行） |
| `docker compose up -d` | **exit 1** — unable to get image 'redis:7-alpine'；pipe not found |
| `docker compose ps` | **exit 1** — 同一 pipe 错误 |
| `wsl -d docker-desktop -e /bin/true` | `HCS_E_SERVICE_NOT_AVAILABLE` |

**判定：容器真实启动链路 = 未验证（NOT verified）**（环境限制，非代码缺陷）。编排文件本身**校验通过**；DEP-1 修复后，缺失密钥会在编排层直接失败（fail-closed），符合 P1-004 启动期策略。
**复现步骤/CI 方案**：见 `P1-002-summary.md §4–§5` 与 `scripts/verify_infra.ps1`（启用虚拟化的机器或 CI service 容器重跑）。

---

## 五、④ MySQL 迁移结果

来源：`P1-002-local-partial.log`（SQLite 替身，**非 MySQL**）。

| 项 | 结果 |
|---|---|
| `alembic upgrade head`（SQLite 替身） | **exit 0**；迁移链 `0001→0002→0003→0004` 全部执行 |
| 迁移头 | `alembic_version = 0004_audit_approval` |
| 表数量 | **15 张**（含 `audit_logs`、`approval_requests`；含 `alembic_version`） |
| 后端启动 + 健康检查（SQLite 替身 + 三密钥 fail-closed 通过） | `/health/live`=**200**；`/health`=**503**（`db` ok(SQLite)、`redis` down、`worker` down，符合预期降级） |
| **真实 MySQL 8 执行迁移 + 加密列 at-rest 落库** | **未验证**（本机无 MySQL/Docker）→ 归属 ENV-1 |

**判定：迁移脚本可执行性 = 达成（SQLite 替身）；真实 MySQL 落库 = 未验证。**

---

## 六、⑤ Redis / Celery 真实执行记录

| 项 | 结果 | 说明 |
|---|---|---|
| 真实 Redis 连接（PING） | **未验证** | 本机无 Redis 服务；`/health` 中 `redis: down` |
| 真实 Celery Worker 执行 | **未验证** | 本机无 broker/worker；`/health` 中 `worker: down` |
| `ping` 任务单元验证 | 通过（同步 `apply()`，见阶段 0 `backend/tests/test_worker.py`） | 非真实 worker 进程 |
| `RedisCodeConsumptionStore` 生产多实例去重 | **未验证**（仅 InMemory 单进程验证，见 `QA_STRATEGY_PHASE1` OAUTH-1） | 需真实 Redis 补 NX/EX 实测 |

**判定：Redis/Celery 真实链路 = 未验证（环境限制）**。`scripts/verify_infra.ps1` 已含 `redis-cli ping` 与 `celery inspect ping` 步骤，供具备环境时复验。

---

## 七、⑥ 多租户测试结果（真实通过）

来源：`qa/test_phase1_tenant_auth.py`（驱动**真实后端**，非参考应用）+ `backend/tests/test_tenant_isolation.py` + `qa/test_phase1_audit_approval.py`。

| 场景 | 期望 | 结果 |
|---|---|---|
| 同租户 `GET /api/v1/stores/{A}`（orgA token） | 200 | 通过 |
| 跨租户 `GET /api/v1/stores/{B}`（orgA token） | **403** | 通过 |
| 不存在资源 | **404** | 通过 |
| 伪造 `X-Organization-Id` 头 | 仍 403（org 仅取自 JWT claims） | 通过 |
| 缺 token / 非法 / 篡改签名 / 过期 | **401** | 通过 |
| `/health/live` 公共、`/whoami` 双注入（state+contextvar） | 200 / orgA 一致 | 通过 |
| 审批 API 跨租户 / 不存在 / 越权角色 | 403 / 404 / 403 | 通过 |

**判定：多租户服务端隔离 + 认证中间件 = 达成**（真实后端用例，`pytest qa` 81 passed 内含）。

---

## 八、⑦ 安全测试结果

来源：[`docs/QA_STRATEGY_PHASE1.md`](QA_STRATEGY_PHASE1.md) §1/§5。

**质量门（真实通过）**：①多租户越权 200/403/404、②认证中间件 401、③密钥 fail-closed + 日志/响应/Prompt/MCP 泄漏扫描、④审计+审批状态机、⑤OAuth 五项不变量、⑥Docker 静态部署检查。

**真实用例计数**：`pytest backend` = 39 passed / 3 skipped；`pytest qa` = 81 passed；`platform/crossborder_oauth/tests` = 26 passed（当日复跑一致）。

**审查分级（QA_STRATEGY_PHASE1 §5）**：

| ID | 等级 | 内容 | 状态 |
|---|---|---|---|
| **DEP-1** | Blocker(部署) | compose 未强制注入必需密钥 | **已修复（P1-FIX-01 t21）**：`${VAR:?}` 显式注入，缺变量编排层失败；三变量齐备 `config` exit 0 |
| **ENV-1** | High(验证缺口) | 真实中间件链路/at-rest/Redis/Celery 未验证 | **未验证**，需验证机/CI（§⑤/§⑩） |
| SEC-1 | Medium | JWT 内 org/role 未校验 membership | 遗留 → Phase2 前置 |
| JWT-1 | Medium | 仅 HS256、无 kid/轮换 | 遗留（captain 已定 HS256，RS256 后续） |
| AUD-1 | Medium | audit_logs 应用层 append-only，DB 无防篡改 | 遗留 → Phase2 |
| AUD-2 | Low | 审计脱敏 `code` 正则可能误伤业务字段 | 遗留 |
| OAUTH-1 | Medium | Redis 多实例去重未在真实 Redis 验证 | 遗留（并入 ENV-1 复验） |
| OAUTH-2 | Medium | Token 刷新退避/告警为占位、未接 Celery | 遗留 → Phase2 |
| OAUTH-3 | Low | PKCE 官方支持未核实，默认关闭 | **如实标注 unverified**，保留 |
| API-1 | Low | 无 CORS/安全响应头/生产关闭 /docs | 遗留 → 网关层 |
| MCP-1 | Low | MCP 静态 Bearer + 无 TLS | 遗留 → 生产换 OAuth2+TLS |

**判定：代码级安全能力 = 达成；DEP-1 = 已修复；ENV-1 = 未验证（High）；其余 Medium/Low 见 §⑩。**

---

## 九、⑧ DSH 真实调用结果（达成）

来源：[`mcp/e2e/e2e-run.events.txt`](../mcp/e2e/e2e-run.events.txt)（隔离 profile，不修改共享 desktop profile；安装/回滚脚本 `install_e2e_profile.ps1` / `rollback_e2e.ps1`）。

```
[1] session id=session-41cdb533-... cwd=E:\Project\crossborder-ai
[4] tool_call: tool=mcp__demo__system_ping input={}
[5] tool_result: status=completed result={ "status": "ok", "service": "crossborder-ai-mcp",
       "version": "0.1.0", "transport": "mcp-streamable-http", "server_time": "2026-12-05T14:59:59Z", "uptime_seconds": 8.29 }
[12] final: Status: ok Version: 0.1.0
```

**判定：DSH 受控会话真实发现并成功调用 `mcp__demo__system_ping` = 达成（真实端到端，非 Mock）**。Token 边界：MCP 仅暴露 `system_ping`，返回无敏感字段（`qa/test_phase1_token_boundary.py` 校验）。

---

## 十、⑨ Shopee 授权准备情况

来源：[`platform/prep/PHASE1_SHOPEE_PREP.md`](../platform/prep/PHASE1_SHOPEE_PREP.md)、`platform/prep/CREDENTIALS_CHECKLIST.md`、`docs/SHOPEE_INTEGRATION.md §31–38`。

| 维度 | 状态 |
|---|---|
| 技术方案（OAuth + 5 数据 API + 签名 + Mock/单测） | 就绪，有官方依据；签名单测 `11 OK` + 自测 `5/5` MOCK |
| **M0 Mock** | **已完成** |
| Gate 1 资质（ISV 账号 / Account Manager / 线上产品 URL） | 未开始 |
| Gate 2 App/密钥（App、Test/Live Partner ID+Key、回调域名、App=Online） | 未开始 |
| Gate 3 沙箱（Sandbox 账号、测试店铺授权、5 API 实测） | 未开始 |
| Gate 4 权限/敏感数据（API 权限获批、PII 审批） | 未开始 |
| Gate 5 生产（静态 IP、灰度真实店铺） | 未开始 |

**需产品负责人先定**：首期站点（SG/MY/TH/ID/VN/PH/TW/BR…）、店铺形态（本地/跨境）、是否启用 Merchant API、是否需要买家 PII 明文。
**判定：接入准备（文档+凭证清单+M0 Mock）= 达成；真实 OAuth/API 联调 = 未开始（无凭证，按 Mock 事实标注）。**

---

## 十一、⑩ 遗留风险清单

| # | 风险 | 等级 | 归属/缓解 |
|---|---|---|---|
| 1 | **ENV-1**：真实 MySQL8/Redis/Backend/Worker 容器链路、迁移 at-rest、Redis 去重、Celery 未验证 | **High（验证缺口）** | CTO 提供启用虚拟化验证机或 CI；跑 `scripts/verify_infra.ps1` |
| 2 | **DEP-1** compose 密钥注入（已修复） | Blocker→**已修复** | P1-FIX-01 收口确认；`${VAR:?}` fail-closed |
| 3 | SEC-1 JWT 未校验 membership（仅信任 claims 内 org/role） | Medium | Phase2：`organization_members` 校验 |
| 4 | JWT-1 仅 HS256、无 kid/轮换 | Medium | Phase2：RS256 + 轮换（captain 已定先 HS256） |
| 5 | AUD-1 audit_logs 无 DB 级防篡改 | Medium | Phase2：只增权限/触发器/独立库 |
| 6 | OAUTH-1 Redis 多实例去重未实测 | Medium | 并入 ENV-1 复验 |
| 7 | OAUTH-2 Token 刷新退避/告警占位、未接 Celery | Medium | Phase2：Celery 定时 + 持久化 attempt |
| 8 | OAUTH-3 PKCE 官方支持未核实（默认关闭） | Low | 保留 unverified，官方确认后再启 |
| 9 | API-1 无 CORS/安全头/生产 /docs | Low | 网关层：CORS 白名单/HSTS/CSP/docs_url=None |
| 10 | MCP-1 静态 Bearer + 无 TLS | Low | 生产换 OAuth2/短期令牌 + TLS |
| 11 | Shopee 真实凭证/资质全未取得（Gate 1–5 未开始） | 业务阻塞 | 产品负责人按 §⑨ 提供 |
| 12 | AUD-2 code 正则过度脱敏 | Low | 收窄敏感键匹配 |

---

## 十二、需 CTO 决策事项

| # | 决策/提供 | 依据 | 影响 |
|---|---|---|---|
| D1 | 提供**启用虚拟化的验证机或 CI**（跑 `scripts/verify_infra.ps1`）以关闭 ENV-1 | P1-002 §4–§5、ENV-1 | 把"未验证"转"达成" |
| D2 | 确认 **DEP-1 修复收口**（P1-FIX-01 t21 完成） | docker-compose.yml、t21 | 关闭部署 Blocker |
| D3 | 是否**批准 Phase 1 收尾并进入 Phase 2** | 本报告 | 阶段推进 |
| D4 | Phase 2 范围与优先级（店铺授权 + 商品/订单同步最小闭环优先？） | PRD / SHOPEE_INTEGRATION | 排期 |
| D5 | Shopee 业务输入：首期站点/店铺形态/是否 Merchant API/PII 需求/凭证 | PHASE1_SHOPEE_PREP §三 | 决定权限与数据模型 |
| D6 | JWT 后续 RS256 与密钥轮换计划（现 HS256） | QA JWT-1 | Phase2 安全加固 |

**Phase 2 前置 blocker（须先清偿）**：ENV-1（High，补真实验证）、SEC-1（Medium，membership 校验）、AUD-1（Medium，审计防篡改）、OAUTH-2（Medium，刷新调度落地）；DEP-1 已修复（t21 完成，captain 复验：无密钥 config exit1 / 有密钥 exit0）。Low（AUD-2/API-1/MCP-1/OAUTH-3）可并行排期。

---

## 十三、下一步建议

1. CTO 审阅本报告并对 D1–D6 给结论；确认 DEP-1 修复收口（t21）。
2. 提供验证机/CI 关闭 **ENV-1**（真实 MySQL8/Redis/Worker/at-rest/Redis 去重/Celery）。
3. 产品方补齐 Shopee 资质与凭证（§⑨ Gate 1–2），解锁真实 OAuth/API 联调。
4. Phase 2 开工前清偿 SEC-1/AUD-1/OAUTH-2 等前置；网关补 CORS/安全头。
5. 依 Brief：阶段验收后等待下一阶段指令，不擅自扩大业务范围。

---

## 十四、证据索引

| 文档/路径 | 说明 |
|---|---|
| [`QA_STRATEGY_PHASE1.md`](QA_STRATEGY_PHASE1.md) | Phase1 质量门 + 审查 + Blocker |
| [`runlogs/P1-002-summary.md`](runlogs/P1-002-summary.md) | Docker/本地验证原始结论与复现 |
| [`../mcp/e2e/e2e-run.events.txt`](../mcp/e2e/e2e-run.events.txt) | DSH 真实调用证据 |
| [`../platform/prep/PHASE1_SHOPEE_PREP.md`](../platform/prep/PHASE1_SHOPEE_PREP.md)、`CREDENTIALS_CHECKLIST.md` | Shopee 接入准备 |
| `qa/PHASE1_RUN.md` | 真实测试运行记录 |
| [`QA_STRATEGY.md`](QA_STRATEGY.md)、[`ACCEPTANCE_STAGE0.md`](ACCEPTANCE_STAGE0.md) | 阶段 0 策略与验收 |
| **ACCEPTANCE_PHASE1.md（本文件）** | Phase1 验收报告与 CTO 提交材料 |

---

_（本报告为 Phase 1 验收归档；所有结论可追溯至上列证据路径，环境受限未执行项绝不视为通过。）_
