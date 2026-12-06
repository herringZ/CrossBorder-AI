# CrossBorder AI · P2 收尾最终验收报告（P2_FINAL_ACCEPTANCE）

> 任务：**P2-FINAL P2 收尾最终验收报告**　执行：**Docs Agent（docs）**
> 依据：CTO P2 收尾要求；[`P2_TASKS.md`](P2_TASKS.md)、[`P2_ACCEPTANCE.md`](P2_ACCEPTANCE.md)、[`P2_PLAN.md`](P2_PLAN.md)。规则：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。
> 口径：**达成 / 部分达成 / NOT VERIFIED**；**真实结果为准，不粉饰，未验证绝不计为通过**。

| 项 | 内容 |
|---|---|
| 阶段 | Phase 2 收尾（P2-FIX-02/03/04/05 + 本轮汇总结论） |
| 汇总日期 | 2026-12-06（Asia/Shanghai） |
| 代码状态 | **HEAD=`6f15e74`**（记录 qa green 93）；**P2-FIX-03/04/05 变更当前为未提交工作树** |
| 环境 | Windows / PowerShell；Python 3.12.13（`backend/.venv`） |
| 当日复跑 | backend **53 passed/3 skipped**；`pytest qa` **94 passed（NEW-1 已由 P2-FIX-06 修复，见附录A）**；指定用例 `test_default_read_masked_true` **1 passed**；known_gap 测试引用 **0**；validate_workflow **OK(steps=17)** |

---

## 一、验收结论摘要

**结论（更新，P2-FIX-06 后）：P2 收尾交付物齐备；P2-FIX-02 已修复；NEW-1 已由 P2-FIX-06 修复，`pytest qa` = 94 passed、`backend` = 53 passed/3 skipped，QA 全绿。收尾在「代码/设计/CI 骨架」层达成；合规与真实链路项（CMP-1/CMP-2/VER-1/Actions 实跑/SEC-P2）仍为 NOT VERIFIED / 未实现，详见附录A。**

- **已达成**：P2-FIX-02（QA 测试漂移修复，commit `3952be7`）、P2-FIX-03（CI 骨架完善+静态校验）、P2-FIX-04（资格 7 问进一步核实+咨询邮件草稿）、P2-FIX-05（安全设计补强：PII 导出/删除权限设计、shop_type 模型设计、PII 清理生产禁用开关）。
- **NOT VERIFIED（如实）**：CMP-1（90 天原文/法务）、CMP-2（跨境/本地化）、VER-1（真实 MySQL8/Beat）、Actions 实跑、SEC-P2（仅设计未实现）。
- **新发现（收尾拦截项 NEW-1）**：P2-FIX-05 给 `run_cleanup` 增加生产禁用门控（默认禁用）后，QA 的 `test_retention_deidentify_old_vs_fresh` / `test_retention_purge_mode` 未设置开关 → cleanup no-op → **2 个用例失败**。须由 QA 修正用例（设 `PII_CLEANUP_ENABLED=true`/`PII_LEGAL_ACK`）后方可称 qa 全绿。**本报告不将其计为通过。**

---

## 二、① 逐项任务状态与证据（P2-FIX-02/03/04/05）

| 任务 | 名称 | 归属 | 状态 | 判定 | 证据（路径 / commit） |
|---|---|---|---|---|---|
| **P2-FIX-02** | 修复 QA 测试漂移：PII 默认脱敏断言更新 | QA | 已完成 | **达成** | `qa/test_phase2_pii_security.py`、`docs/QA_STRATEGY_PHASE2.md`；commit `3952be7` |
| **P2-FIX-03** | GitHub Actions 真实验证（检查完善 + 无远端列条件） | Backend | 已完成（Actions 实跑 NOT VERIFIED） | **部分达成** | `.github/workflows/infra-integration.yml`、[`docs/P2_CI_ACTIVATION.md`](P2_CI_ACTIVATION.md)；未提交 |
| **P2-FIX-04** | Shopee 台湾开发者资格进一步核实（7 问 + 咨询邮件） | Platform | 已完成 | **达成（研究/文档）** | [`docs/SHOPEE_TW_DEVELOPER_ELIGIBILITY.md`](SHOPEE_TW_DEVELOPER_ELIGIBILITY.md)；未提交 |
| **P2-FIX-05** | 安全设计补强（PII 导出/删除权限 + shop_type 模型 + 生产禁用开关） | Backend | 已完成（设计/开关实现；SEC-P2 仅设计） | **达成（设计）**；**引入 NEW-1** | [`docs/P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md)、[`docs/SHOPEE_TW_DATA_MODEL.md`](SHOPEE_TW_DATA_MODEL.md)、`backend/app/services/pii_service.py`、`backend/app/core/config.py`、`backend/tests/test_pii_compliance.py`；未提交 |

> 关联本轮已完成（见 [`P2_ACCEPTANCE.md`](P2_ACCEPTANCE.md)）：P2-001（研究）、P2-002（PII 实现+单测）、P2-002-QA（矩阵+复核）、P2-003（CI 骨架）、P2-FIX-01（SEC-P1 默认脱敏）、P2-ACCEPT（本轮验收）。

---

## 三、② P2-FIX-02 修复确认

**已在 commit `3952be7`（"P2-002-QA + P2-FIX-02: data protection QA matrix + test drift fix"）修复，逐一核实：**

| 项 | 结果（当日核实） |
|---|---|
| 删除 known_gap 用例 | ✅ `test_default_read_masked_flag_is_false_known_gap` 已移除；`known_gap` 在**测试代码中引用 0**（仅历史 `P2_ACCEPTANCE.md` 有记录性提及，属历史记录，非测试代码） |
| 新增 `test_default_read_masked_true` | ✅ 存在；断言默认 `masked=True` 且默认读取为掩码；**当日实测 1 passed** |
| 更新 `QA_STRATEGY_PHASE2` | ✅ §0/M3/§1.1/§4.2(P3) 已更新为「已修复(P2-FIX-01)：默认 masked=True」，M3 转 ✅ |
| P2-FIX-02 提交时点真实结果 | ✅（commit `3952be7`/HEAD `6f15e74`）：`qa` **93 passed**、`backend` **50 passed/3 skipped** |

> **注（关键、据实）**：上述"qa 93 passed / backend 50"为 **P2-FIX-02 提交时点**的真实结果。**当前未提交工作树**（含 P2-FIX-05 生产门控）下已变为 `backend 53/3`、`qa 2 failed/91 passed`（见 §七/§十 NEW-1）。本报告不将当前状态记为 93 passed。

---

## 四、③ P2-FIX-03 CI 状态

来源：[`P2_CI_ACTIVATION.md`](P2_CI_ACTIVATION.md)、`.github/workflows/infra-integration.yml`。

- **workflow 已完善 + 静态校验通过**：`jobs.infra.timeout-minutes: 30`；新增 **Preflight - required secrets present**（三密钥任一为空即 `::error::` 并 `exit 1`）；`python scripts/ci/validate_workflow.py` → **OK**（YAML 可解析；`services=['mysql','redis']`；**steps=17**；覆盖 alembic(real mysql)/health/redis-cli/celery/encryption/dedup/tenant/fail-closed；3 secret 引用）。
- **Actions 实跑 = NOT VERIFIED**：本机 `git remote -v` **为空（无 GitHub 远端）**，无 runner；`actionlint` 本机未安装。
- **负责人需提供条件**：① GitHub 仓库/远端（`origin`）② push 权限 + Actions 启用 ③ 目标分支 `main`/`develop` ④ 3 个 Secrets（`CI_CREDENTIAL_ENCRYPTION_KEY`/`CI_LICENSE_CODE_PEPPER`/`CI_AUTH_JWT_SECRET`）。
- **激活步骤**：`git remote add origin …` → `git push -u origin main` → `gh secret set …`×3 → `gh workflow run infra-integration.yml --ref main` → `gh run watch/view --log`。
- **Run URL / 日志占位**：`https://github.com/<OWNER>/<REPO>/actions/runs/<RUN_ID>` 与 `<gh run view <RUN_ID> --log>`，**待远端就绪后回填**，本轮不视为通过。

---

## 五、④ 资格进一步核实结论 + 英文咨询邮件草稿

来源：[`SHOPEE_TW_DEVELOPER_ELIGIBILITY.md`](SHOPEE_TW_DEVELOPER_ELIGIBILITY.md)（188 行；标注区分【官方原文】/【官方文档直接结论】/【基于原文推断】/【UNVERIFIED】）。文档更新时间基线（UTC）：doc12=2026-09-10、doc14=2025-04-24、doc20=2026-07-23、doc644=2025-09-16、doc718=2026-12-02、**doc732 TW Audit=2026-05-12**、**doc646 TW Screening=2026-10-13**。

| # | 问题 | 结论标签 |
|---|---|---|
| 1 | 中国大陆注册公司能否申请 TW 开发者账号 | **UNVERIFIED**（官方无按注册地明文准入/禁止；适用 ISV/CB-CN 通用 + TW 审核） |
| 2 | 自研自用能否申请 Registered Business | **官方文档直接结论：可以（限自营店）**；服务他店须转 ISV（CrossBorder AI 面向外部卖家 → 走 ISV+ERP） |
| 3 | New Developer Audit 是否适用本主体 | 官方原文覆盖"所有欲申请台湾市场之新开发者申请者"；**我司主体适用性=UNVERIFIED** |
| 4 | 台湾本地云 + ISO27001 | **官方原文：是**——须 ISO27001 认证的国际云 + 主机资料**存储地在台湾**（非限定本地厂商） |
| 5 | 是否须先接入台湾本地电商平台 | **官方原文：是**（须先与其他台湾电商平台串接；ISV 另要求大型合规平台） |
| 6 | 是否需 Account Manager | **条件性**：CB-CN 明确"申请前须通知 AM"；其余 UNVERIFIED |
| 7 | 本土店 vs 跨境店是否不同 App/授权 | **官方 FAQ：一个 App 可授权不同市场店铺**；API 类型不同（本地 Shop API、跨境可能 Merchant API；v2 无 OAuth scope） |

- **英文咨询邮件草稿**：见 `SHOPEE_TW_DEVELOPER_ELIGIBILITY.md §4`（`Subject: Clarification Request`），覆盖仍未确认项：**大陆主体准入、审计对我司主体适用性、部分 AM 要求、资料在地化细节**。
- **判定：资格进一步核实「达成」（研究/文档层面，标签化、含原文与更新时间）；关键准入项仍 UNVERIFIED，须官方书面确认。**

---

## 六、⑤ 安全设计（P2-FIX-05）

**(a) PII 导出/删除 API 权限设计（SEC-P2，仅设计未实现）** — [`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md)：
- 角色：仅 **owner/admin** 可发起，operator/viewer 403；**租户隔离**（TenantScopedRepository 强制 org，跨租户 403/404）。
- **职责分离（maker-checker）**：申请人 ≠ 审批人；**二次确认** `confirm=true`+`reason` 必填+step-up 认证；删除额外要求订单号后缀确认；幂等键+按 org/user 限流。
- **审批流**：`ApprovalService.create` → `approve/reject` → `ApprovalGuard.ensure_approved` → `PiiService` 执行；**审计事件** `pii.export_requested/delete_requested/export_executed/delete_executed/access_denied`（detail 不含明文，写入失败 fail-closed）。

**(b) shop_type 数据模型设计（仅设计，不含商品/订单同步）** — [`SHOPEE_TW_DATA_MODEL.md`](SHOPEE_TW_DATA_MODEL.md)：
- `ShopType(local/cross_border)`；`stores.shop_type`（NOT NULL default local、索引、变更需审批）。
- `Capability` 注册表 `SHOP_TYPE_CAPABILITIES` + `capabilities_for()`（避免散落 if）；Store↔PlatformAccount 一致性由 `store.shop_type` 派生校验。
- Alembic `0006_shop_type` **草案（未应用）**。

**(c) PII 清理生产禁用开关（已实现+测试）** — `backend/app/services/pii_service.py`、`app/core/config.py`：
- 默认 **禁用**：`PII_CLEANUP_ENABLED`(默认 False) + `PII_LEGAL_ACK`（法务确认）**齐备才执行**；缺失时 **no-op**、返回 `skipped=True`、写 `pii.cleanup_skipped` 审计 + WARN 日志。**未取得法务确认时不启用自动清理**（生产安全门）。
- backend `test_pii_compliance.py` 新增 3 项开关用例（默认禁用 no-op / 缺 ack / 生产缺 ack），backend 现 **53 passed/3 skipped**。

---

## 七、⑥ NOT VERIFIED 与 Blocker（分级）

| ID | 项 | 等级 | 状态/要求 |
|---|---|---|---|
| **CMP-1** | 90 天规则官方原文/适用范围 + 法务确认 | **Blocker（合规）** | **NOT VERIFIED**；须 Platform/CTO 回填原文+条款号、法务书面确认；确认前不得对真实 PII 开启生产自动清理 |
| **CMP-2** | 跨境数据传输/数据本地化/同意记录 | **Blocker（合规）** | 待法务/DPO 意见 |
| **VER-1** | 真实 MySQL8 落库/加密 at-rest、Celery Beat 真实触发 | High（验证缺口） | **NOT VERIFIED**（本机无 Docker/Redis/Worker） |
| **Actions 实跑** | GitHub Actions 真实运行 | High（验证缺口） | **NOT VERIFIED**（无远端/runner） |
| **SEC-P2** | PII 导出/删除 API 角色级授权+审批 | High | **仅设计未实现**（`P2_SECURITY_REVIEW.md`） |
| **NEW-1** | QA 清理用例未适配 P2-FIX-05 生产门控 | **High（收尾拦截）** | `pytest qa` 现 **2 failed/91 passed**：`test_retention_deidentify_old_vs_fresh`、`test_retention_purge_mode` 未设 `PII_CLEANUP_ENABLED/PII_LEGAL_ACK` → run_cleanup no-op；**须 QA 修用例后方可称收尾完成** |
| 其他 | SEC-P3 标签内容级禁存、SEC-P4 加密轮换旧钥、OPS-1 清理告警、MODEL-1 shop_type 未落地、LOW-1/2 | Medium/Low | 见 [`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md) §5 |

> **发布判定：P2 收尾「部分达成」。** 研究/设计/CI 骨架交付齐备，P2-FIX-02 修复确认；但 **NEW-1（qa 2 failed）须修复**，**CMP-1/CMP-2/VER-1/Actions/SEC-P2 仍未验证/未实现**，不得对外称"P2 全绿/已上线"。

---

## 八、⑦ 需 CTO 决策与第三阶段前置

**需 CTO 决策/提供：**
- D1 确认台湾开发者**资格结论与申请主体**（尤其大陆主体可否；ISV vs 自营）。
- D2 提供 **Test/Live Partner ID+Key、Sandbox 账号与授权店铺、回调域名、App 权限清单、PII 审批、静态 IP**（安全渠道交后端）。
- D3 提供 **GitHub 仓库/远端 + push 权限 + 3 Secrets** 以实跑 P2-FIX-03 CI。
- D4 提供 **Docker+虚拟化验证机/CI** 以复验 VER-1。
- D5 **法务/DPO** 对 90 天 PII 策略书面确认并回填官方原文（CMP-1/CMP-2）。
- D6 是否批准进入**第三阶段（Sandbox 真实联调）**及 P2-004/005/006 排期。
- D7 **SEC-P2**（导出/删除 API+审批）是否纳入下一轮实现。
- D8 **NEW-1 修用例**由 QA 跟进（或由 P2-FIX-05 提供统一测试 env helper），修后 `pytest qa` 须回 93 passed。

**第三阶段前置清单（Sandbox 真实联调前）：**
1. 资格确认（D1）；2. 凭证/回调/权限（D2）；3. CI 远端就绪（D3）；4. 验证机/CI 就绪（D4）；5. 法务确认 90 天（D5）；6. **NEW-1 修复使 qa 全绿**；7. 真实环境就绪后按 P2_PLAN §1 第三阶段执行，**禁止以 Mock 代替真实平台验收**。

---

## 九、⑧ P2-004 / P2-005 / P2-006 后续规划状态（未开始）

| 任务 | 名称 | 状态 | 说明 |
|---|---|---|---|
| **P2-004** | Shopee 双店铺 Adapter（接口设计→开发） | **未开始**（待凭证） | `backend/app/adapters/platforms/shopee/**`，共享接口+capabilities，先设计后开发 |
| **P2-005** | Token 生命周期管理 | **未开始**（待凭证） | Celery Beat 刷新、锁、状态、迁移；复用 P1 crypto + platform/refresh |
| **P2-006** | MCP 只读业务工具 | **未开始**（待凭证） | 只读工具经 Cloud API、不直连 DB、不返 Token、PII 默认脱敏 |

> **不得自行进入 Sandbox 业务开发**；须待 CTO 确认资格并提供凭证后，按 P2_PLAN 第三/四/五阶段推进。

---

## 十、本轮真实测试现状（当日复跑，逐条如实）

| 命令 | 结果 | 说明 |
|---|---|---|
| `cd backend && pytest`（py3.12） | **53 passed, 3 skipped** | 3 skipped=真实中间件集成用例；53=50+P2-FIX-05 新增 3 开关用例 |
| `pytest qa/test_phase2_pii_security.py::test_default_read_masked_true` | **1 passed** | P2-FIX-02 新增用例通过 |
| `grep known_gap`（测试代码） | **0 命中** | P2-FIX-02 已删旧用例 |
| **`pytest qa -q`** | **2 failed, 91 passed** | 失败=`test_retention_deidentify_old_vs_fresh`(processed 0≠1)、`test_retention_purge_mode`(status ACTIVE≠PURGED)——**P2-FIX-05 清理生产门控默认禁用，QA 用例未设开关（NEW-1）** |
| `python scripts/ci/validate_workflow.py` | **OK**（steps=17） | CI 骨架静态校验 |
| `docker compose config`（三密钥 / 缺密钥） | **exit 0 / exit 1** | fail-fast 生效 |
| `git remote -v` | **空** | Actions 实跑 NOT VERIFIED |

> **诚实声明**：当前 `pytest qa` **非全绿（2 failed）**，系 P2-FIX-05 与 QA 用例的跨归属漂移，非 P2-FIX-02 复发；本报告**不将其计为通过**，列为收尾拦截项 NEW-1。

---

## 十一、证据索引

| 文档/路径 | 说明 |
|---|---|
| [`SHOPEE_TW_DEVELOPER_ELIGIBILITY.md`](SHOPEE_TW_DEVELOPER_ELIGIBILITY.md) | 资格 7 问核实 + 条款原文 + 咨询邮件草稿 |
| [`P2_CI_ACTIVATION.md`](P2_CI_ACTIVATION.md)、`.github/workflows/infra-integration.yml` | CI 激活条件/步骤/断言 + workflow |
| [`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md) | PII 导出/删除权限设计（SEC-P2） |
| [`SHOPEE_TW_DATA_MODEL.md`](SHOPEE_TW_DATA_MODEL.md) | shop_type 模型设计 |
| `backend/app/services/pii_service.py`、`app/core/config.py`、`backend/tests/test_pii_compliance.py` | PII 清理生产禁用开关 |
| [`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md)、`qa/test_phase2_pii_security.py` | QA 矩阵/P2-FIX-02 修复 |
| [`P2_ACCEPTANCE.md`](P2_ACCEPTANCE.md)、[`P2_TASKS.md`](P2_TASKS.md) | 本轮验收/任务状态 |
| git | HEAD `6f15e74`；P2-FIX-02 `3952be7`；P2-FIX-03/04/05 未提交 |
| **P2_FINAL_ACCEPTANCE.md（本文件）** | P2 收尾最终验收归档 |

---

---

## 附录 A · 收尾状态更新（2026-12-06，P2-FIX-06 后 · 权威）
> 本附录覆盖正文中所有“2 failed / 91 passed”等阶段性表述，**以本附录为准**。

- **NEW-1 已修复**：P2-FIX-06（qa，t33）为两个 retention 用例加 `cleanup_gate_on` fixture（`PII_CLEANUP_ENABLED=true` + `PII_LEGAL_ACK` 非空），并新增 `test_cleanup_disabled_by_default_is_noop`（默认禁用→no-op、不删数据、写 `pii.cleanup_skipped` 审计）以保留安全语义；**安全测试只增不减**（phase2 12→13）。
- **当前真实结果**：`pytest qa` → **94 passed**；`pytest backend` → **53 passed, 3 skipped**；目标 3 用例 → 3 passed。
- **发布判定（更新）**：QA 全绿；P2 收尾在“代码/设计/CI 骨架”层达成。仍为 **NOT VERIFIED / 未实现**：CMP-1（90 天政策全文 doc32 + 法务）、CMP-2（跨境传输/本地化/同意）、VER-1（真实 MySQL8/at-rest/Celery Beat）、P2-FIX-03 Actions 实跑（无 GitHub 远端）、SEC-P2（仅设计）。**不得对外称已上线；进入第三阶段前须 CTO 决策 D1–D8 并取得凭证。**
- Git：本轮 P2-FIX-03/04/05/06 + FINAL + 本报告更新逐任务提交（见 `P2_TASKS.md` 的 Commit 列）。

---

## 附录 B · Phase 2.5 引用（2026-12-06）

> Phase 2.5（Shopee ISV 资格确认 / GitHub Actions 真实运行准备 / SEC-P2 安全实现准备 / Shopee Adapter 契约设计）的验收见 [`P2_5_ACCEPTANCE.md`](P2_5_ACCEPTANCE.md)；任务状态见 [`P2_TASKS.md`](P2_TASKS.md)「二之二、Phase 2.5 任务状态表」。

- 基线：HEAD=`342a5a8`（13 commits）；`pytest qa`=**94 passed**、`pytest backend`=**53 passed/3 skipped**。
- 判定：P2.5-001 **达成**；P2.5-002 **部分（Actions 实跑 NOT VERIFIED，无 GitHub 远端）**；P2.5-003 **部分（ISV 商业化资格 NOT VERIFIED）**；P2.5-004 / P2.5-004-QA / P2.5-005 **仅设计、NOT IMPLEMENTED**（待 CTO 审核后实现）。
- 约束：**不得自行宣布进入 Phase 3**；真实环境/凭证项待 CTO 决策与提供。

_（本报告为 P2 收尾归档：研究/设计/CI 骨架/修复交付齐备；QA 已全绿；合规与真实链路项如实标 NOT VERIFIED，未验证不计通过，最终由 CTO 决策是否推进第三阶段。）_
