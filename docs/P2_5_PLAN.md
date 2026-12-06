# CrossBorder AI · Phase 2.5 实施计划（P2_5_PLAN）

> 依据：CTO《Phase 2 最终验收决议与 Phase 2.5 任务书》。
> 规则：`docs/PROJECT_BRIEF.md`、`docs/P2_FINAL_ACCEPTANCE.md`。
> 基线（P2.5-001 核实）：**HEAD = `342a5a8`**，工作树 **clean**，13 条提交；HEAD 上 `pytest qa` = **94 passed**、`pytest backend` = **53 passed / 3 skipped**。
> 阶段限制：不使用未批准生产凭证；不对真实店铺写操作；不开启 PII 生产自动清理；Mock 不得标为真实联调；未验证 Shopee 能力不得写入正式承诺；**不得自行宣布进入 Phase 3**。

---

## 1. P2.5-001 Git 交付状态核实（Tech Lead，已完成）
- `git status --short` → clean（无未提交改动）。
- `git rev-parse HEAD` → `342a5a8ed67d8227e80a006cbf444017dd77411f`（short `342a5a8`）。
- `git log --oneline -15` → 13 条（baseline + P2 各任务）。
- P2-FIX-03/04/05/06 提交均存在：`9135d26/4f0e6ba/4cda1bf/36707d9`；FINAL `940f611`；TASKS `342a5a8`。
- `P2_FINAL_ACCEPTANCE.md` 的 Git 描述与仓库一致（附录 A 记录 commit；无冲突）。
- HEAD 上复跑：`pytest qa` 94 passed；`pytest backend` 53 passed/3 skipped。
- **结论：达成。报告与 Git 实际状态无冲突；测试结果与最终代码版本(HEAD=342a5a8)对应。**

---

## 2. 任务拆解（P2.5-002 ~ 005）

### P2.5-002 GitHub Actions 真实运行（Owner: Backend）
- 配置仓库/Actions；用 MySQL8 + Redis7 服务容器；验证 Alembic 真实迁移、Token 加密落库、Redis SET NX 幂等、Celery Worker、Celery Beat、租户隔离、密钥缺失 fail-closed。
- **当前无 GitHub 远端 → 无法产生真实 Run URL/日志；不得伪造**。交付：完善 workflow（补 Celery Beat/幂等断言等）+ `docs/P2_CI_ACTIVATION.md` 更新（负责人条件、激活步骤、Run URL 占位）。状态 **NOT VERIFIED**，直到 CTO 提供仓库+secrets 实跑回填。

### P2.5-003 Shopee ISV 资格确认（Owner: Platform）
- 前提：**CrossBorder AI 作为面向外部卖家的商业化 SaaS**（ISV 视角）。
- 核实：大陆公司主体申请 TW ISV 资格、ISV+ERP 要求、New Developer Audit、ISO27001+台湾数据存储、本地电商平台接入、Account Manager 流程；输出官方咨询邮件与待确认问题。
- 结论严格区分【官方原文】/【官方直接结论】/【推断】/【UNVERIFIED】；**不得把 Registered Business 自营店权限当作 ISV 商业化资格**。
- 更新 `docs/SHOPEE_TW_DEVELOPER_ELIGIBILITY.md`（新增 ISV 章节）。

### P2.5-004 SEC-P2 安全实现准备（Owner: Backend + QA）
- 将 PII 导出/删除 API 拆成**可独立验收**任务，覆盖：owner/admin 授权、operator/viewer 拒绝、跨租户隔离、maker-checker 审批、二次确认、幂等+限流、审计事件、审计写入失败 fail-closed、明文 PII 不入普通日志。
- **先输出 API 契约、数据流、测试矩阵**，待 CTO 审核后再实现（本轮不实现）。
- 交付：`docs/P2_SECURITY_REVIEW.md`（契约+数据流，Backend）+ `docs/QA_STRATEGY_PHASE2.md`（测试矩阵，QA）+ 必要 ADR。

### P2.5-005 Shopee Adapter 契约设计（Owner: Platform）
- 接口抽象 + 领域模型 + 能力矩阵设计：Local / Cross Border、shop_id/merchant_id、shop_type、region、capabilities、OAuth 授权上下文、商品/订单/库存接口契约。
- 不得虚构 API 字段/权限/能力；无官方依据标 **UNVERIFIED**；不接真实 Partner Key、不做 Sandbox 联调。
- 交付：`docs/SHOPEE_TW_ADAPTER_CONTRACT.md`（+ 必要 ADR）。

---

## 3. DAG 与波次
```
W1: P2.5-002(Backend)  |  P2.5-003(Platform)
W2: P2.5-004(Backend)←P2.5-002 | P2.5-005(Platform)←P2.5-003
W3: P2.5-004-QA(QA)←P2.5-004
W4: P2.5-ACCEPT(Docs)←P2.5-002/003/004/004-QA/005 (+ P2.5-001 已由 Tech Lead 完成)
```

## 4. 文件归属（防并发）
| Agent | 范围 |
|---|---|
| Backend | `backend/**`、`.github/workflows/infra-integration.yml`、`docs/P2_CI_ACTIVATION.md`、`docs/P2_SECURITY_REVIEW.md` |
| Platform | `platform/**`、`docs/SHOPEE_TW_DEVELOPER_ELIGIBILITY.md`、`docs/SHOPEE_TW_ADAPTER_CONTRACT.md` |
| QA | `qa/**`、`docs/QA_STRATEGY_PHASE2.md` |
| Docs | `docs/P2_TASKS.md`、`docs/P2_FINAL_ACCEPTANCE.md`、`docs/P2_5_ACCEPTANCE.md`、`docs/ADR/**` |
| Tech Lead | 统筹、P2.5-001、**统一 Git 提交** |

## 5. 交付物（CTO §四）
更新：`P2_TASKS.md`、`P2_FINAL_ACCEPTANCE.md`、`P2_5_PLAN.md`（本文件）、`SHOPEE_TW_DEVELOPER_ELIGIBILITY.md`、`P2_SECURITY_REVIEW.md`。
新增：`P2_5_ACCEPTANCE.md`、`docs/ADR/` 必要决策记录。

## 6. 最终汇报格式（CTO §五）—— 每任务含：①编号 ②实际修改文件 ③Git Commit ④执行命令 ⑤实际测试输出 ⑥失败/遗留 ⑦达成/部分/NOT VERIFIED ⑧需否 CTO 决策。

## 7. 预判 NOT VERIFIED
- P2.5-002 Actions 实跑（无远端）；P2.5-003 ISV 资格（官方未明确/无凭证）；P2.5-004/005 仅设计（未实现/未联调）。真实 MySQL/Redis/Celery、Shopee Sandbox、PII 真实处理均 **NOT VERIFIED**。

---

_（本文件为 Phase 2.5 计划；执行完 5 项后提交 P2_5_ACCEPTANCE，STOP 等 CTO 审核，不进入 Phase 3。）_
