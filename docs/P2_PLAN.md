# CrossBorder AI · Phase 2 实施计划（Shopee 台湾专项 · P2_PLAN）

> 依据：CTO《Phase 2 Shopee Taiwan 接入专项任务书》。
> 规则来源：`docs/PROJECT_BRIEF.md`、`docs/ACCEPTANCE_PHASE1.md`。
> **本轮范围（CTO §6 第一/二阶段 + §8 纪律）**：只做「检查现有仓库 / 核实官方资料 / 设计任务 / 输出文件变更计划 / 建立必要 CI 骨架」，**不开发完整业务功能**；完成后提交 CTO 审查，审查前不进入真实业务开发。
> 平台：Shopee 台湾站（TW）；店铺类型：本地店（Local）+ 跨境店（Cross Border）；开发者身份：**自研自用**（连接本公司自有/获授权店铺，**不以第三方 SaaS/ISV 身份申请**）；**不得假设已具备开发者资格/Partner App/生产权限**。

---

## 0. 产品与架构约束
- 平台首期：Shopee TW；Local Shop 与 Cross Border Shop 共享统一领域模型，差异用 capability + adapter 表达。
- 架构：模块化单体 + 独立 Worker + Remote MCP；不拆微服务；不改 DSH 源码；Shopee 为独立平台 Adapter。
- 硬约束：全租户隔离；平台 Token 不进前端/日志/MCP 返回/Agent Prompt；敏感写操作走审批；**禁止用 Mock 代替真实平台验收**。

---

## 1. 执行阶段（CTO §6）
| 阶段 | 内容 | 本轮是否执行 |
|---|---|---|
| 一 | P2-001 官方资格/接口核实 + P2-003 CI 骨架 + P2-002 数据保护方案研究 | ✅ 本轮 |
| 二 | 汇总资格结论/接口矩阵/数据安全设计 → **提交 CTO 审查** | ✅ 本轮末提交 |
| 三 | CTO 确认资格并取得测试凭证后 → Sandbox 真实联调 | ⛔ 待凭证 |
| 四 | OAuth/Token/商品/订单真实同步（P2-004/005 实现） | ⛔ 后续 |
| 五 | MCP 只读业务工具（P2-006 实现） | ⛔ 后续 |

---

## 2. 任务全量（P2-001 ~ P2-006）与本轮动作

### P2-001 Shopee 台湾站官方资格和接口核实（Owner: Platform）
- 研究 A 开发者资格 / B App 与授权 / C API 能力（Local 与 Cross Border 分别验证：商品列表/详情、SKU 变体、库存、商品更新、订单列表/详情、订单状态、物流、Webhook）。
- 每个接口标注：官方链接 / Path / Method / 权限 / 适用店铺类型 / 是否需额外审批 / 请求参数 / 响应结构 / 限流 / **当前是否已验证**。不确定标 **UNVERIFIED**，不猜测。
- **本轮交付**：`docs/SHOPEE_TW_ACCESS_RESEARCH.md`（研究核实，非实现）。
- 现状复用：`docs/SHOPEE_INTEGRATION.md` §0–45、`platform/_research/`、`platform/prep/*`。

### P2-002 台湾站个人资料安全与数据合规（Owner: Backend + QA）
- 依据 Shopee 台湾开发者指南 + 适用数据保护政策设计：买家姓名/电话/地址独立存储并加密、>90 天删除或永久去标识、不持久化含 PII 的物流标签、PII 访问控制+审计、自动清理任务、导出/删除机制。
- **90 天规则必须以官方政策原文确认适用范围**，不得误解为“所有订单业务数据都删除”。
- **本轮交付**：`docs/SHOPEE_TW_DATA_PROTECTION.md`（设计方案 + 官方 90 天规则出处）、**数据模型变更方案（DDL 草案/E-Alembic 迁移草案）**、自动清理任务设计、安全测试方案；QA 出安全测试矩阵/合规复核（qa 归属）。
- **本轮不做**：真实 PII 数据处理联调（待 Sandbox 凭证）。

### P2-003 真实基础设施 CI 验证（Owner: Backend）
- 建 GitHub Actions 工作流，真实 MySQL8 + Redis + Backend + Celery Worker；验证：Alembic 真实迁移（MySQL，禁 SQLite 替代）、DB 连接、Redis PING、Celery 异步任务、Token 加密落库、Redis 多实例 OAuth Code 去重、多租户隔离、缺密钥 fail-closed。
- **本轮交付（骨架）**：`.github/workflows/infra-integration.yml` + `docs/P2_INFRA_CI.md`；**Actions 实跑 = NOT VERIFIED**（本机无 Docker/无远端 runner），须 CTO 提供仓库+push 后复跑。

### P2-004 Shopee 双店铺类型 Adapter（Owner: Platform + Backend）— 后续阶段
- 目录 `backend/app/adapters/platforms/shopee/`：client/auth/signer/webhook/capabilities；`adapters/{base,local_shop,cross_border_shop}.py`；`services/{product,order,inventory}.py`。共享接口 + capabilities，业务层禁止大量 if/else 判店铺类型；Shop/Merchant ID 与授权类型明确关联；权限缺失给明确错误；不得用 Mock 推断真实支持。**先交接口设计与数据模型，再开发**（本轮仅纳入设计，不实现）。

### P2-005 Token 生命周期管理（Owner: Backend）— 后续阶段
- Token 加密存储、自动刷新、Celery Beat 调度、失败重试/指数退避、并发刷新保护、过期/失效状态、撤销后数据处理、密钥轮换。**复用 P1 的 crypto/security_checks + platform/refresh**；本轮不实现。

### P2-006 MCP 业务工具设计（Owner: DSH）— 后续阶段
- 工具：`shopee_store_list/store_status/product_list/product_detail/order_list/order_detail/sync_status`。经 CrossBorder Cloud API；DSH 不直连 DB；不返回 Token；每调用服务端校验 user/org/store 权限；PII 默认脱敏；写操作走审批。**先只读**。本轮不实现。

---

## 3. 本轮任务 DAG
```
Wave1: P2-001(Platform 研究) | P2-002(Backend 数据保护方案)
Wave2: P2-003(Backend CI 骨架)←P2-002 ; P2-002-QA(QA 安全测试矩阵)←P2-002
Wave3: P2-ACCEPT(Docs)←P2-001/P2-002/P2-002-QA/P2-003
```
> P2-004/005/006 为本阶段后续（Sandbox 之后）任务，本轮仅列入总计划，不派发。

---

## 4. 文件归属（防并发写同一核心文件）
| Agent | 本轮允许范围 |
|---|---|
| Platform | `docs/SHOPEE_TW_ACCESS_RESEARCH.md`、`platform/**`、`docs/SHOPEE_INTEGRATION.md` |
| Backend | `backend/app/**`、`backend/tests/**`、`alembic/**`、`docs/SHOPEE_TW_DATA_PROTECTION.md`、`.github/workflows/infra-integration.yml`、`docs/P2_INFRA_CI.md`、`docs/{DATABASE,SECURITY,ARCHITECTURE}.md` |
| QA | `qa/**`、`docs/QA_STRATEGY_PHASE2.md`（数据保护安全测试矩阵/合规复核） |
| Docs | `docs/P2_PLAN.md`、`docs/P2_TASKS.md`、`docs/P2_ACCEPTANCE.md`、`docs/ADR/**` |
| Tech Lead | 统筹/评审/**统一 Git 提交**/ADR 裁决 |

---

## 5. Git 与提交（执行纪律 #9）
- 仓库当前无 `.git`；执行首步 `git init` + 基线提交（Phase0/1 现状）。
- **每任务完成后 Tech Lead 串行提交**（避免并发写 index），commit=`P2-00X: <摘要>`，hash 回填 `docs/P2_TASKS.md`；不 push 远端（除非 CTO 指定）。

---

## 6. NOT VERIFIED 预判（本轮）
| 项 | 原因 | 处理 |
|---|---|---|
| P2-001 资格/接口真实可用性 | 无 Partner 凭证/无官方账号 | 仅官方文档核实；个别规则 **UNVERIFIED** |
| P2-003 Actions 实跑 | 无 Docker/无远端 runner | 仅骨架+静态校验，标 NOT VERIFIED |
| P2-002 真实 PII 处理/90 天清洗实测 | 无真实订单/PII | 方案+迁移草案+单测（合成数据）；真实处理待 Sandbox |
| 商品/订单真实读取 | 待凭证 | 未开始 |

---

## 7. 本轮交付物（提交 CTO 审查）
`docs/P2_PLAN.md`、`docs/P2_TASKS.md`、`docs/SHOPEE_TW_ACCESS_RESEARCH.md`、`docs/SHOPEE_TW_DATA_PROTECTION.md`、`docs/P2_INFRA_CI.md`、`docs/P2_ACCEPTANCE.md`（本轮汇总，含 NOT VERIFIED 与待 CTO 决策）。

## 8. 需 CTO 提供/确认（进入第三阶段前提）
1. 确认台湾站开发者资格结论与申请主体（大陆公司主体可否）。
2. 提供 Test/Live Partner ID+Key、Sandbox 测试账号与授权店铺。
3. 回调域名、App 类型与 API 权限清单、PII 审批需求、静态 IP（如需要）。
4. 是否提供 GitHub 仓库/远端以实跑 P2-003 CI。

---

_（本文件为台湾专项 Phase 2 实施计划；本轮只执行研究/设计/CI 骨架，完成后 STOP 等 CTO 审查。）_
