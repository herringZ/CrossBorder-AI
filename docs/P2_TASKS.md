# CrossBorder AI · Phase 2（Shopee 台湾专项）任务清单（P2_TASKS）

> 依据：[`P2_PLAN.md`](P2_PLAN.md)、CTO《Shopee Taiwan 专项任务书》。规则：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。
> 本轮（CTO §6 第一/二阶段）：研究核实 + 方案设计 + 文件变更计划 + CI 骨架；**不做完整业务开发**。完成后 STOP 等 CTO 审查。
> 维护：Docs（状态表）+ Tech Lead（Commit 列）。
>
> **验收报告约定（2026-12-07 CTO 指示，自 P2.6 起生效）**：每个批次**统一提交一份合并验收报告**，不再按任务分别出具多份。

## 一、状态说明
`未开始` / `进行中` / `已完成` / `阻塞` / `失败` / `NOT VERIFIED`（已交付但环境未能验证）/ `待凭证`（需 CTO/产品提供后方可推进）。

## 二、任务状态表

| 编号 | 任务 | Owner | 依赖 | 状态 | 交付物 | 验证(真实) | Commit |
|---|---|---|---|---|---|---|---|
| **P2-001** | Shopee TW 官方资格和接口核实 | Platform | — | 已完成 | `docs/SHOPEE_TW_ACCESS_RESEARCH.md` | 官方文档核实；不确定性=UNVERIFIED（48 处） | `3126ff2` |
| **P2-002** | TW 个人资料安全与数据合规（方案+迁移+清理设计+安全测试） | Backend | — | 已完成 | `docs/SHOPEE_TW_DATA_PROTECTION.md`、迁移 0005、`pii_service`、合成单测 | 合成单测 11 通过（pii）；真实 PII/真实清洗=NOT VERIFIED | `4c91856` |
| **P2-002-QA** | TW 数据保护安全测试矩阵与合规复核 | QA | P2-002 | 已完成 | `docs/QA_STRATEGY_PHASE2.md`、`qa/test_phase2_pii_security.py` | 矩阵+复核完成；**当前 qa 94 passed（P2-FIX-06 后全绿）** | `3952be7` |
| **P2-003** | 真实基础设施 CI 验证（骨架） | Backend | P2-002 | 已完成 | `.github/workflows/infra-integration.yml`、`docs/P2_INFRA_CI.md`、`scripts/ci/**` | 工作流静态校验 OK（steps=17）；Actions 实跑=NOT VERIFIED | `56358d7` |
| **P2-FIX-01** | 修复 SEC-P1：PII 默认脱敏（masked=True） | Backend | P2-002 | 已完成 | `backend/app/services/pii_service.py`、`backend/tests/test_pii_compliance.py` | pii 11 passed；backend 50 passed/3 skipped | `4c91856` |
| **P2-FIX-02** | 修复 QA 测试漂移：PII 默认脱敏断言更新 | QA | P2-FIX-01 | 已完成 | `qa/test_phase2_pii_security.py`、`docs/QA_STRATEGY_PHASE2.md` | 删除 known_gap 用例、新增 test_default_read_masked_true（1 passed）；提交时点 qa 93 passed / backend 50/3 | `3952be7` |
| **P2-FIX-03** | GitHub Actions 真实验证（检查完善 + 无远端列条件） | Backend | P2-003 | 已完成（Actions 实跑 NOT VERIFIED） | `.github/workflows/infra-integration.yml`、`docs/P2_CI_ACTIVATION.md` | 静态校验 OK（steps=17，timeout 30，secrets preflight）；无远端→Actions 实跑 NOT VERIFIED | `9135d26` |
| **P2-FIX-04** | Shopee 台湾开发者资格进一步核实（7 问 + 咨询邮件） | Platform | P2-001 | 已完成 | `docs/SHOPEE_TW_DEVELOPER_ELIGIBILITY.md` | 7 问标签化+原文+更新时间；未确认项=UNVERIFIED（大陆主体/审计适用性/AM） | `4f0e6ba` |
| **P2-FIX-05** | 安全设计补强（PII 导出/删除权限 + shop_type 模型 + 生产禁用开关） | Backend | P2-002 | 已完成（设计；SEC-P2 仅设计） | `docs/P2_SECURITY_REVIEW.md`、`docs/SHOPEE_TW_DATA_MODEL.md`、`pii_service.py`、`config.py` | backend 53/3；NEW-1 已由 P2-FIX-06 修复 | `4cda1bf` |
| **P2-FIX-06** | 修复 NEW-1：retention 测试适配清理门控 | QA | P2-FIX-05 | 已完成 | `qa/test_phase2_pii_security.py`、`docs/QA_STRATEGY_PHASE2.md` | qa 94 passed / backend 53/3；新增默认禁用 no-op 用例 | `36707d9` |
| **P2-ACCEPT** | 本轮（研究/设计/CI 骨架）验收汇总 | Docs | P2-001/002/002-QA/003/FIX-01 | 已完成 | `docs/P2_ACCEPTANCE.md`、本文件更新 | 对照 CTO 交付物 §八 | `d5815c5` |
| **P2-FINAL** | P2 收尾最终验收报告 | Docs | P2-FIX-02/03/04/05/06 | 已完成（报告；NEW-1 已修复） | `docs/P2_FINAL_ACCEPTANCE.md`、本文件更新 | P2-FIX-02 确认；NEW-1 已修复(qa 94 passed)；CMP-1/VER-1/Actions/SEC-P2=NOT VERIFIED | `940f611` |
| P2-004 | Shopee 双店铺 Adapter（接口设计→开发） | Platform+Backend | P2-001、P2-002 | 未开始（后续/待凭证） | 接口设计、`backend/app/adapters/platforms/shopee/**` | 待 Sandbox | — |
| P2-005 | Token 生命周期管理 | Backend | P2-004 | 未开始（后续/待凭证） | Celery Beat 刷新、锁、状态、迁移 | 真实 Redis/Worker 待 CI | — |
| P2-006 | MCP 只读业务工具 | DSH | P2-004、P2-002 | 未开始（后续/待凭证） | `mcp/**`、工具清单 | 真实数据待联调 | — |

## 二之二、Phase 2.5 任务状态表

> 依据 [`P2_5_PLAN.md`](P2_5_PLAN.md)；详见 [`P2_5_ACCEPTANCE.md`](P2_5_ACCEPTANCE.md)。基线 HEAD=`342a5a8`（13 commits）。判定：达成/部分/NOT VERIFIED；本轮设计类「仅设计、未实现」如实标注。

| 编号 | 任务 | Owner | 状态 | 交付物 | 真实结果 | Commit |
|---|---|---|---|---|---|---|
| **P2.5-001** | Git 交付状态核实 | Tech Lead | 已完成 | 核实报告 | HEAD=342a5a8、13 commits、qa 94/backend 53·3 | `342a5a8` |
| **P2.5-002** | GitHub Actions 真实运行 | Backend | 部分达成（Actions NOT VERIFIED） | workflow、`P2_CI_ACTIVATION.md`、`scripts/ci/check_celery_beat.py` | steps=18；check_celery_beat OK；无远端→NOT VERIFIED | 未提交 |
| **P2.5-003** | Shopee ISV 资格确认 | Platform | 部分达成（文档；ISV 资格 UNVERIFIED） | `SHOPEE_TW_DEVELOPER_ELIGIBILITY.md §7–§13` | 分级标签+ISV 咨询邮件；资格=UNVERIFIED | 未提交 |
| **P2.5-004** | SEC-P2 安全实现准备（API 契约+数据流） | Backend | 仅设计（NOT IMPLEMENTED） | `P2_SECURITY_REVIEW.md`、`ADR/0003-pii-dsr-approval-design.md` | 契约/数据流/ADR；无实现 | 未提交 |
| **P2.5-004-QA** | SEC-P2 测试矩阵 | QA | 仅设计（矩阵待实现） | `QA_STRATEGY_PHASE2.md §7` | SP2-M01~M10 十项 ⏳待实现 | 未提交 |
| **P2.5-005** | Shopee Adapter 契约设计 | Platform | 仅设计 | `SHOPEE_TW_ADAPTER_CONTRACT.md`、`ADR/0004-capability-driven-shopee-adapter.md` | 19+2 能力矩阵；无实现/未联调 | 未提交 |
| **P2.5-ACCEPT** | Phase 2.5 验收汇总 | Docs | 已完成 | `P2_5_ACCEPTANCE.md`、本文件更新 | 对照 CTO §五 8 项 | 未提交 |

> 注：P2.5-002~005 交付当前为**未提交工作树变更**，待 Tech Lead 串行提交；P2.5-001 核实时点工作树 clean。

---

## 二之三、Phase 2.6-002 子任务状态表

> 依据 [`P2_6_002_CONTRACT.md`](P2_6_002_CONTRACT.md)；详见 [`P2_6_002_ACCEPTANCE.md`](P2_6_002_ACCEPTANCE.md)。基线 HEAD=`891c2a5`（31 commits）。

| 编号 | 任务 | Owner | 状态 | 交付物 | Commit |
|---|---|---|---|---|---|
| **P2.6-002-01** | Store shop_type/merchant_id + Alembic 0006 | Backend | 已完成 | `models/store.py`、`0006_store_shop_type.py`、`test_store_shop_type.py` | `f71a59f` |
| **P2.6-002-02** | SEC-1 Membership 实时校验 + 缓存 | Backend | 已完成 | `security/membership.py`、`test_membership_enforcement.py` | `64b554a` |
| **P2.6-002-03** | 平台凭证与店铺授权 Service | Backend | 已完成 | `services/platform_credential_service.py` 等、`test_credential_auth_services.py` | `e9fa133` |
| **P2.6-002-04** | OAuth HTTP 路由（Mock） | Platform | 已完成（Mock；真实 NOT VERIFIED） | `api/oauth.py`、`test_oauth_routes.py` | `6e8a474` |
| **P2.6-002-05** | Token 自动刷新（Beat+Redis 锁+原子更新） | Backend | 已完成 | `services/token_refresh_service.py`、`tasks/token_refresh.py`、`test_token_refresh.py` | `158a18c` |
| **P2.6-002-06** | 店铺解绑与重授权 API | Backend（Tech Lead 收口） | 已完成 | `api/store_lifecycle.py`、`test_store_lifecycle_api.py` | `589fde2` |
| **P2.6-002-07** | API_SPEC 文档 | Backend | 已完成 | `API_SPEC.md`、`scripts/ci/check_api_spec.py`（17 端点一致） | `891c2a5` |
| **P2.6-002-08** | QA 测试（SEC-1/Migration/OAuth/刷新/解绑/跨租户/泄露） | QA | 已完成（测试全绿；**未提交**） | `qa/test_p2_6_002_*.py`(5 文件 27 项)、QA_STRATEGY_PHASE2 §9 | 未提交 |
| **P2.6-002-ACCEPT** | P2.6-002 验收汇总 | Docs | 已完成 | `P2_6_002_ACCEPTANCE.md`、本文件更新 | 未提交 |

> 真实测试：backend 101 passed/3 skipped；qa 121 passed；check_api_spec OK 17 endpoints；alembic 0006 upgrade↔downgrade↔upgrade（SQLite 替身）。真实 Shopee Sandbox/API、真实 MySQL/Redis/Celery = **NOT VERIFIED**。**不得进入 Phase 3。**

---

## 二之四、Phase 2.6-004 子任务状态表

> 依据 [`P2_6_003_004_CONTRACT.md`](P2_6_003_004_CONTRACT.md) §2 / [ADR-0004](ADR/0004-capability-driven-shopee-adapter.md)；详见 [`P2_6_004_ACCEPTANCE.md`](P2_6_004_ACCEPTANCE.md)。基线 HEAD=`407e019`（33 commits）。**P2.6-004 全部为未提交工作树，待 Tech Lead 串行提交（哈希回填验收报告附录 A）。**

| 编号 | 任务 | Owner | 状态 | 交付物 | Commit |
|---|---|---|---|---|---|
| **P2.6-004-01** | 能力驱动 Shopee Adapter 实现（商品/订单/库存只读 Mock） | Platform | 已完成（Mock；真实 NOT VERIFIED）；**未提交** | `backend/app/adapters/platforms/shopee/**`（23 文件）、`backend/tests/test_shopee_adapter.py`（40 项）、文档（ADR-0004=Implemented(Mock)、契约§13、SHOPEE_INTEGRATION、MCP_TOOLS§11） | `af24ccb` |
| **P2.6-004-02** | 实现审查（独立 Reviewer 质量门） | Reviewer | **pass**（逐条契约§2 + ADR-0004 满足；仅 low 建议） | 审查结论 | 不适用 |
| **P2.6-004-03** | QA：Adapter Mock 全场景与全量回归 | QA | 已完成（**51 项全通过**；未删既有用例）；**未提交** | `qa/test_p2_6_004_shopee_adapter.py`、`QA_STRATEGY_PHASE2.md §11` | `52838b6` |
| **P2.6-004-ACCEPT** | P2.6-004 验收报告（CTO §六 8 项） | Docs | 已完成 | `P2_6_004_ACCEPTANCE.md`、本文件更新 | 随本报告提交 |

> 真实测试：`tests/test_shopee_adapter.py` **40 passed**；全量 backend **167 passed/3 skipped**；`qa/test_p2_6_004_shopee_adapter.py` **51 passed**；全量 qa **217 passed/2 skipped**。**真实 Shopee Open Platform（Mock，无 Partner Key/未联调）、真实限流 QPS/网络超时、真实 MySQL8/Redis/Celery = NOT VERIFIED。** 写能力保持 DISABLED，**不得进入 Phase 3。**

---

## 二之五、Phase 2.6-003 子任务状态表

> 依据 [`P2_6_003_004_CONTRACT.md`](P2_6_003_004_CONTRACT.md) §1/§3、[ADR-0003](ADR/0003-pii-dsr-approval-design.md)；详见 [`P2_6_003_ACCEPTANCE.md`](P2_6_003_ACCEPTANCE.md)。基线 HEAD=`407e019`（33 commits）。**P2.6-003 全部为未提交工作树，待 Tech Lead 串行提交（哈希回填验收报告附录 A）。**

| 编号 | 任务 | Owner | 状态 | 交付物 | Commit |
|---|---|---|---|---|---|
| **P2.6-003-01** | SEC-P2 PII 导出/删除 API + AUD-1 实现 | Backend | 已完成（SQLite 替身/真实测试；真实中间件 NOT VERIFIED）；**未提交** | `app/api/pii.py`、`services/pii_dsr_service.py`、`rate_limit.py`、`models/pii_dsr.py`、`repositories/pii_dsr.py`、alembic `0007`、`audit_grants.sql`、`tests/test_pii_dsr_api.py`、`docs/{API_SPEC,SECURITY,DATABASE}.md` | `02b3862` |
| **P2.6-003-02** | 实现审查 round1 | Reviewer | **needs_revision**（F1 high + F2/F3/F4 medium + F5/F6/F7 low） | 审查结论 | 不适用 |
| **P2.6-003-03** | 修复 round1（F1–F7） | Backend | 已完成（F1–F7 全修） | 同上文件内改动 | `02b3862` |
| **P2.6-003-04** | 复评 round2（F1–F7 验证） | Reviewer | **pass**（F1–F7 全部闭合） | 复评结论 | 不适用 |
| **P2.6-003-05** | QA：SP2-M01~M10 + F1~F6 与全量回归 | QA | 已完成（**47 项：46 passed+1 skip**；未删既有用例）；**未提交** | `qa/test_sec_p2_pii_api.py`、`QA_STRATEGY_PHASE2.md §10` | `52838b6` |
| **P2.6-003-ACCEPT** | P2.6-003 验收报告（CTO §六 8 项） | Docs | 已完成 | `P2_6_003_ACCEPTANCE.md`、本文件更新 | 随本报告提交 |

> 真实测试：`tests/test_pii_dsr_api.py` **26 passed**；`qa/test_sec_p2_pii_api.py` **46 passed/1 skipped**；全量 backend **167 passed/3 skipped**；全量 qa **217 passed/2 skipped**。**真实 MySQL8/Redis/Celery、AUD-1 DB GRANT 真实执行、0600 POSIX、F7 迁移真实执行 = NOT VERIFIED。** 90 天清理生产开关保持默认关闭，**不得进入 Phase 3。**

---

## 三、本轮 DAG
```
Wave1: P2-001(Platform) | P2-002(Backend)
Wave2: P2-003(Backend)←P2-002 ; P2-002-QA(QA)←P2-002
Wave3: P2-ACCEPT(Docs)←P2-001/002/002-QA/003
（P2-004/005/006：Sandbox 后阶段，本轮不派发）
```

## 四、本轮交付物映射（CTO §8）
- `P2_PLAN.md` ✅（已对齐专项任务书）
- `P2_TASKS.md` ✅（本文件）
- `docs/SHOPEE_TW_ACCESS_RESEARCH.md` → P2-001
- `docs/SHOPEE_TW_DATA_PROTECTION.md` → P2-002（+ QA 矩阵）
- `docs/P2_INFRA_CI.md` → P2-003
- `docs/P2_ACCEPTANCE.md` → P2-ACCEPT

## 五、变更日志
| 日期 | 变更 | 执行 |
|---|---|---|
| 2026-12-05 | 依 CTO《Shopee Taiwan 专项任务书》重排 P2 计划与任务（P2-001~006 + 本轮 001/002/003/002-QA/ACCEPT） | Lead + Docs |
| 2026-12-06 | 本轮研究/设计/CI 骨架任务收尾：P2-001/002/002-QA/003 置已完成、新增 P2-FIX-01（SEC-P1 修复）；P2-ACCEPT 完成；P2-004/005/006 维持未开始（后续/待凭证）；真实项标 NOT VERIFIED | Docs |
| 2026-12-06 | 新增 P2-FIX-02（修复 QA 测试漂移），qa 套件转全绿 93 passed；回填各任务 Commit：3126ff2/4c91856/56358d7/3952be7/d5815c5 | Lead |
| 2026-12-06 | 90 天合规官方依据回填（P2-001 §D：646→政策§10.6/§10.2）到 SHOPEE_TW_DATA_PROTECTION（CMP-1 由“缺原文”升级为“已定位官方引用，全文 doc32 待法务”） | Lead |
| 2026-12-06 | P2 收尾：新增 P2-FIX-03/04/05、P2-FINAL；P2-FIX-02 确认为 3952be7；发现 NEW-1（P2-FIX-05 清理门控致 qa 2 failed）；backend 53/3 | Docs |
| 2026-12-06 | 修复 NEW-1（P2-FIX-06，QA 门控 fixture + 默认禁用 no-op 用例）；**qa 94 passed 全绿**；逐任务提交 P2-FIX-03/04/05/06+FINAL：9135d26/4f0e6ba/4cda1bf/36707d9/940f611 | Lead |
| 2026-12-06 | 新增 Phase 2.5 任务状态表（P2.5-001~005/004-QA/ACCEPT）：P2.5-001 达成；P2.5-002 部分(Actions NV)；P2.5-003 部分(ISV NV)；P2.5-004/004-QA/005 仅设计未实现；P2.5-ACCEPT 完成。详见 P2_5_ACCEPTANCE.md | Docs |
| 2026-12-07 | 新增 Phase 2.6-002 子任务状态表（01~08 + ACCEPT）：01~07 已提交（f71a59f/64b554a/e9fa133/6e8a474/158a18c/589fde2/891c2a5）；08 QA 测试全绿但未提交；backend 101/3、qa 121、check_api_spec 17；真实 Shopee/MySQL/Redis/Celery = NOT VERIFIED | Docs |
| 2026-12-07 | 新增 Phase 2.6-004 子任务状态表（01 实现 / 02 审查 pass / 03 QA 51 项 + ACCEPT）：能力驱动 Shopee Adapter（商品/订单/库存只读 Mock）完成；backend 167/3、qa 217/2、adapter 40、qa adapter 51 全绿；真实 Shopee/MySQL/Redis/Celery = NOT VERIFIED；未进 Phase 3；Git 待 Tech Lead 串行提交回填 | Docs |
| 2026-12-07 | 新增 Phase 2.6-003 子任务状态表（01 实现 / 02 审查 round1 needs_revision→ 03 修复 F1–F7 → 04 复评 pass / 05 QA 47 项 + ACCEPT）：SEC-P2 PII 导出/删除 API + AUD-1 审计防篡改完成并经质量门闭合；tests/test_pii_dsr_api.py 26、qa/test_sec_p2_pii_api.py 46+1skip、backend 167/3、qa 217/2 全绿；真实 MySQL8/Redis/Celery、AUD-1 DB GRANT、0600、F7 迁移 = NOT VERIFIED；未进 Phase 3；Git 待 Tech Lead 串行提交回填 | Docs |
| 2026-12-07 | **P2.6-003/004 CTO 收口**：TASK-01 Git 核实（提交 af24ccb/02b3862/52838b6 均真实存在，工作树 clean）；TASK-02 N1 删除审计顺序修复（**a008bea**）；TASK-03/04/05 L1/L2/L3 修复（**fffd254**）；新增用例后 backend **180 passed/3 skipped**、qa **226 passed/2 skipped**；Python 3.12 本机不可用、真实 MySQL8/Redis/Celery/AUD-1 DB GRANT/0600 = **NOT VERIFIED**；未进 Phase 3。此前各 2.6-003/004 子任务"未提交/待回填"表述以本行为准（已提交：af24ccb/02b3862/52838b6 + 收口 a008bea/fffd254） | Lead |
