# CrossBorder AI 项目启动任务书（唯一权威 Brief）

> 本文件是整个项目的规则来源。所有 Agent 开始任何任务前，必须先完整阅读本文件（工程约束、执行规则、汇报模板、文件归属）。
> 团队名称 / 项目会话：**CrossBorder AI - CTO Project**。工作区：`E:\Project\crossborder-ai`。

---

## 0. 会话与环境事实（已由 Tech Lead 在启动时核实，供所有人引用）

- DSH 实际安装版本：`@deepseek-ai/dsh` **0.2.2-rc.5**（Desktop runtime `@deepseek-ai/dsh-desktop-runtime` 0.2.2-rc.5；cordis `@deepseek-ai/cordis` 4.1.0）。
  - 位于：`D:\Program Files\deepseek-harness\resources\app.asar\dsh\`
  - 任何 DSH 插件/MCP 结论必须依据该实际版本，先加载 skill `dsh-doc` 再下结论，不得凭空编造 API。
- 本地工具链：Python **3.11.6**（注：任务书目标 Python 3.12；本地为 3.11.6，Docker 镜像内统一到 3.12，见风险记录）、Node v24.15.0、Docker 28.3.0、git 需自行初始化。
- 操作系统：Windows（PowerShell / pwsh）。
- 当前工作区为空仓库（greenfield）。未经用户明确要求，不执行 `git commit` / `git push`。

---

## 一、项目背景

项目名称：CrossBorder AI
产品定位：面向跨境电商卖家的 AI 运营工作台。
产品交付模式：DSH Plugin + Web SaaS + CrossBorder Cloud。
首期平台：Shopee。

技术方向：
- Python 3.12
- FastAPI
- SQLAlchemy 2
- MySQL 8
- Redis
- Celery
- Python MCP SDK
- React + TypeScript
- Docker Compose

项目目标不是开发一个聊天机器人，而是构建一个具有真实业务数据、平台连接能力、任务执行能力和审批能力的 AI 跨境电商运营系统。

## 二、团队角色

你是本项目的 Tech Lead Agent，负责：
1. 理解产品目标。
2. 拆分研发任务。
3. 协调不同专业 Agent。
4. 统一技术方案和接口规范。
5. 检查代码质量。
6. 汇总阶段交付物。
7. 向 CTO 提交技术审查材料。

专业 Agent：
- Backend Agent：后端、数据库、业务 API。
- Platform Agent：Shopee OAuth、API、同步引擎。
- Frontend Agent：Web SaaS。
- DSH Agent：DSH 插件、MCP、Skills。
- QA Agent：测试、安全、回归。
- Docs Agent：项目文档基座、任务清单、ADR、阶段验收汇总（本会话新增，负责“必须创建的文档”）。

不要让多个 Agent 同时修改同一个核心文件。涉及公共接口、数据库结构和架构决策时，必须先提交方案，经 Tech Lead 统一后再执行。

## 三、当前阶段目标

当前只执行阶段 0：技术验证与工程初始化。暂时不开发完整业务系统。

### 任务 T001：DSH 插件技术验证
调查当前实际安装的 DeepSeek Harness 版本。验证：插件目录结构、插件注册机制、工具注册机制、Skill 加载方式、MCP Client 接入方式、插件配置持久化方式。
要求：必须依据当前实际版本或可运行示例；不得凭空编造 API；不得修改 DSH 源码；提供最小可运行 Demo 和验证步骤。

### 任务 T002：Remote MCP 技术验证
建立最小 Remote MCP Server。验证：服务启动、DSH 连接、工具发现、工具调用、身份认证、异常返回。先实现测试工具 `system_ping`，返回服务状态和版本。

### 任务 T003：Shopee OAuth 验证
研究 Shopee Open Platform 当前官方授权流程。验证：Partner App 申请和应用状态、授权 URL 构建、OAuth 回调、Authorization Code 兑换 Token、Access Token 刷新、Shop ID 与 Merchant ID 的使用场景、授权权限范围、测试环境与生产环境差异。
输出：官方文档来源、授权流程图、请求参数说明、Token 生命周期说明、当前无法验证的事项、需要产品负责人提供的信息。
不得假设所有 API 权限都已获批，不得伪造真实 API 返回结果。

### 任务 T004：Shopee 数据 API 验证
研究并验证首期需要的接口：店铺基础信息、商品列表、商品详情、订单列表、订单详情。
确认：API 路径、请求参数、签名算法、分页方式、速率限制、授权权限、返回字段、数据更新时间。
如果没有真实 Partner App 或店铺授权，使用 Mock 测试，但必须明确标注 Mock，不得声称真实联调成功。

### 任务 T005：后端工程初始化
建立最小可运行工程：FastAPI、SQLAlchemy 2、Alembic、MySQL、Redis、Celery Worker、Docker Compose、Pytest。
实现：`/health`、数据库连接检查、Redis 连接检查、Worker 状态检查。

### 任务 T006：核心领域模型设计
只设计第一阶段必要模型：User、Organization、OrganizationMember、License、LicenseActivation、Store、PlatformAccount、PlatformCredential、OAuthState、SyncJob、SyncCursor、AgentTask。
要求：支持多租户、数据库迁移可执行、平台 Token 加密保存、激活码只存 Hash、所有重要操作可审计。
当前只输出设计与最小验证，不要生成全部业务逻辑。

### 任务 T007：Web SaaS 原型
输出：页面信息架构、菜单结构、运营总览原型、店铺管理原型、登录和激活原型。
优先复用成熟 UI 组件，不要过度设计。

### 任务 T008：质量保障
制定：单元测试策略、API 集成测试策略、多租户隔离测试策略、OAuth 安全测试策略、Token 泄漏检查、Docker 部署检查。

## 四、必须创建的文档
1. README.md
2. AGENTS.md
3. docs/PRD.md
4. docs/ARCHITECTURE.md
5. docs/DATABASE.md
6. docs/SECURITY.md
7. docs/SHOPEE_INTEGRATION.md
8. docs/MCP_TOOLS.md
9. docs/TASKS.md
10. docs/ADR/

## 五、工程约束（强制）
1. 第一阶段采用模块化单体，不拆微服务。
2. 不使用 Kubernetes。
3. 不修改 DeepSeek Harness 源码。
4. 不将 Shopee Token 暴露给 DSH Agent。
5. 不允许 Agent 直接访问业务数据库。
6. Web 和 MCP 共用业务 Service 层。
7. 所有租户数据必须经过服务端权限校验。
8. 敏感操作必须有审批机制。
9. 所有平台 API 必须有官方文档或真实验证依据。
10. 禁止为了展示功能而编造测试结果。

## 六、执行规则
采用任务制执行：分析需求 → 输出方案 → CTO 审查 → 编写代码 → 自动化测试 → 提交结果。
每个任务必须包含：任务目标、实施方案、涉及文件、依赖任务、测试方法、实际测试结果、风险与未解决问题。
遇到技术决策冲突时，先记录 ADR，不允许 Agent 各自做决定。

## 七、阶段 0 完成标准
必须能够证明：
1. 后端服务可以启动。
2. MySQL 和 Redis 可以连接。
3. Celery Worker 可以执行测试任务。
4. DSH 能发现并调用 Remote MCP 的 system_ping。
5. Shopee OAuth 流程已通过官方资料核实，具备可运行验证方案。
6. 商品和订单 API 的权限、参数、分页等关键约束已明确。
7. 数据库核心模型和多租户设计已完成。
8. 项目文档完整。
9. 自动化测试可以运行。
10. 所有未验证事项都被明确记录。
完成后停止，不要自动进入完整业务功能开发。向 CTO 提交阶段 0 验收报告，等待下一阶段指令。

---

## 八、Agent 任务汇报模板（每个任务完成必须按此格式输出）

```
# Agent 任务汇报
## 一、任务基本信息
- 任务编号：
- 任务名称：
- 执行 Agent：
- 任务状态：已完成 / 部分完成 / 未完成
## 二、任务目标
## 三、实际完成内容（区分：已实际实现 / 仅完成设计 / 尚未实现）
## 四、代码变更（表格：文件路径 | 变更内容）
## 五、技术方案
## 六、测试结果（执行的测试命令 / 通过数量 / 失败数量 / 实际运行结果；不得把未执行测试标为通过）
## 七、未解决问题
## 八、技术风险（架构 / 数据安全 / 多租户隔离 / 性能 / 第三方 API / 后续维护）
## 九、需要 CTO 决策的问题（没有填：无）
## 十、下一步建议
## 十一、交付物（文档 / 代码 / 测试报告 / Git Commit）
```

---

## 九、文件归属约定（避免多人同时改同一核心文件）

| 归属 Agent | 允许创建/修改的路径 |
|---|---|
| Docs Agent | `README.md`、`AGENTS.md`、`docs/PRD.md`、`docs/TASKS.md`、`docs/ADR/**`、`docs/ACCEPTANCE_STAGE0.md`、`docs/PROJECT_BRIEF.md` |
| Backend Agent | `backend/**`、`alembic/**`、`docker-compose.yml`、`.env.example`、`pyproject.toml`、`requirements*.txt`、`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/SECURITY.md` |
| Platform Agent | `platform/**`、`docs/SHOPEE_INTEGRATION.md` |
| Frontend Agent | `frontend/**` |
| DSH Agent | `dsh/**`（插件 Demo）、`mcp/**`（Remote MCP Server）、`docs/MCP_TOOLS.md` |
| QA Agent | `qa/**`、`tests/**`、`docs/QA_STRATEGY.md` |

- 跨归属需求：不要直接改别人的文件，先在本任务 `output` 里说明需要对方配合，由 Tech Lead 协调。
- `docker-compose.yml` 由 Backend 统一维护；Frontend/DSH 在自己目录内提供 Dockerfile 与启动说明，由 Backend 合入 compose。
- 共享接口/DB 结构/架构决策：先在 `docs/ADR/` 记录方案，Tech Lead 统一后再落地。

## 十、Phase 0 任务 DAG 概览（Tech Lead 已拆分）

- DOC-01 项目文档基座（README/AGENTS/PRD/TASKS/ADR）— Docs — 无依赖
- T001 DSH 插件技术验证 — DSH — 无依赖
- T003 Shopee OAuth 验证 — Platform — 无依赖
- T005 后端工程初始化 — Backend — 无依赖
- T007 Web SaaS 原型 — Frontend — 依赖 DOC-01
- T002 Remote MCP 技术验证（system_ping）— DSH — 依赖 T001
- T004 Shopee 数据 API 验证 — Platform — 依赖 T003
- T006 核心领域模型设计 — Backend — 依赖 T005
- T008 阶段 0 质量保障与安全测试 — QA — 依赖 T001/T002/T003/T004/T005/T006
- ACCEPT-01 阶段 0 验收报告与 CTO 提交材料 — Docs — 依赖 DOC-01/T002/T004/T006/T007/T008

> 注：T003/T004 的 Shopee 结论必须来自官方文档链接；无法联网核实时必须标注“未核实/Mock”，禁止编造真实返回。
