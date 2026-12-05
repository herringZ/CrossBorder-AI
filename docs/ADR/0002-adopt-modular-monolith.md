# ADR-0002：采用模块化单体架构

- **状态**：已接受（Accepted）
- **日期**：2026-12-03
- **决策者**：Tech Lead
- **相关**：Brief 第五节工程约束第 1/2 条；任务 T005 / T006
- **Supersedes**：无

---

## 一、背景（Context）

阶段 0 需要落地后端工程与核心领域模型，同时明确长期演进方向。约束来自 Brief 第五节：

- 第 1 条：**第一阶段采用模块化单体，不拆微服务**。
- 第 2 条：**不使用 Kubernetes**。

项目处于 greenfield，团队规模小、需求尚未稳定、需要快速验证；过早拆分微服务会带来分布式事务、服务发现、部署编排等额外复杂度，与阶段 0「技术验证」目标不符。同时业务域（用户/组织/许可/店铺/平台账户/同步/Agent 任务）之间存在较清晰的边界，适合在单体内**按模块划分**。

## 二、决策（Decision）

1. 第一阶段采用 **模块化单体（Modular Monolith）**：**单个可部署单元**，内部按业务域划分模块，模块间通过**显式接口 / Service 层**交互。
2. **不拆微服务**、**不使用 Kubernetes**；本地与部署统一以 **Docker Compose** 编排。
3. 模块划分遵循领域边界，建议（阶段 0 最小集）：
   - `identity`：User / Organization / OrganizationMember
   - `licensing`：License / LicenseActivation
   - `commerce`：Store / PlatformAccount / PlatformCredential
   - `platform_sync`：OAuthState / SyncJob / SyncCursor
   - `agent`：AgentTask（经 MCP 工具暴露，不直连 DB）
4. **Web 与 MCP 共用同一业务 Service 层**（工程约束第 6 条）；两者只是**入口适配器**，不含重复业务逻辑。
5. 模块间禁止跨模块直接读写对方数据表；须通过对方 Service 接口调用，保持**可拆分边界**，为未来演进预留空间。

## 三、后果（Consequences）

- **正面**：部署简单（单一服务 + Compose）；开发迭代快；避免分布式复杂度；模块边界清晰便于后续按需拆分。
- **负面 / 风险**：
  - 若缺乏自律，模块边界易腐化为「大泥球」→ 需在代码评审中强制模块分层与 Service 层收口。
  - 单进程资源耦合，规模化需靠水平复制 + 外部化状态（MySQL/Redis）。
- **缓解措施**：明确模块目录结构、接口契约与依赖方向（依赖单向、禁止环依赖）；以测试保障边界。

## 四、替代方案（Alternatives）

| 方案 | 否决原因 |
|---|---|
| 微服务（多服务 + K8s） | 违反工程约束第 1/2 条；阶段 0 过度工程，分布式成本高 |
| 单体但无模块划分（传统大泥球） | 边界不清，未来难以拆分，维护成本高 |
| Serverless / FaaS | 与 Celery 长任务、常驻 Worker、Docker Compose 目标不符 |

## 五、参考资料（References）

- [`../PROJECT_BRIEF.md`](../PROJECT_BRIEF.md) 第五节（工程约束）、第三节（T005/T006）
- [`../PRD.md`](../PRD.md)
- 决策制度见 [ADR-0001](0001-record-architecture-decisions.md)
