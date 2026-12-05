# CrossBorder AI — 产品需求文档（PRD）

> 唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。本文档与 Brief 冲突时以 Brief 为准。
>
> 版本：v0.1（阶段 0）　归属：Docs Agent

---

## 一、产品定位

CrossBorder AI 是**面向跨境电商卖家的 AI 运营工作台**。

它不是聊天机器人，而是具备以下四项核心能力的系统：

1. **真实业务数据**：连接平台（首期 Shopee），沉淀店铺/商品/订单等真实数据。
2. **平台连接能力**：通过官方 Open Platform API 完成授权、同步与操作。
3. **任务执行能力**：以 Agent Task 驱动可追踪、可重试的运营任务。
4. **审批能力**：敏感操作经人工审批后方可执行，全程可审计。

### 1.1 交付模式

| 交付形态 | 说明 |
|---|---|
| **DSH Plugin** | 运行于 DeepSeek Harness 的插件，提供 Agent 侧入口（不直接持有 Token、不直连 DB） |
| **Web SaaS** | 面向卖家的 Web 工作台（React + TS） |
| **CrossBorder Cloud** | 云端后端服务（FastAPI / MySQL / Redis / Celery / Remote MCP） |

### 1.2 目标用户

首期聚焦 **Shopee 跨境卖家**（店铺运营者 / 运营团队）。

---

## 二、首期平台：Shopee

首期仅支持 **Shopee**，集成范围：

- **授权**：Shopee Open Platform Partner App、OAuth 授权码换取 Token、Access Token 刷新。
- **数据 API**：店铺基础信息、商品列表、商品详情、订单列表、订单详情。
- **关键约束**：API 路径、请求参数、签名算法、分页方式、速率限制、授权权限、返回字段、数据更新时间。

> 所有 Shopee 结论必须来自**官方文档链接或真实验证**；未能联网核实时必须标注「未核实 / Mock」，**禁止编造真实返回**。详见 [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md)（Platform 维护）。

---

## 三、阶段 0 范围

当前**只执行阶段 0：技术验证与工程初始化**，暂不开发完整业务系统。阶段 0 需覆盖以下 8 项任务 + 文档基座 + 验收：

| 编号 | 任务 | 归属 | 阶段 0 要求 |
|---|---|---|---|
| **T001** | DSH 插件技术验证 | DSH | 依据实际安装版本验证插件目录/注册/工具注册/Skill 加载/MCP Client/配置持久化；提供最小可运行 Demo；不修改 DSH 源码 |
| **T002** | Remote MCP 技术验证 | DSH | 最小 Remote MCP Server，验证启动/连接/工具发现/调用/认证/异常；实现 `system_ping` |
| **T003** | Shopee OAuth 验证 | Platform | 授权 URL、回调、Code 换 Token、刷新、Shop/Merchant ID 场景、权限范围、测试/生产差异；标注未验证事项 |
| **T004** | Shopee 数据 API 验证 | Platform | 店铺/商品/订单接口的路径、参数、签名、分页、速率、权限、字段、更新时间；无真实授权用 Mock 并标注 |
| **T005** | 后端工程初始化 | Backend | FastAPI+SQLAlchemy2+Alembic+MySQL+Redis+Celery+Compose+Pytest；`/health`、DB/Redis/Worker 检查 |
| **T006** | 核心领域模型设计 | Backend | User/Organization/OrganizationMember/License/LicenseActivation/Store/PlatformAccount/PlatformCredential/OAuthState/SyncJob/SyncCursor/AgentTask；多租户、迁移可执行、Token 加密、激活码存 Hash、可审计 |
| **T007** | Web SaaS 原型 | Frontend | 页面信息架构、菜单、运营总览/店铺管理/登录激活原型；复用成熟组件 |
| **T008** | 质量保障 | QA | 单元/集成/多租户隔离/OAuth 安全测试策略、Token 泄漏检查、Docker 部署检查 |

- **DOC-01** 项目文档基座（Docs，本任务）
- **ACCEPT-01** 阶段 0 验收报告与 CTO 提交材料（Docs）

完整 DAG 与实时状态见 [`TASKS.md`](TASKS.md)。

---

## 四、阶段 0 非目标

明确**不在**阶段 0 范围：

- 不开发完整业务功能（不做全量商品/订单操作闭环）。
- 不做多平台（仅 Shopee），不接第二个电商平台。
- 不做生产环境上线与容量压测。
- 不拆微服务、不使用 Kubernetes。
- 不修改 DeepSeek Harness 源码。
- 不实现完整的审批工作流 UI（仅做机制设计与原型）。

---

## 五、功能需求（阶段 0 视角）

阶段 0 以「可验证的技术骨架 + 原型」为交付，不追求功能完备。

### 5.1 后端与数据（T005 / T006）

- 提供 `/health`：聚合 DB、Redis、Celery Worker 状态。
- 数据库连接检查、Redis 连接检查、Worker 状态检查可运行。
- 核心领域模型支持多租户、可迁移、可审计。

### 5.2 平台接入（T003 / T004）

- Shopee OAuth 流程有官方依据与可运行验证方案。
- 首期数据 API 的关键约束（权限/参数/分页/速率）明确。

### 5.3 Agent 集成（T001 / T002）

- DSH 能发现并调用 Remote MCP 的 `system_ping`。
- MCP 工具与 Web 共用 Service 层，Agent 不直连 DB、不持有 Token。

### 5.4 Web 原型（T007）

- 输出信息架构、菜单结构与关键页面原型（运营总览 / 店铺管理 / 登录激活）。

---

## 六、验收标准

阶段 0 完成须能逐项证明（对应 Brief 第七节）：

| # | 验收项 | 判定 |
|---|---|---|
| 1 | 后端服务可以启动 | 服务启动成功，`/health` 可访问 |
| 2 | MySQL 和 Redis 可以连接 | 连接检查通过 |
| 3 | Celery Worker 可以执行测试任务 | 测试任务成功执行 |
| 4 | DSH 能发现并调用 Remote MCP 的 `system_ping` | 工具可见 + 调用返回服务状态/版本 |
| 5 | Shopee OAuth 流程已通过官方资料核实，具备可运行验证方案 | 有官方链接 + 验证方案 |
| 6 | 商品和订单 API 的权限、参数、分页等关键约束已明确 | 有接口约束清单 |
| 7 | 数据库核心模型和多租户设计已完成 | 有模型设计 + 可执行迁移 |
| 8 | 项目文档完整 | Brief 第四节文档齐备 |
| 9 | 自动化测试可以运行 | 测试命令可执行并有结果 |
| 10 | 所有未验证事项都被明确记录 | 有「未验证/Mock」清单 |

> 完成后**停止**，不自动进入完整业务功能开发；向 CTO 提交阶段 0 验收报告（ACCEPT-01），等待下一阶段指令。

---

## 七、技术风险与待决事项

| 类别 | 风险 / 说明 |
|---|---|
| 环境 | 本地 Python 3.11.6，目标 3.12；Docker 镜像内统一到 3.12 |
| 第三方 API | 无真实 Partner App / 店铺授权时只能 Mock，不得声称真实联调成功 |
| 权限 | 不得假设所有 Shopee API 权限均已获批 |
| 数据安全 | Shopee Token 需加密保存且不暴露给 DSH Agent |
| 多租户隔离 | 所有租户数据须服务端权限校验 |
| 架构 | 模块化单体，避免过早拆分微服务 |

---

## 八、术语

| 术语 | 含义 |
|---|---|
| DSH | DeepSeek Harness，Agent 运行环境（不修改其源码） |
| MCP | Model Context Protocol，Agent 与业务能力之间的工具协议 |
| Remote MCP Server | 独立进程的 MCP 服务端，暴露 `system_ping` 与业务工具 |
| Agent Task | 可追踪、可重试、可审批的运营任务实体 |
| 模块化单体 | 单部署单元内按模块划分边界，不拆微服务 |
