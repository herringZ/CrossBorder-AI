# CrossBorder AI · Phase 2（Shopee 台湾专项）任务清单（P2_TASKS）

> 依据：[`P2_PLAN.md`](P2_PLAN.md)、CTO《Shopee Taiwan 专项任务书》。规则：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。
> 本轮（CTO §6 第一/二阶段）：研究核实 + 方案设计 + 文件变更计划 + CI 骨架；**不做完整业务开发**。完成后 STOP 等 CTO 审查。
> 维护：Docs（状态表）+ Tech Lead（Commit 列）。

## 一、状态说明
`未开始` / `进行中` / `已完成` / `阻塞` / `失败` / `NOT VERIFIED`（已交付但环境未能验证）/ `待凭证`（需 CTO/产品提供后方可推进）。

## 二、任务状态表

| 编号 | 任务 | Owner | 依赖 | 状态 | 交付物 | 验证(真实) | Commit |
|---|---|---|---|---|---|---|---|
| **P2-001** | Shopee TW 官方资格和接口核实 | Platform | — | 已完成 | `docs/SHOPEE_TW_ACCESS_RESEARCH.md` | 官方文档核实；不确定性=UNVERIFIED（48 处） | `3126ff2` |
| **P2-002** | TW 个人资料安全与数据合规（方案+迁移+清理设计+安全测试） | Backend | — | 已完成 | `docs/SHOPEE_TW_DATA_PROTECTION.md`、迁移 0005、`pii_service`、合成单测 | 合成单测 11 通过（pii）；真实 PII/真实清洗=NOT VERIFIED | `4c91856` |
| **P2-002-QA** | TW 数据保护安全测试矩阵与合规复核 | QA | P2-002 | 已完成 | `docs/QA_STRATEGY_PHASE2.md`、`qa/test_phase2_pii_security.py` | 矩阵+复核完成；**qa 套件 93 passed（P2-FIX-02 后全绿）** | `3952be7` |
| **P2-003** | 真实基础设施 CI 验证（骨架） | Backend | P2-002 | 已完成 | `.github/workflows/infra-integration.yml`、`docs/P2_INFRA_CI.md`、`scripts/ci/**` | 工作流静态校验 OK（steps=16）；Actions 实跑=NOT VERIFIED | `56358d7` |
| **P2-FIX-01** | 修复 SEC-P1：PII 默认脱敏（masked=True） | Backend | P2-002 | 已完成 | `backend/app/services/pii_service.py`、`backend/tests/test_pii_compliance.py` | pii 11 passed；backend 50 passed/3 skipped | `4c91856` |
| **P2-FIX-02** | 修复 QA 测试漂移：PII 默认脱敏断言更新 | QA | P2-FIX-01 | 已完成 | `qa/test_phase2_pii_security.py`、`docs/QA_STRATEGY_PHASE2.md` | qa 93 passed；backend 50/3 | `3952be7` |
| **P2-ACCEPT** | 本轮（研究/设计/CI 骨架）验收汇总 | Docs | P2-001/002/002-QA/003/FIX-01 | 已完成 | `docs/P2_ACCEPTANCE.md`、本文件更新 | 对照 CTO 交付物 §八 | `d5815c5` |
| P2-004 | Shopee 双店铺 Adapter（接口设计→开发） | Platform+Backend | P2-001、P2-002 | 未开始（后续/待凭证） | 接口设计、`backend/app/adapters/platforms/shopee/**` | 待 Sandbox | — |
| P2-005 | Token 生命周期管理 | Backend | P2-004 | 未开始（后续/待凭证） | Celery Beat 刷新、锁、状态、迁移 | 真实 Redis/Worker 待 CI | — |
| P2-006 | MCP 只读业务工具 | DSH | P2-004、P2-002 | 未开始（后续/待凭证） | `mcp/**`、工具清单 | 真实数据待联调 | — |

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
