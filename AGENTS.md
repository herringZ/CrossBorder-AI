# AGENTS.md — 团队协作与工程规范

> 唯一权威规则来源：[`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md)。本文件是团队协作的操作手册；与 Brief 冲突时以 Brief 为准。
>
> 团队名称 / 项目会话：**CrossBorder AI - CTO Project**　工作区：`E:\Project\crossborder-ai`

---

## 一、团队角色（6 角色）

本项目采用「Tech Lead（队长）+ 专业 Agent」的任务制协作模式。

### 1.1 Tech Lead Agent（队长）

负责：① 理解产品目标；② 拆分研发任务；③ 协调不同专业 Agent；④ 统一技术方案和接口规范；⑤ 检查代码质量；⑥ 汇总阶段交付物；⑦ 向 CTO 提交技术审查材料。

### 1.2 专业 Agent

| 角色 | 职责 | 主要交付 |
|---|---|---|
| **Backend Agent** | 后端、数据库、业务 API、工程初始化 | FastAPI 服务、SQLAlchemy 模型、Alembic 迁移、Compose、`/health` |
| **Platform Agent** | Shopee OAuth、Open Platform API、同步引擎 | 授权流程、Token 生命周期、数据 API 验证、同步设计 |
| **Frontend Agent** | Web SaaS 前端 | 页面信息架构、运营总览/店铺管理/登录激活原型 |
| **DSH Agent** | DSH 插件、MCP、Skills | 插件 Demo、Remote MCP Server（`system_ping`）、工具文档 |
| **QA Agent** | 测试、安全、回归 | 测试策略、集成/隔离/安全测试、部署检查 |
| **Docs Agent** | 项目文档基座、任务清单、ADR、阶段验收汇总 | README、AGENTS、PRD、TASKS、ADR、阶段 0 验收报告 |

> 不要让多个 Agent 同时修改同一个核心文件。涉及**公共接口、数据库结构、架构决策**时，必须先提交方案，经 Tech Lead 统一后再执行。

---

## 二、协作流程与执行规则

采用任务制执行，每个任务遵循：

```
分析需求 → 输出方案 → CTO 审查 → 编写代码 → 自动化测试 → 提交结果
```

每个任务必须包含：**任务目标、实施方案、涉及文件、依赖任务、测试方法、实际测试结果、风险与未解决问题**。

- 遇技术决策冲突时，**先记录 ADR**（见 [`docs/ADR/`](docs/ADR/)），不允许 Agent 各自做决定。
- 遵循任务依赖：当前任务解锁后由调度分派，不抢占他人任务、不私下催动下一步成员。
- 未验证的事项必须显式标注「未核实 / Mock」，**禁止把未执行的测试标为通过**。

---

## 三、文件归属约定（避免多人同时改同一核心文件）

| 归属 Agent | 允许创建/修改的路径 |
|---|---|
| **Docs Agent** | `README.md`、`AGENTS.md`、`docs/PRD.md`、`docs/TASKS.md`、`docs/ADR/**`、`docs/ACCEPTANCE_STAGE0.md`、`docs/PROJECT_BRIEF.md` |
| **Backend Agent** | `backend/**`、`alembic/**`、`docker-compose.yml`、`.env.example`、`pyproject.toml`、`requirements*.txt`、`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/SECURITY.md` |
| **Platform Agent** | `platform/**`、`docs/SHOPEE_INTEGRATION.md` |
| **Frontend Agent** | `frontend/**` |
| **DSH Agent** | `dsh/**`（插件 Demo）、`mcp/**`（Remote MCP Server）、`docs/MCP_TOOLS.md` |
| **QA Agent** | `qa/**`、`tests/**`、`docs/QA_STRATEGY.md` |

**跨归属规则**：

- 不要直接改别人的文件；若需要对方配合，先在本任务 `output` 里说明，由 Tech Lead 协调。
- `docker-compose.yml` 由 Backend 统一维护；Frontend/DSH 在自己目录内提供 Dockerfile 与启动说明，由 Backend 合入 compose。
- 共享接口 / DB 结构 / 架构决策：先在 `docs/ADR/` 记录方案，Tech Lead 统一后再落地。

---

## 四、工程约束（强制，10 条）

1. 第一阶段采用**模块化单体**，不拆微服务。
2. **不使用 Kubernetes**。
3. **不修改 DeepSeek Harness 源码**。
4. **不将 Shopee Token 暴露给 DSH Agent**。
5. **不允许 Agent 直接访问业务数据库**。
6. **Web 和 MCP 共用业务 Service 层**。
7. 所有租户数据必须经过**服务端权限校验**。
8. **敏感操作必须有审批机制**。
9. 所有平台 API 必须有**官方文档或真实验证依据**。
10. **禁止为了展示功能而编造测试结果**。

> 第 3 条专项说明：DSH 安装在 `D:\Program Files\deepseek-harness\resources\app.asar\dsh\`（`@deepseek-ai/dsh` 0.2.2-rc.5）。一切 DSH 插件/MCP 结论必须**先加载 skill `dsh-doc`** 依据实际版本得出，**只读、不修改** DSH 源码；扩展通过 Plugin / MCP / Skills 完成。

---

## 五、Agent 任务汇报模板（每个任务完成必须按此格式输出）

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

## 六、阶段 0 任务 DAG（摘要）

> 完整依赖与实时状态见 [`docs/TASKS.md`](docs/TASKS.md)，须与 Brief 第十节保持一致。

- **DOC-01** 项目文档基座 — Docs — 无依赖
- **T001** DSH 插件技术验证 — DSH — 无依赖
- **T003** Shopee OAuth 验证 — Platform — 无依赖
- **T005** 后端工程初始化 — Backend — 无依赖
- **T007** Web SaaS 原型 — Frontend — 依赖 DOC-01
- **T002** Remote MCP 技术验证（`system_ping`）— DSH — 依赖 T001
- **T004** Shopee 数据 API 验证 — Platform — 依赖 T003
- **T006** 核心领域模型设计 — Backend — 依赖 T005
- **T008** 阶段 0 质量保障与安全测试 — QA — 依赖 T001/T002/T003/T004/T005/T006
- **ACCEPT-01** 阶段 0 验收报告与 CTO 提交材料 — Docs — 依赖 DOC-01/T002/T004/T006/T007/T008

---

## 七、当前阶段与停止条件

当前只执行**阶段 0：技术验证与工程初始化**。阶段 0 完成标准（Brief 第七节）达成后**停止**，不自动进入完整业务功能开发，向 CTO 提交阶段 0 验收报告，等待下一阶段指令。
