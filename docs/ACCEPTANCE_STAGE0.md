# CrossBorder AI · 阶段 0 验收报告（ACCEPTANCE_STAGE0）

> 任务：**ACCEPT-01 阶段 0 验收报告与 CTO 提交材料**　执行：**Docs Agent（docs）**
> 唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。本文汇总阶段 0 全部交付与**真实测试结果**。
> 原则（Brief 约束 #10）：**如实反映**；未达成/未验证绝不写成达成，未执行的测试绝不标为通过。

| 项    | 内容                                                                 |
| ---- | ------------------------------------------------------------------ |
| 阶段   | 阶段 0 — 技术验证与工程初始化                                                  |
| 汇总日期 | 2026-12-03（Asia/Shanghai）                                          |
| 执行环境 | Windows / PowerShell，Python 3.11.6（本地）；Docker 28.3.0；Node v24.15.0 |
| 覆盖任务 | DOC-01、T001–T008（共 9 项）                                            |
| 验收依据 | Brief 第七节「阶段 0 完成标准」10 条                                           |

---

## 一、验收结论摘要

**结论：阶段 0 技术验证与工程初始化达到「设计 + 契约 + Mock + 协议 + 文档」层面的验收通过；真实中间件/真实授权的端到端联调为环境受限的遗留项，已如实标注、不计入达成。**

- 10 条完成标准：**达成 7 项、部分达成 3 项、未达成 0 项**。
- 3 项「部分达成」（#2 MySQL/Redis 真实连接、#3 真实 Celery Worker、#4 DSH 端到端调用）均因**本机无可用真实 MySQL8/Redis/Docker daemon / 不写共享 DSH profile** 导致真实链路未执行；对应契约/协议层均已验证。
- 全部可运行测试本次**复跑通过**（见第四节）：backend `12 passed, 3 skipped`；QA `37 passed`；平台签名 `11 OK` + `5/5`；`docker compose config` 退出 0。
- **零编造**：所有结论附证据路径；未执行项均列入「第五节 未验证事项」。

---

## 二、对照 Brief 第七节「阶段 0 完成标准」逐条验收

| #   | 完成标准                                | 判定       | 关键证据                                                                                                                                                              | 说明 / 缺口                                                                                                                                                                   |
| --- | ----------------------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | 后端服务可以启动                            | **达成**   | [`backend/app/main.py`](../backend/app/main.py)、[`backend/app/api/health.py`](../backend/app/api/health.py)、QA `test_health_contract.py`                          | FastAPI 应用可导入、`/health/live` 返回 200、根路由元信息就绪（进程内/TestClient 级验证；未起独立 uvicorn 监听）                                                                                          |
| 2   | MySQL 和 Redis 可以连接                  | **部分达成** | [`backend/app/services/health.py`](../backend/app/services/health.py)、`/health` 降级契约、`test_integration_infra.py`（默认跳过）                                            | `/health` 就绪检查（db=SELECT 1 / redis=PING / worker=ping）契约与降级已验证；**真实 MySQL/Redis 实例未连接**（本机无可用实例），真实联调用例默认跳过                                                               |
| 3   | Celery Worker 可以执行测试任务              | **部分达成** | [`backend/app/celery_app.py`](../backend/app/celery_app.py)、`backend/tests/test_worker.py`                                                                        | `ping` 任务 `apply()` 同步执行验证通过；**真实 worker 进程未启动**，端到端未执行                                                                                                                   |
| 4   | DSH 能发现并调用 Remote MCP 的 system_ping | **部分达成** | [`docs/MCP_TOOLS.md`](MCP_TOOLS.md) §5/§7、[`mcp/verify.ps1`](../mcp/verify.ps1)、[`mcp/tests/dsh_client_probe.cjs`](../mcp/tests/dsh_client_probe.cjs)             | 本地服务 8/8 检查通过；用 **DSH 同款 SDK `@modelcontextprotocol/client@2.2.0`** 真实连接 4/4（发现+调用 `system_ping`）；**插件装入 live DSH profile 的端到端调用未验证**（按 Tech Lead 决策不写共享 desktop profile） |
| 5   | Shopee OAuth 流程已通过官方资料核实，具备可运行验证方案  | **达成**   | [`docs/SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §0–17、[`platform/_research/`](../platform/_research/)                                                       | 来自 open.shopee.com 官方文档：Partner App 申请/授权 URL/回调/Code 换 Token/刷新/签名/生命周期/权限模型/测试生产差异/流程图齐备；**无真实 Partner App/授权**（产品侧待办，非本阶段缺陷）                                           |
| 6   | 商品和订单 API 的权限、参数、分页等关键约束已明确         | **达成**   | [`docs/SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §18–30、[`platform/mock/`](../platform/mock/)                                                                | 5 接口路径/参数/HMAC-SHA256 签名/分页/权限/字段/更新时间逐项整理；签名与官方示例逐字符一致（`11 OK`），Mock 5/5；**未真实调用**（无授权）                                                                                  |
| 7   | 数据库核心模型和多租户设计已完成                    | **达成**   | [`backend/app/models/`](../backend/app/models/)、`alembic/versions/0002_core_domain_models.py`、[`docs/DATABASE.md`](DATABASE.md)、[`docs/SECURITY.md`](SECURITY.md) | 12 个模型齐备；多租户守卫（org 服务端强制）、Token 加密列、激活码 Hash、审计字段；迁移在 SQLite 替身 + MySQL 离线 DDL 双验证；**真实 MySQL8 执行未验证**                                                                    |
| 8   | 项目文档完整                              | **达成**   | Brief 第四节 10 项全部就位（见第三节），另加 [`docs/QA_STRATEGY.md`](QA_STRATEGY.md)、本报告                                                                                           | README/AGENTS/PRD/ARCHITECTURE/DATABASE/SECURITY/SHOPEE_INTEGRATION/MCP_TOOLS/TASKS/ADR 均存在                                                                               |
| 9   | 自动化测试可以运行                           | **达成**   | 第四节真实执行记录                                                                                                                                                         | 4 类测试 + compose 校验本次复跑全部通过                                                                                                                                                |
| 10  | 所有未验证事项都被明确记录                       | **达成**   | 第五节汇总；各文档自带未验证清单                                                                                                                                                  | QA §12、SHOPEE §14/§28、MCP §7、VALIDATION §11、本报告第五节                                                                                                                        |

**判定口径**：「达成」= 该标准要求的证据在本环境可达且已验证；「部分达成」= 契约/协议层已验证，但真实中间件/端到端因环境受限未执行（不冒充达成）；「未达成」= 无有效证据。

---

## 三、各任务交付物与证据

| 任务            | 归属       | 状态                       | 主要交付物（证据路径）                                                                                                                                                                                        |
| ------------- | -------- | ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **DOC-01**    | Docs     | 已完成                      | [`README.md`](../README.md)、[`AGENTS.md`](../AGENTS.md)、[`docs/PRD.md`](PRD.md)、[`docs/TASKS.md`](TASKS.md)、[`docs/ADR/`](ADR/)                                                                    |
| **T001**      | DSH      | 已完成                      | [`dsh/VALIDATION.md`](../dsh/VALIDATION.md)（0.2.2-rc.5 逐项核实+动态/静态分级）、`dsh/demo-plugin/`（最小 Host 插件）、`dsh/mcp-bundle-example/`、`dsh/verify-demo.ps1`                                                |
| **T002**      | DSH      | 已完成                      | [`docs/MCP_TOOLS.md`](MCP_TOOLS.md)、[`mcp/server/`](../mcp/server/)（`system_ping`，Bearer Token，fail-closed）、`mcp/verify.ps1`（8/8）、`mcp/tests/dsh_client_probe.cjs`（4/4）                            |
| **T003**      | Platform | 已完成（官方文档核实）              | [`docs/SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §0–17（OAuth 全流程 + 官方 URL + 未验证清单 + 需产品提供信息）                                                                                                  |
| **T004**      | Platform | 已完成（文档+Mock/单测）          | [`docs/SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §18–30、[`platform/mock/`](../platform/mock/)（签名工具 + 5 Mock 样例 + `test_shopee_sign.py` 11 单测 + `self_test.py` 5/5）                            |
| **T005**      | Backend  | 已完成（容器链路未跑通，如实记录）        | [`backend/`](../backend/)（FastAPI/SQLAlchemy2/Alembic/Celery/Pytest）、[`docker-compose.yml`](../docker-compose.yml)、[`.env.example`](../.env.example)、[`docs/ARCHITECTURE.md`](ARCHITECTURE.md)     |
| **T006**      | Backend  | 已完成（SQLite 替身+离线 DDL 验证） | [`backend/app/models/`](../backend/app/models/)、`backend/app/security/`、`backend/app/core/crypto.py`、`backend/app/db/types.py`、[`docs/DATABASE.md`](DATABASE.md)、[`docs/SECURITY.md`](SECURITY.md) |
| **T007**      | Frontend | 已完成（真实构建通过）              | [`frontend/`](../frontend/)（React18+TS5+Vite5+AntD5；`npm run build` 退出 0、`preview` HTTP 200）、`frontend/README.md`                                                                                  |
| **T008**      | QA       | 已完成                      | [`docs/QA_STRATEGY.md`](QA_STRATEGY.md)、[`qa/`](../qa/)（37 用例：租户隔离 403/健康契约/签名/OAuth/Token 泄漏/Docker 检查）、`qa/run_qa.ps1`                                                                           |
| **ACCEPT-01** | Docs     | 已完成                      | 本文件                                                                                                                                                                                                |

---

## 四、真实测试结果汇总（本报告撰写时复跑确认）

> 环境：Windows / PowerShell，Python 3.11.6。以下均为**实际运行输出**，未执行项不计入。

| #   | 命令                                                    | 结果                                | 说明                                                                                  |
| --- | ----------------------------------------------------- | --------------------------------- | ----------------------------------------------------------------------------------- |
| 1   | `cd backend; python -m pytest`                        | **12 passed, 3 skipped**（1.16s）   | 跳过= `test_integration_infra.py`(3)，需 `CB_RUN_INTEGRATION=1` + 真实 MySQL/Redis/Worker |
| 2   | `python -m pytest qa -q`                              | **37 passed**（4.35s）              | 多租户 403/健康契约/签名/OAuth/Token 泄漏/Docker 检查                                            |
| 3   | `python platform/mock/test_shopee_sign.py`            | **Ran 11 tests — OK**             | 签名算法（含官方示例向量、UTF/敏感度）                                                               |
| 4   | `python platform/mock/self_test.py`                   | **SELF-TEST PASS: 5/5**（MOCK，无网络） | 5 个数据 API 签名自测                                                                      |
| 5   | `docker compose -f docker-compose.yml config --quiet` | **exit 0**                        | 仅静态语法/结构校验；**`docker compose up` 未执行**（daemon 受限）                                   |
| 6   | `npm run build`（T007，前端）                              | **退出码 0**（3042 modules，5.00s）     | 见 `frontend/README.md`；`preview` HTTP 200                                           |
| 7   | `mcp/verify.ps1`（T002）                                | **8/8 通过**；DSH 同款 SDK **4/4**     | 服务启动/握手/发现/调用/401/400/未知工具异常                                                        |

> 说明：表中 1–5 为本次复跑实测；6–7 为对应 Agent 原始执行记录（证据文件已留存），本报告未重复执行前端构建与 MCP 起服。

---

## 五、未验证事项汇总（跨任务，如实记录）

| #   | 未验证事项                                                       | 原因                                   | 归属 / 复验条件                                 |
| --- | ----------------------------------------------------------- | ------------------------------------ | ----------------------------------------- |
| 1   | 真实 MySQL 8 执行 Alembic 迁移 + 加密列落库                            | 本机无可用 MySQL / Docker daemon          | T005/T006；具备实例后 `CB_RUN_INTEGRATION=1` 复验 |
| 2   | 真实 Redis / Celery Worker 端到端                                | 同上                                   | T005；具备中间件后复验                             |
| 3   | `docker compose up --build` 全链路                             | Docker daemon 不可用/受限                 | 部署复验                                      |
| 4   | DSH live profile 装载 mcp bundle 后由 Agent 端到端调用 `system_ping` | 按 Tech Lead 决策不写共享 `desktop` profile | T001/T002；受控会话按 `MCP_TOOLS.md §6` 执行      |
| 5   | Shopee 真实 Partner App / 真实授权 / 真实 API 返回                    | 无 Partner ID/Key、无店铺授权               | T003/T004；产品方提供凭证后沙箱联调                    |
| 6   | OAuth 新旧授权链接实际生效、`sign` 是否仍必需                               | 官方正文与示例并存，需实测                        | T003；联调确认（`SHOPEE_INTEGRATION.md §14`）    |
| 7   | 真实 API 速率限制（QPS）                                            | 官方 `rate_limit=[0,0,0]` 未公布          | T004；按保守并发 + 退避实现，联调确认                    |
| 8   | PII 明文获取能力                                                  | 依赖 Shopee 敏感数据审批                     | T003/T004；产品方合规材料                         |
| 9   | 独立 `audit_logs` 事件表 / 审批流 API                               | 阶段 0 未实现（模型字段已备）                     | T006/T008；Phase 1（SEC-007）                |
| 10  | 统一认证中间件把 `TenantContext` 注入并映射越权→403                        | 阶段 0 无业务路由，仅有参考契约                    | T005/T006；Phase 1（SEC-002）                |
| 11  | 依赖版本漂移（全局 fastapi/httpx 与 pin 不一致）                          | 全局环境污染                               | T005；建议 venv/容器锁版本（SEC-001）               |

---

## 六、需 CTO 决策 / 提供事项（聚合各任务）

### 6.1 业务 / 资质输入（阻塞真实 Shopee 联调，来自 T003 §15、T004）

| #   | 需决策/提供                                                            | 影响                      |
| --- | ----------------------------------------------------------------- | ----------------------- |
| B1  | Shopee 开发者账号**主体公司**，是否注册 **ISV** 账号（跨境 ISV 需先通知 Account Manager） | 决定能否创建 Partner App      |
| B2  | **Test / Live Partner ID + Partner Key**（安全渠道交后端，绝不进 DSH/前端/日志）   | 真实 OAuth/API 前提         |
| B3  | 首期 **App 类型 + API 权限清单**（Shop/Merchant/Product/Order/…）           | 决定授权范围                  |
| B4  | 首期 **目标站点 + 店铺形态**（本地店 vs 跨境店 → 是否需 Merchant API）                 | 决定 merchant_id / API 选择 |
| B5  | 生产/沙箱 **redirect_uri 回调域名**（HTTPS）                                | Console 域名校验            |
| B6  | **PII 敏感数据需求**与合规材料（渗透测试报告 / PII 声明）                              | 决定能否取未脱敏数据              |
| B7  | **Go Live 计划**与 Sandbox 测试账号、授权有效期策略（365 天上限）                     | 联调排期                    |

### 6.2 环境 / 基础设施（决定"部分达成"项能否转为"完全达成"）

| #   | 需决策/提供                                                                                | 影响                             |
| --- | ------------------------------------------------------------------------------------- | ------------------------------ |
| E1  | 提供可运行 **MySQL 8 / Redis / Docker daemon** 环境（或 CI 流水线）                                | 复验迁移/加密列/Worker/容器链路（未验证项 1–3） |
| E2  | 是否批准在**受控会话**将 `dsh/mcp-bundle-example` 装入 live DSH profile 做端到端调用（会改动共享 profile，需回滚） | 关闭未验证项 4                       |

### 6.3 Phase 1 前置安全（QA 评审 Block，来自 T008 `QA_STRATEGY.md §13`）

| #   | 项                                                                                       | 等级             | 要求           |
| --- | --------------------------------------------------------------------------------------- | -------------- | ------------ |
| S1  | **SEC-002** 统一认证 + 租户中间件（`TenantAccessError→403`），禁止绕过 Repository 直查                    | Block（Phase 1） | 首个业务 API 前落地 |
| S2  | **SEC-003** 生产密钥由 KMS/secret 注入 `CREDENTIAL_ENCRYPTION_KEY`/`LICENSE_CODE_PEPPER`，缺失即拒绝 | Block（Phase 1） | 部署必填项        |
| S3  | **SEC-007** 独立 `audit_logs` 事件表 + 审批流 API（Brief #8）                                     | Block（Phase 1） | 敏感操作上线前      |
| S4  | **SEC-010** OAuth 授权 URL/state 校验/PKCE/redirect_uri 白名单/code 一次性落地                      | Block（Phase 1） | 真实联调前        |
| S5  | **SEC-004** MySQL/Redis 弱口令/端口暴露（本地开发可接受）                                               | High           | 生产强口令、内网     |
| S6  | **SEC-006** 凭证加密无密钥版本/轮换                                                                | Medium         | 生产 KMS + 轮换  |
| S7  | **SEC-005/008** 根 `.gitignore` 缺失 / `frontend/dist` 入库                                  | Low            | 仓库卫生         |

### 6.4 阶段推进决策

| #   | 需决策                                                  | 建议                              |
| --- | ---------------------------------------------------- | ------------------------------- |
| D1  | 是否**批准阶段 0 收尾**并授权进入 Phase 1 业务开发                    | 建议批准（10 项标准无"未达成"，遗留项均为环境/凭证可解） |
| D2  | Phase 1 首期范围（站点、店铺形态、核心闭环优先级）与里程碑                    | 建议先做"店铺授权 + 商品/订单同步"最小闭环        |
| D3  | 本地 Python 3.11.6 vs 目标 3.12 的统一口径（Docker 镜像 3.12 为准） | 建议开发/CI 统一 3.12 容器化             |

---

## 七、下一步建议

1. **CTO 审阅并确认本报告**；对 D1/D2/D3 给出阶段推进结论。
2. **产品方补齐 Shopee 资质与参数（6.1）** → 进入真实 OAuth / 数据 API 沙箱联调，回填 `SHOPEE_INTEGRATION.md`。
3. **提供真实中间件环境（6.2 E1）** → 复验迁移/加密列/Redis/Celery/`docker compose up`，把"部分达成"转为"达成"。
4. **受控会话装 DSH mcp bundle（6.2 E2）** → 端到端验证 `mcp__demo__system_ping`。
5. **Phase 1 开工前**先清偿 6.3 的 S1–S4（Block）。
6. 收尾小项：补根 `.gitignore`（忽略 `.env`/`*.key`/venv/构建产物）、CI 锁定依赖版本。
7. 依 Brief 第七节：**阶段 0 完成后停止**，不自动进入完整业务功能开发，等待下一阶段指令。

---

## 八、证据索引（文档地图）

| 文档                                                                                             | 归属       | 说明                    |
| ---------------------------------------------------------------------------------------------- | -------- | --------------------- |
| [`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)                                                         | Docs     | 唯一权威规则来源              |
| [`../README.md`](../README.md)、[`../AGENTS.md`](../AGENTS.md)                                  | Docs     | 项目门面 / 团队规范           |
| [`PRD.md`](PRD.md)、[`TASKS.md`](TASKS.md)、[`ADR/`](ADR/)                                       | Docs     | 需求 / 任务状态 / 架构决策      |
| [`ARCHITECTURE.md`](ARCHITECTURE.md)、[`DATABASE.md`](DATABASE.md)、[`SECURITY.md`](SECURITY.md) | Backend  | 架构 / 数据模型 / 安全        |
| [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md)                                               | Platform | Shopee OAuth + 数据 API |
| [`MCP_TOOLS.md`](MCP_TOOLS.md)                                                                 | DSH      | MCP 工具（system_ping）   |
| [`QA_STRATEGY.md`](QA_STRATEGY.md)                                                             | QA       | 测试策略 + 审查 + Blocker   |
| **ACCEPTANCE_STAGE0.md（本文件）**                                                                  | Docs     | 阶段 0 验收报告与 CTO 提交材料   |

---

_（本报告为阶段 0 验收归档；所有结论可追溯至上列证据路径。未验证事项不视为通过。）_
