# CrossBorder AI · 阶段 0 质量保障与安全测试策略（QA_STRATEGY）

> 任务：**T008 阶段 0 质量保障与安全测试**　执行：**QA & Security Engineer（qa）**
> 唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。相关设计：[`SECURITY.md`](SECURITY.md)、[`DATABASE.md`](DATABASE.md)、[`ARCHITECTURE.md`](ARCHITECTURE.md)、[`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md)、[`MCP_TOOLS.md`](MCP_TOOLS.md)。
> 原则：**测试结果必须真实**；未运行的测试如实说明原因，绝不把未执行项标为通过（Brief 约束 #10 / 完成标准 #10）。

---

## 1. 质量目标与阶段 0 完成标准映射

T008 必须在阶段 0 验证以下可执行能力（对应 Brief 第七节完成标准）：

| 完成标准 | QA 验证手段 | 结果 |
|---|---|---|
| #1 后端服务可启动 | 导入应用 + `/health/live` 200（`qa/test_health_contract.py`） | 通过（单元级） |
| #2 MySQL / Redis 可连接 | `/health` 就绪检查的降级契约 + 真实联调用例（默认跳过） | 契约通过；**真实实例未连** |
| #3 Celery Worker 执行测试任务 | `ping_task.apply()` 单元验证（backend `test_worker.py`） | 通过（同步直调）；真实 worker 未起 |
| #4 DSH 发现并调用 system_ping | T002 已做协议层实测；插件层未接入 | 协议层通过；**插件层未验证** |
| #5 Shopee OAuth 官方核实 | 文档核实（T003）+ OAuth 模型安全测试 | 通过（文档/模型级） |
| #6 商品/订单 API 约束明确 | 签名算法测试 + 文档（T004） | 通过（Mock/单测） |
| #7 核心模型与多租户设计 | 12 表元数据 + 多租户越权 403 契约测试 | 通过 |
| #8 文档完整 | 文档盘点（见 §12） | 通过（本文件补齐 QA 策略） |
| #9 自动化测试可运行 | 真实执行 pytest（见 §11） | 通过 |
| #10 未验证事项明确记录 | 见 §12 | 通过 |

---

## 2. 测试分层策略

采用「**L1 单元 → L2 API/集成 → L3 端到端（阶段 0 受限）**」三层，外加贯穿的 **安全/隔离专项**与 **部署检查**。

```
        ┌─────────────────────────────┐
  L3    │ E2E（DSH→MCP→Service→DB）    │  ← 阶段 0 仅协议层，未全链路
        ├─────────────────────────────┤
  L2    │ API 集成（/health、403 契约） │  ← FastAPI TestClient + 中间件降级
        ├─────────────────────────────┤
  L1    │ 单元（模型/加密/Hash/签名/守卫）│  ← 无外部依赖，内存 SQLite/纯函数
        └─────────────────────────────┘
  横切：Token 泄漏扫描 · Docker 部署静态校验 · 多租户越权 · OAuth 安全
```

质量门（Gate）：
- **Gate-0（提交前）**：L1 全绿 + 安全扫描全绿 + 无新增高危发现。
- **Gate-1（阶段验收）**：L1+L2 全绿；L3 未覆盖项须在验收报告显式标注「未验证」。
- 任何一条 **Block 级**发现未关闭，不得进入下一阶段业务开发。

---

## 3. 单元测试策略

- 目标：验证纯逻辑/数据层契约，**不依赖 MySQL/Redis/Worker/网络**，毫秒级、可重复。
- 覆盖对象与要点：
  | 对象 | 测试点 | 位置 |
  |---|---|---|
  | 12 个领域模型 | 表注册齐全、列类型、唯一约束 | `backend/tests/test_models.py`、`qa/test_oauth_security.py` |
  | 凭证透明加密 | 写入库为密文、ORM 读回明文、缺 key fail-closed | `backend/tests/test_models.py` |
  | 激活码 | 只存 HMAC-SHA256 Hash、常量时间校验、大小写归一 | `backend/tests/test_models.py` |
  | 多租户守卫 | `assert_tenant_access` 跨租户抛错 | `qa/test_tenant_isolation.py` |
  | Shopee 签名 | base string 与官方示例逐字符一致、HMAC 向量、UTF/敏感度 | `qa/test_shopee_signature.py`、`platform/mock/test_shopee_sign.py` |
  | 健康降级 | 单依赖异常不崩、降级为 down | `qa/test_health_contract.py` |
  | Celery 任务 | `ping` 返回、序列化/时区配置 | `backend/tests/test_worker.py` |

---

## 4. API 集成测试策略

- 工具：`fastapi.testclient.TestClient`（进程内，无需真实网络）。
- 覆盖：
  1. **存活/就绪契约**：`/health/live` 200；`/health` 三依赖任一 down → 503，全 ok → 200；`/` 元信息。
  2. **依赖隔离**：用 `monkeypatch` 模拟 `check_db/check_redis/check_worker`，结果确定性、可注入故障。
  3. **真实中间件联调**（默认跳过）：`backend/tests/test_integration_infra.py`，需 `CB_RUN_INTEGRATION=1` + 真实 MySQL/Redis/Worker，此环境未执行。
- 契约以 `docs/ARCHITECTURE.md §5` 为准（响应结构、503 语义）。

---

## 5. 多租户隔离测试策略（越权应 403）

**约束**：Brief #7「所有租户数据必须经服务端权限校验」，客户端不得决定 org。

策略分两层，均已**真实执行**（`qa/test_tenant_isolation.py`）：

1. **基础设施层（单元）**
   - `assert_tenant_access(ctx, obj)`：对象 `organization_id` ≠ 上下文 → `TenantAccessError`。
   - `TenantScopedRepository.list()`：自动 `WHERE organization_id = ctx.organization_id`，只返回本租户。
   - `get()`：命中后二次校验归属，跨租户 → 抛错。
   - `add()`：强制写入当前租户 `organization_id`，忽略客户端伪造。
2. **HTTP 契约层（403）**
   - 用最小 FastAPI 参考应用 + `@app.exception_handler(TenantAccessError)` → **HTTP 403**。
   - 断言：同租户 `GET /stores/10` → 200；跨租户 `GET /stores/20`（org=1）→ **403**；不存在 → 404（存在性与越权可区分）。

> 为什么是「参考应用」：阶段 0 后端只有安全基建、无业务路由。本测试证明「越权应 403」契约可实现并被满足；**正式业务 API 必须按同一接线落地**（见 §13 SEC-002，Phase 1 前置项）。

---

## 6. OAuth 安全测试策略

（`qa/test_oauth_security.py`，真实执行）

- **state 防重放/CSRF**：`oauth_states.state_token_hash` 唯一、**无明文 state 列**；只存单向 Hash。
- **PKCE 保护**：`code_verifier` 使用 `EncryptedString`（库内密文）。
- **一次性生命周期**：状态 `pending → consumed / expired`；`consumed_at`、`expires_at` 字段齐备。
- **授权流程（Phase 1 落地时必须补）**：授权 URL 构建、state 生成/校验、redirect_uri 白名单、code 一次性兑换、Token 加密入库、Celery 刷新——当前仅文档设计（T003），未实现。

测试原则：**不假设权限已获批、不伪造授权返回**；沙箱/生产差异见 `SHOPEE_INTEGRATION.md`。

---

## 7. Token 泄漏检查策略（含 DSH Agent 边界）

> 约束：Brief #4「不将 Shopee Token 暴露给 DSH Agent」。核心边界：`partner_key / access_token / refresh_token / secret_value` **只能**存在于后端 Service 层与加密列，**不得**进入 DSH Agent、前端、日志、DSH 配置文件。

`qa/test_token_leakage.py`（真实执行，静态扫描 + 结构断言）：

| 检查 | 方法 | 期望 |
|---|---|---|
| 未提交 `.env` | 扫描仓库（排除 node_modules/dist/.venv） | 仅 `.env.example` 占位 |
| 前端无 Shopee 凭证 | `frontend/src` 扫描 `access_token/refresh_token/partner_key/secret_value/Bearer` | 0 命中 |
| 前端店铺号脱敏 | `mock.ts` 中 `shopId` 必须含 `*` | 全部脱敏（仅展示到期时间） |
| DSH 不硬编码令牌 | `dsh/**` 扫描 `Bearer <literal>`（非 `${...}`） | 0 命中；授权头引用 `process.env.MCP_TOKEN` 模板 |
| MCP 服务令牌来源 | 源码断言从 `os.environ.get("MCP_TOKEN")` 读取 | 通过；`system_ping` 输出无 token 字段 |
| 平台密钥仅 MOCK | `platform/**` 的 `partner_key` 赋值须含 MOCK/DO_NOT_USE/TEST | 通过 |
| 文档声明边界 | `SECURITY.md` / `SHOPEE_INTEGRATION.md` 含「不暴露给 DSH Agent」 | 通过 |
| Docker 忽略 .env | `backend/.dockerignore` 含 `.env` | 通过 |

**边界结论（阶段 0）**：MCP Server 当前仅 `system_ping`，**不接触任何 Shopee 数据或 Token**；MCP 自身的 `MCP_TOKEN`（访问令牌）与 Shopee 平台 Token 是两回事，前者经环境变量注入、常量时间比较、未配置 fail-closed(503)，未硬编码。后续业务工具接入时，必须继续经 Service 层并禁止返回 Token 字段。

---

## 8. Docker 部署检查策略

（`qa/test_docker_deploy.py`，真实执行；容器启动链路因本机 Docker daemon 限制未跑通）

| 检查 | 期望 |
|---|---|
| 服务编排 | `mysql / redis / backend / worker` 齐全；`mysql:8.0`、`redis:7-alpine`；`mysql_data` 卷 |
| 依赖与健康 | `depends_on: condition: service_healthy`；mysql/redis/backend 均有 healthcheck |
| 启动命令 | backend=`uvicorn app.main:app`；worker=`celery -A app.celery_app.celery_app worker` |
| 镜像安全 | `FROM python:3.12-*`；`USER appuser`（非 root）；`EXPOSE 8000` |
| 构建上下文 | `.dockerignore` 排除 `.env / __pycache__ / .venv` |
| 语法实校验 | `docker compose -f docker-compose.yml config --quiet` → exit 0（真实执行） |

真实执行：`docker compose config --services` → `mysql / redis / worker / backend`，exit 0。

---

## 9. 测试资产清单（QA 归属路径）

| 文件 | 类型 | 覆盖点 | 用例数 |
|---|---|---|---|
| `qa/conftest.py` | 配置 | 注入测试密钥、sys.path | — |
| `qa/test_tenant_isolation.py` | 单元+API | 多租户隔离、越权 403 | 5 |
| `qa/test_health_contract.py` | API | /health 契约与降级 | 7 |
| `qa/test_shopee_signature.py` | 单元 | 签名算法/官方向量 | 8 |
| `qa/test_oauth_security.py` | 单元 | state Hash / PKCE 加密 / 生命周期 | 4 |
| `qa/test_token_leakage.py` | 安全扫描 | Token 泄漏 + DSH 边界 | 8 |
| `qa/test_docker_deploy.py` | 部署检查 | compose/Dockerfile/healthcheck | 5 |
| `qa/run_qa.ps1` | 脚本 | 一键运行 QA 套件 + 平台签名测试 | — |
| `qa/README.md` | 说明 | 运行方式与前提 | — |

**合计 37 个 QA 用例**（全部真实执行通过）。

---

## 10. 测试环境与依赖前提

- Python **3.11.6**（本地）；Docker 镜像内统一 **3.12**（Brief 风险记录）。
- 运行 QA 套件需后端依赖：`pip install -r backend/requirements-dev.txt`（pytest、httpx、fastapi 等）。
- **本机环境对齐说明（真实发现 SEC-001）**：初始全局环境 fastapi=0.109 / httpx=0.29 与 `requirements.txt` 不一致，导致 `TestClient` 报 `Client.__init__() got an unexpected keyword argument 'app'`。按仓库 pin 对齐（`fastapi==0.115.6`、`httpx==0.28.1`、`redis 6.x`、`celery 5.4`）后全部通过。**建议后续在独立 venv 中按 requirements 安装，避免全局漂移。**

---

## 11. 实际测试结果（真实执行，禁止伪造）

执行环境：Windows / PowerShell，Python 3.11.6。命令与结果如下：

### 11.1 后端测试套件（backend/tests）
```powershell
cd backend
python -m pytest
# => 12 passed, 3 skipped in 0.85s
```
- 通过：`test_health.py`(6)、`test_models.py`(4)、`test_worker.py`(2) = **12 passed**。
- 跳过：`test_integration_infra.py`(3) —— 需 `CB_RUN_INTEGRATION=1` + 真实 MySQL/Redis/Worker，本机不具备，**如实跳过**。

### 11.2 QA 测试套件（qa/）
```powershell
python -m pytest qa -v
# => 37 passed in 4.34s
```

### 11.3 平台签名测试（platform/mock）
```powershell
python platform/mock/test_shopee_sign.py
# => Ran 11 tests ... OK
python platform/mock/self_test.py
# => SELF-TEST PASS: 5/5（MOCK，无网络）
```

### 11.4 Docker Compose 语法校验
```powershell
docker compose -f docker-compose.yml config --quiet   # exit 0
docker compose -f docker-compose.yml config --services # mysql redis worker backend
```

> 注：`docker compose config` 仅做**静态语法/结构校验**（不需要 daemon），已验证通过；**`docker compose up --build` 容器链路未执行**（本机 Docker daemon 不可用/受限），不视为已通过。

---

## 12. 未验证事项（如实记录）

| 项 | 原因 | 归属/下一步 |
|---|---|---|
| 真实 MySQL 8 执行 Alembic 迁移 + 加密列落库 | 本机无 MySQL/可用 Docker daemon | T005/T006 遗留，需在具备环境复验 |
| 真实 Redis / Celery Worker 端到端 | 同上 | T005 遗留，需 `CB_RUN_INTEGRATION=1` 环境 |
| `docker compose up --build` 全链路 | Docker daemon 不可用 | 部署复验 |
| DSH 插件层真实注册/调用 `mcp__demo__system_ping` | 不写用户 desktop profile（Tech Lead 决策） | T002 遗留，受控环境按 MCP_TOOLS §6 执行 |
| Shopee 真实授权联调 / 真实 API 返回 | 无 Partner App / 店铺授权 | T003/T004，须产品提供凭证后 |
| 独立 `audit_logs` 事件表 / 审批流 API | 阶段 0 未实现（模型字段已备） | Phase 1（SEC-007） |

---

## 13. T001–T007 安全 / 隔离审查

审查依据：Brief 工程约束 #1–#10；代码走查 + 上述可执行测试。分级：**Block（Phase 1 前必须修复）> High > Medium > Low**。

| ID | 关联任务 | 发现 | 等级 | 结论/要求 |
|---|---|---|---|---|
| SEC-001 | T005 环境 | 本机依赖漂移致 TestClient 失败；按 pin 对齐后通过 | Medium | 用 venv 按 requirements 安装；CI 固化版本 |
| SEC-002 | T005/T006 | **无真实 HTTP 认证中间件把 `TenantContext` 注入并映射 `TenantAccessError→403`**；业务路由未实现（阶段 0 无业务 API） | **Block（Phase 1）** | 提供参考契约测试已证明可行（越权=403）；Phase 1 首个业务 API 前必须落地统一鉴权+租户中间件，禁止绕过 Repository 直查 |
| SEC-003 | T005 部署 | compose 未显式注入 `CREDENTIAL_ENCRYPTION_KEY` / `LICENSE_CODE_PEPPER`（依赖可选 `.env`）；缺失时加密 fail-closed | **Block（Phase 1）** | 生产必须由 KMS/secret 注入；compose/部署文档明确必填项与缺失即拒绝策略 |
| SEC-004 | T005 部署 | MySQL/Redis 端口暴露宿主、默认弱口令（rootpass/crossborder） | High | 仅限本地开发；生产改强口令、内网/不暴露端口、启用网络策略 |
| SEC-006 | T006 加密 | 凭证加密无密钥版本/轮换机制；允许任意口令派生（弱口令降低强度） | Medium | 生产用 KMS 下发 Fernet key + 轮换重加密流程 |
| SEC-007 | T006 审计 | 无独立 `audit_logs` 事件表、无审批流 API（仅模型字段） | **Block（Phase 1）** | 敏感操作审批（Brief #8）必须在业务上线前落地，逐条留痕 |
| SEC-009 | T002 MCP | 静态 bearer、无 TLS、单实例内存会话 | Medium | 仅本地/内网验证；生产换正式鉴权(TLS/短期 JWT/网关)。已确认 `system_ping` 不含敏感字段 |
| SEC-010 | T003 OAuth | OAuthState 模型就绪，但授权 URL/state 校验/PKCE 流程未实现 | **Block（Phase 1）** | 实现时强制 redirect_uri 白名单、state 一次性、code 一次性、PKCE |
| SEC-005 | 仓库 | 仓库根无 `.gitignore`（仅 frontend/mcp 有）；误提交 `.env`/密钥风险 | Low | 建议根 `.gitignore` 忽略 `.env`、`*.key`、venv、构建产物 |
| SEC-008 | T007 前端 | `frontend/dist` 构建产物入库 | Low | 构建产物不入库，CI 生成；不影响安全 |
| — | T001 DSH | 插件 Demo 仅注册 `demo_echo`，无凭证/网络副作用 | 通过 | 无需修改 |
| — | T004 平台 | 签名实现与官方示例逐字符一致；密钥仅 MOCK 占位 | 通过 | 无需修改 |

### QA 判定
- **阶段 0 无「代码级」阻断项**：完成标准可在「协议/单元/契约/Mock+文档」层面成立；上述 **Block** 均为 **进入 Phase 1 业务开发前** 的前置条件，必须在验收报告与下一阶段计划中明确承接，不能悄悄跳过。
- **环境阻断项**（真实 MySQL/Redis/Docker/DSH 插件联调）已如实列入 §12，**不得计入"已通过"**。

---

## 14. 风险登记（残余）

| 风险 | 影响 | 缓解 |
|---|---|---|
| 真实中间件未联调 | 迁移/加密列/worker 在生产可能暴露问题 | 具备环境即 `CB_RUN_INTEGRATION=1` 复验 + MySQL 方言 DDL 审查 |
| 鉴权/租户中间件缺失 | IDOR/越权进入业务 API | SEC-002 前置落地 + 强制走 `TenantScopedRepository` + 403 契约回归 |
| 密钥治理薄弱 | 凭证泄露/无法轮换 | SEC-003/006 KMS + 轮换 + 最小暴露 |
| 第三方 API 未真实联调 | 签名/分页/限流与生产不符 | 获授权后沙箱联调并记录真实返回 |
| 供应链漂移 | 依赖不一致导致行为差异 | 锁版本 + venv/容器统一 |

---

## 15. 本地 / CI 执行手册

```powershell
# 0) 环境（建议 venv）
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r backend/requirements-dev.txt

# 1) 后端套件
cd backend; python -m pytest; cd ..

# 2) QA 套件（37 用例）
python -m pytest qa -v

# 3) 平台签名
python platform/mock/test_shopee_sign.py
python platform/mock/self_test.py

# 4) 部署静态校验
docker compose -f docker-compose.yml config --quiet

# 5) 有真实中间件时的联调
$env:CB_RUN_INTEGRATION="1"; cd backend; python -m pytest tests/test_integration_infra.py -v; cd ..
```

CI 建议：Gate-0 运行步骤 0/1/2/3/4；真实联调（步骤 5）在具备 MySQL/Redis/Worker 的流水线单独执行并归档日志。

---

## 16. 交付物

- 本文档：`docs/QA_STRATEGY.md`（策略 + 审查 + 真实结果 + Blocker）。
- 可运行测试样例：`qa/`（多租户越权 403、健康检查、签名算法、OAuth 安全、Token 泄漏扫描、Docker 部署检查）。
- 运行脚本与说明：`qa/run_qa.ps1`、`qa/README.md`。
- 真实结果：见 §11（backend 12 passed/3 skipped；QA 37 passed；platform 11 OK + 5/5；compose config exit 0）。
