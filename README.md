# CrossBorder AI

面向跨境电商卖家的 AI 运营工作台。

> 唯一权威规则来源：[`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md)。本文档与 Brief 冲突时，以 Brief 为准。
>
> 当前阶段：**阶段 0 — 技术验证与工程初始化**（尚不开发完整业务系统）。

---

## 一、项目简介

CrossBorder AI 不是聊天机器人，而是一个具备**真实业务数据、平台连接能力、任务执行能力和审批能力**的 AI 跨境电商运营系统。

- **产品交付模式**：DSH Plugin + Web SaaS + CrossBorder Cloud
- **首期平台**：Shopee
- **目标用户**：跨境电商卖家（首期聚焦 Shopee 卖家）

## 二、架构总览

### 2.1 技术栈（阶段 0 起）

| 层次 | 技术 |
|---|---|
| 后端 | Python 3.12、FastAPI、SQLAlchemy 2、Alembic |
| 数据 | MySQL 8、Redis |
| 异步任务 | Celery |
| Agent 集成 | Python MCP SDK（Remote MCP Server）+ DSH Plugin |
| 前端 | React + TypeScript |
| 工程化 | Docker Compose、Pytest |

> 注：本地开发机 Python 为 3.11.6，Docker 镜像内统一到 **3.12**（差异见 [PRD 风险记录](docs/PRD.md) 与 ADR）。

### 2.2 分层与边界（模块化单体）

```
┌─────────────────────────────────────────────┐
│  DSH Plugin (Agent 侧)                        │
│  └─ 只能通过 Remote MCP 工具调用业务能力        │
└───────────────┬─────────────────────────────┘
                │  MCP (system_ping / 业务工具)
┌───────────────▼─────────────────────────────┐
│  Web SaaS (React + TS)   │   Remote MCP      │
│           └──────┬───────┘                   │
│                  ▼                            │
│           业务 Service 层（Web/MCP 共用）      │
│                  ▼                            │
│      FastAPI · SQLAlchemy 2 · Celery          │
│           MySQL 8   ·   Redis                 │
└───────────────────────────────────────────────┘
```

**关键边界（强制）**：

- 采用**模块化单体**，不拆微服务、不使用 Kubernetes。
- **不修改 DSH 源码**；Agent 侧能力通过 Plugin + MCP 扩展。
- **Shopee Token 不暴露给 DSH Agent**。
- **Agent 不直连业务数据库**，只能经由 Service 层 / MCP 工具。
- **Web 与 MCP 共用业务 Service 层**，避免逻辑分叉。
- 所有租户数据在**服务端**做权限校验；敏感操作走**审批**。

## 三、快速开始（占位）

> ⚠️ 阶段 0 尚未交付可运行工程，以下为占位说明，工程初始化（T005）完成后由 Backend Agent 补全。

```bash
# 1) 克隆并进入工作区
cd crossborder-ai

# 2) 准备环境变量
cp .env.example .env      # 待 T005 提供

# 3) 启动依赖与服务
docker compose up -d       # 待 T005 提供 docker-compose.yml

# 4) 健康检查
curl http://localhost:8000/health
```

- 环境与依赖细节：[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)（Backend 维护）
- 接口与工具：[`docs/MCP_TOOLS.md`](docs/MCP_TOOLS.md)（DSH 维护）

## 四、阶段 0 范围

阶段 0 只做**技术验证与工程初始化**，不交付完整业务功能。范围包括：

- **T001** DSH 插件技术验证
- **T002** Remote MCP 技术验证（`system_ping`）
- **T003** Shopee OAuth 验证
- **T004** Shopee 数据 API 验证
- **T005** 后端工程初始化
- **T006** 核心领域模型设计
- **T007** Web SaaS 原型
- **T008** 质量保障
- **DOC-01** 项目文档基座
- **ACCEPT-01** 阶段 0 验收报告与 CTO 提交材料

> 完整 DAG、依赖与实时状态见 [`docs/TASKS.md`](docs/TASKS.md)。阶段 0 完成标准见 [PRD 验收标准](docs/PRD.md#六验收标准) 与 Brief 第七节。

**明确非目标**：不在阶段 0 开发完整业务功能、不做多平台、不做生产环境上线。

## 五、文档地图

| 文档 | 归属 | 说明 |
|---|---|---|
| [`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md) | Docs | 唯一权威规则来源 |
| [`AGENTS.md`](AGENTS.md) | Docs | 团队角色、协作与汇报规范 |
| [`docs/PRD.md`](docs/PRD.md) | Docs | 产品需求与阶段 0 范围/验收 |
| [`docs/TASKS.md`](docs/TASKS.md) | Docs | Phase 0 DAG 与任务状态 |
| [`docs/ADR/`](docs/ADR/) | Docs | 架构决策记录 |
| `docs/ARCHITECTURE.md` | Backend | 架构与工程约定 |
| `docs/DATABASE.md` | Backend | 数据模型 |
| `docs/SECURITY.md` | Backend | 安全设计 |
| `docs/SHOPEE_INTEGRATION.md` | Platform | Shopee 集成 |
| `docs/MCP_TOOLS.md` | DSH | MCP 工具说明 |
| `docs/QA_STRATEGY.md` | QA | 测试策略 |

## 六、当前状态

阶段 0 进行中。各任务的真实进展以 [`docs/TASKS.md`](docs/TASKS.md) 状态表为准；未达成事项不会标记为达成。

### 6.1 MCP 只读业务工具（P2.6-006）

Remote MCP Server（`mcp/`，`mcp==2.3.0`）在 `system_ping` 之外新增 **6 个只读业务工具**：
`list_stores` / `list_products` / `get_product` / `list_orders` / `get_order` / `get_inventory`。

- **分层**：`DSH Agent → MCP Server → 内部只读业务 REST API（/api/v1/stores…）→ CatalogQueryService → Adapter`；
  MCP **不直连数据库、不自带业务逻辑**，与 Web 共用业务 Service 层。
- **安全**：Agent→MCP 用 Bearer `MCP_TOKEN`；MCP→后端用服务端凭证 `BIZ_API_TOKEN`（org 由后端解析，工具无 org 参数）；
  店铺权限/组织隔离/能力门控由后端强制；买家 PII 默认脱敏；不返回 token/secret；**无写工具、无 execute/SQL/HTTP 绕过**。
- **接入**：复用 `dsh/mcp-bundle-example`（`mcp__demo__<tool>`），DSH 配置 + 健康检查 + 认证失败处理 + 演示见
  [`docs/MCP_TOOLS.md`](docs/MCP_TOOLS.md) §12；验收见 [`docs/P2_6_006_ACCEPTANCE.md`](docs/P2_6_006_ACCEPTANCE.md)。
- **验证**：协议 9/9 + DSH 同款 SDK 4/4 + 业务契约 19/19 + 真实后端集成（MCP→REST→Service→Mock Adapter）16/16。
- **状态**：实现完成；**真实 Shopee / MySQL8 / Redis = NOT VERIFIED**（Mock 平台客户端 + SQLite）；**未进入 Phase 3**。

---

© CrossBorder AI — 阶段 0 技术验证，内部文档。
