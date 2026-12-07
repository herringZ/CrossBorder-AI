# CrossBorder AI · P2.6-003 验收汇总（P2_6_003_ACCEPTANCE）

> 任务：**P2.6-003 SEC-P2（PII 导出/删除 API） + AUD-1（审计防篡改）验收报告（Docs，CTO §六 8 项）**　执行：**Docs Agent（docs）**
> 依据：CTO《P2.6-003 + P2.6-004 实施授权》；冻结契约 [`P2_6_003_004_CONTRACT.md`](P2_6_003_004_CONTRACT.md) §1/§3；[ADR-0003](ADR/0003-pii-dsr-approval-design.md)、[`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md)、[`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md) §10。规则：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。
> 判定口径：**达成 / 部分 / NOT VERIFIED**；不粉饰、不把未验证写通过、**不把 Mock/SQLite 替身当真实中间件通过**。

| 项 | 内容 |
| --- | --- |
| 阶段 | P2.6-003（SEC-P2：PII 导出/删除受控 API + maker-checker + 审计 fail-closed + 一次性受控下载） + AUD-1（审计防篡改 DB 权限） |
| 汇总日期 | 2026-12-07（Asia/Shanghai） |
| 基线 | 冻结契约基线 `bcb306f`（P2.6-002 收口）；当前 HEAD = **`407e019`（33 commits，P2.6-002-ACCEPT）** |
| 当前工作树 | **非 clean**：P2.6-003/004 全部为**未提交工作树变更**，待 **Tech Lead 串行提交**（见附录 A） |
| 环境 | Windows / PowerShell；Python **3.13.16**（`backend/.venv`） |
| 当日复跑（本报告作者 docs 于当前工作树真实执行） | `pytest tests/test_pii_dsr_api.py` **26 passed**；`pytest qa/test_sec_p2_pii_api.py` **46 passed / 1 skipped**；`pytest`（全量 backend）**167 passed / 3 skipped**；`pytest qa`（全量 QA）**217 passed / 2 skipped** |

---

## 一、结论摘要

**结论：P2.6-003 SEC-P2 PII 导出/删除 API + AUD-1 审计防篡改实现完成；独立审查 round1=needs_revision（F1 high + F2/F3/F4 medium + F5/F6/F7 low）→ 修复 F1–F7 → round2 复评 pass；QA（SP2-M01~M10 + F1~F6）全绿；全量 Backend + QA 回归全绿。整体在「复用既有审批/审计/租户引擎 + SQLite 替身 + 真实测试」层达成。**

- **达成**：7 个受控端点（export-requests / confirm / download、deletion-requests / confirm）；`pii_dsr_requests` 表 + Alembic `0007`；maker-checker（申请人==审批人 403 + 写 `pii.access_denied`）；幂等 (org,idempotency_key)；一次性 confirm/download token（仅存 hash，≤15min，重新鉴权+一次性失效）；审计 **fail-closed**（写审计失败→503 `audit_failed`，绝不先执行后补）；导出受限目录 0700 / 文件 0600 + 惰性清理；限流按 (org,user) 429；**AUD-1** `audit_grants.sql`（运行账号对 `audit_logs` 仅 SELECT/INSERT、无库级 UPDATE/DELETE、迁移/运行账号分离、含「DBA 仍可篡改」准确表述）。
- **NOT VERIFIED**：**真实 MySQL8 / Redis / Celery**（DSR/审计/下载以内存 SQLite 替身；限流用进程内 InMemory）；**AUD-1 真实 MySQL 8 GRANT 执行与 `UPDATE/DELETE audit_logs` 被拒**（仅脚本语义 + 单测静态断言）；**导出 0600 在 Windows 非强制**（POSIX-only 用例 skip）；**F7 迁移 NOT NULL 真实执行**（SQLite 不校验 DB 约束语义）。
- **诚实披露**：P2.6-003 全部交付（`backend/app/api/pii.py`、`pii_dsr_service.py`、`rate_limit.py`、模型/仓库/迁移/审计脚本 + 测试 + 相关文档）**尚未提交**，HEAD 仍为 `407e019`；待 Tech Lead 串行提交后回填 Git Commit 哈希（附录 A）。

---

## 二、逐子任务（CTO §六 8 项）

### P2.6-003-01 · SEC-P2 PII 导出/删除 API + AUD-1 实现（Backend）

1. **编号**：P2.6-003-01
2. **修改文件**（新建）：`backend/app/api/pii.py`、`backend/app/services/pii_dsr_service.py`、`backend/app/services/rate_limit.py`、`backend/app/models/pii_dsr.py`、`backend/app/repositories/pii_dsr.py`、`backend/alembic/versions/0007_pii_dsr_requests.py`、`backend/alembic/audit_grants.sql`、`backend/tests/test_pii_dsr_api.py`；（修改）：`backend/app/main.py`（注册 `pii_router`）、`backend/app/models/__init__.py`、`backend/app/models/enums.py`（`DsrAction`/`DsrStatus`）、`backend/app/api/exception_handlers.py`（429 `rate_limited` / 503 `audit_failed`）、`backend/app/core/config.py`（`pii_dsr_*` 4 项）、`backend/app/security/errors.py`、`.env.example`、`docs/API_SPEC.md`、`docs/SECURITY.md`、`docs/DATABASE.md`
3. **Git Commit**：**待 Tech Lead 串行提交（见附录 A）**；当前 HEAD=`407e019`，本实现全部为**未提交工作树**
4. **执行命令**：`cd backend ; .\.venv\Scripts\python.exe -m pytest tests/test_pii_dsr_api.py`；`cd backend ; .\.venv\Scripts\python.exe -m pytest`
5. **测试输出**：`tests/test_pii_dsr_api.py` → **26 passed in 2.43s**；全量 backend → **167 passed, 3 skipped in 5.50s**（3 skipped=真实中间件集成）。实现时点（--ignore adapter）为 `121 passed/3 skipped`，其后并入 004 adapter 40 项，全量最终态 `167/3`。
6. **失败/遗留**：无测试失败（实现阶段）。初版经独立审查被判 needs_revision（见 -02），F1–F7 见 -03 修复。**真实 MySQL8/Redis/Celery = NOT VERIFIED**；**AUD-1 DB GRANT 真实执行 = NOT VERIFIED**（仅脚本 + 静态断言）。90 天清理生产开关保持默认关闭未改。
7. **判定**：**达成（SQLite 替身 / 真实测试；真实中间件 NOT VERIFIED）**，经 -02~-04 质量门闭合
8. **需否 CTO**：否（真实中间件/DB 权限执行需环境，见 §六）

### P2.6-003-02 · 实现审查 round1（独立 Reviewer 质量门）

1. **编号**：P2.6-003-02
2. **修改文件**：无（只读审查）
3. **Git Commit**：不适用（审查门）
4. **执行命令**：逐条核对冻结契约 §1/§3 + ADR-0003；查阅实现与单测
5. **测试输出**：结论 **needs_revision**（实现整体扎实、复用正确；1 项安全红线 high + 若干加固项）
6. **失败/遗留（审查发现 F1–F7）**：
   - **F1（high，安全红线）**：AUD-1 `GRANT` 脚本在 MySQL 8 语义下**无法真正禁止运行账号对 `audit_logs` 的 UPDATE/DELETE**——库级 `GRANT` 覆盖表级 `REVOKE`，且该 `REVOKE` 可能直接报错中止脚本 → 「通过 DB GRANT 禁止 UPDATE/DELETE」实质未达成；原单测仅断言子串存在，无法发现。
   - **F2（medium）**：导出 PII 明文落临时目录但**无过期清理 / 权限收紧**。
   - **F3（medium）**：fail-closed 的 `*_executed` 审计在**执行之后**写（应「先审计成功再执行」）。
   - **F4（medium）**：状态机——审批通过后 `GET` 未如实显示 `approved`。
   - **F5（low）**：`confirm_token` 未绑定发起人/org/action/order。
   - **F6（low）**：无任何限流。
   - **F7（low）**：迁移 `reason`/`requested_by_user_id` 未设 `NOT NULL`。
7. **判定**：**needs_revision**（F1 为安全红线，必须修复；F2–F7 加固）
8. **需否 CTO**：否（进入修复）

### P2.6-003-03 · 修复 round1（F1–F7）（Backend）

1. **编号**：P2.6-003-03
2. **修改文件**：`backend/alembic/audit_grants.sql`（F1 重写）、`backend/app/services/pii_dsr_service.py`（F2/F3/F4/F5）、`backend/app/services/rate_limit.py`（F6 新增）、`backend/app/api/exception_handlers.py`（429）、`backend/app/core/config.py`（限流/导出/下载参数）、`backend/alembic/versions/0007_pii_dsr_requests.py` + `backend/app/models/pii_dsr.py`（F7 NOT NULL）、`backend/tests/test_pii_dsr_api.py`（F1 语义断言等）、同步 `docs/API_SPEC.md`、`docs/SECURITY.md`、`docs/DATABASE.md`
3. **Git Commit**：**待 Tech Lead 串行提交（见附录 A）**
4. **执行命令**：`cd backend ; .\.venv\Scripts\python.exe -m pytest`；`pytest qa`
5. **测试输出**：全量 backend → **167 passed, 3 skipped**（含 adapter 40 + PII DSR，全绿）；全量 qa → **217 passed, 2 skipped**
6. **失败/遗留（修复内容）**：
   - **F1** `audit_grants.sql`：删除任何库级 `crossborder.*` 授权；**逐表最小 DML**；`audit_logs` 仅 `GRANT SELECT, INSERT`（无 UPDATE/DELETE）；先 `REVOKE ALL` 清历史宽权限；迁移/运行账号分离；含「DBA 仍可篡改」准确表述；逐表覆盖全部 16 张表。单测改**语义断言**（正则校验无库级 UPDATE/DELETE、audit_logs 行仅 SELECT/INSERT）。
   - **F2** 导出受限落盘：默认 `<temp>/crossborder_pii_dsr`，目录 0700、文件 `os.open(..., 0o600)`；`_lazy_cleanup` 按 `download_expires_at`/失败态惰性删除；所有失败路径删文件。
   - **F3** 审计顺序：写文件后立即成功审计 `export_executed`，失败→删文件+回滚+503（无孤儿）；删除路径成功审计先于 purge；`confirm` 单独捕获 `AuditFailedError`（不被 400 吞）。
   - **F4** 状态机：`_reconcile_status` 依 approval 将 `pending→approved`（GET 显示 approved）；`confirm` `pending→approved→executing→completed`；终态不可变。
   - **F5** `confirm_token` 绑定 `requested_by_user_id`+org（+action/order），他人使用→403。
   - **F6** 限流 `app/services/rate_limit.py`（按 (org,user) 固定窗口，默认进程内，超阈 429 `rate_limited`，故障 fail-open）+ 429 handler。
   - **F7** 模型 + 迁移 `0007`：`reason`、`requested_by_user_id` 改 `NOT NULL`。
   - 真实中间件/DB 权限相关 **NOT VERIFIED**（见 §五）。
7. **判定**：**达成（F1–F7 已修复并由 -04 复评确认）**
8. **需否 CTO**：否

### P2.6-003-04 · 复评 round2（F1–F7 修复验证，Reviewer 质量门）

1. **编号**：P2.6-003-04
2. **修改文件**：无（只读复评）
3. **Git Commit**：不适用（审查门）
4. **执行命令**：逐条验证 F1–F7 修复；核对 `audit_grants.sql` 语义、导出落盘/清理、审计顺序、状态机、token 绑定、限流、迁移列
5. **测试输出**：结论 **pass**；F1–F7 全部彻底修复并经验证
6. **失败/遗留**：无阻断项。**真实 MySQL8/Redis/0600** 为 NOT VERIFIED（如实标注，不据此判失败）；仅极少量非阻断 nit（N1/N2，见 §七）
7. **判定**：**pass**（F1 high 红线闭合，F2–F7 全部闭合；未新增明文/安全/越界问题；未进 Phase 3；未改 adapters/qa/platform；未删既有测试）
8. **需否 CTO**：否

### P2.6-003-05 · QA：SP2-M01~M10 测试与全量回归（QA）

1. **编号**：P2.6-003-05
2. **修改文件**：`qa/test_sec_p2_pii_api.py`（新增 **47 项：46 passed + 1 POSIX-only skip**）、`docs/QA_STRATEGY_PHASE2.md`（§10 P2.6-003 QA 落地结果）
3. **Git Commit**：**待 Tech Lead 串行提交（见附录 A）**；当前为**未提交工作树**
4. **执行命令**：`pytest qa/test_sec_p2_pii_api.py -q`；`pytest qa`；`pytest`（全量 backend）
5. **测试输出**：QA SEC-P2 文件 → **46 passed, 1 skipped**（0600 POSIX-only skip）；全量 `qa` → **217 passed, 2 skipped**（2 skip=docker CLI + 0600 POSIX-only）；全量 backend → **167 passed, 3 skipped**
6. **失败/遗留**：无测试失败；**未删除任何既有用例**。覆盖 SP2-M01~M10 全部 12 项控制点（未授权/跨租户/越权导出/越权删除/自审批 maker-checker/重复提交幂等/重复确认·终态不可变/导出过期·受控文件/下载二次鉴权/审计 fail-closed）并叠加 reviewer 加固 F1~F6；F7（迁移 NOT NULL）属迁移层，**真实执行 NOT VERIFIED**。**真实 MySQL8/Redis/Celery / AUD-1 DB GRANT / 0600 POSIX / F7 迁移** 均 **NOT VERIFIED**，已在 `QA_STRATEGY_PHASE2.md §10.3` 如实标注。
7. **判定**：**达成（QA 全绿，SQLite 替身 / 真实测试）**；真实环境 NOT VERIFIED
8. **需否 CTO**：否

---

## 三、对照契约 §1 / CTO §四 验收逐条判定

| # | 验收项（契约 §1 / CTO §四） | 判定 | 证据 |
| --- | --- | --- | --- |
| 1 | 7 端点形态与语义（export/deletion requests + confirm + download） | **达成** | `app/api/pii.py`：`POST/GET /api/v1/pii/export-requests(+/{id}/confirm,/{id}/download)`、`POST/GET /api/v1/pii/deletion-requests(+/confirm)`；`main.py` 已注册；QA M01~M10 实断言 |
| 2 | 数据模型 + 迁移 0007（`pii_dsr_requests`，租户隔离，唯一幂等） | **达成（真实迁移执行 NOT VERIFIED）** | `models/pii_dsr.py`、`0007_pii_dsr_requests.py`（`UniqueConstraint(org, idempotency_key)`）；SQLite 替身；**真实 MySQL NOT VERIFIED** |
| 3 | 状态机（终态不可变）+ 幂等 | **达成** | `_reconcile_status` + `confirm` 流转；重复 confirm 对 completed 200、executing 409（QA M06/M07） |
| 4 | 授权矩阵（owner/admin 可，operator/viewer 403，跨租户 403/404） | **达成** | `require_role`/`get_tenant_context` + 归属校验；QA M01/M02/M03/M04 |
| 5 | maker-checker（申请人==审批人 403 + `pii.access_denied`） | **达成** | `_ensure_maker_checker`；`ApprovalGuard.ensure_approved`；QA M05 |
| 6 | 二次确认 + 一次性受控下载（token 仅 hash，≤15min，重鉴权+一次性） | **达成（0600 Windows NOT VERIFIED）** | `confirm`/`download`；`min(ttl,900)`；SHA-256 hash；消费即失效；QA M08/M09（0600 POSIX-only skip） |
| 7 | 审计 fail-closed（失败→503，绝不先执行后补） | **达成（真实审计失败注入为负向单测）** | `_audit_or_fail` + `_execute_export` 顺序；`exception_handlers` 503 `audit_failed`；QA M10 |
| 8 | AUD-1 审计防篡改（运行账号对 audit_logs 仅 SELECT/INSERT） | **部分（脚本语义达成；真实 MySQL GRANT/篡改被拒 NOT VERIFIED）** | `audit_grants.sql` 逐表最小 DML、无库级 UPDATE/DELETE、账号分离；仅语义/静态断言 |
| 9 | PII 无明文泄露（serialize/result/audit detail/错误/token 均无明文） | **达成** | `serialize`/`result` 脱敏；token 仅 hash；QA M10 无明文断言 |
| 10 | 全量 Backend + QA 回归通过 | **达成** | backend **167 passed/3 skipped**；qa **217 passed/2 skipped**；未删既有用例 |

> 补充：真实 MySQL8/Redis/Celery、AUD-1 DB GRANT 真实执行、0600 POSIX、F7 迁移真实执行 = **NOT VERIFIED**（见 §五），**不计入上述「达成」**。

---

## 四、真实证据（当日复跑，须 Tech Lead 仅回填哈希、不改数字）

| 项 | 真实结果 |
| --- | --- |
| `pytest tests/test_pii_dsr_api.py`（backend） | **26 passed in 2.43s** |
| `pytest`（全量 backend） | **167 passed, 3 skipped in 5.50s**（3 skipped=真实中间件集成） |
| `pytest qa/test_sec_p2_pii_api.py` | **46 passed, 1 skipped**（0600 POSIX-only skip） |
| `pytest qa`（全量 QA） | **217 passed, 2 skipped in 6.32s**（2 skip=docker CLI + 0600 POSIX-only） |
| `git rev-parse HEAD` / `rev-list --count` | `407e019` / **33 commits**（P2.6-002-ACCEPT 收口） |
| `git status --short` | **非 clean**：`?? backend/app/api/pii.py`、`?? backend/app/services/pii_dsr_service.py`、`?? backend/app/services/rate_limit.py`、`?? backend/app/models/pii_dsr.py`、`?? backend/app/repositories/pii_dsr.py`、`?? backend/alembic/versions/0007_pii_dsr_requests.py`、`?? backend/alembic/audit_grants.sql`、`?? backend/tests/test_pii_dsr_api.py`、`?? qa/test_sec_p2_pii_api.py`、`M backend/app/{main.py,api/exception_handlers.py,core/config.py,models/__init__.py,models/enums.py,security/errors.py}`、`M docs/{API_SPEC,SECURITY,DATABASE,QA_STRATEGY_PHASE2}.md`、`M .env.example`（= P2.6-003 未提交工作树） |

> 复跑口径：本报告作者（docs）于 2026-12-07 在当前工作树，使用 `backend/.venv`（Python 3.13.16）实跑上述命令，输出与 captain canonical 证据一致。

---

## 五、真实 MySQL8 / Redis / Celery / AUD-1 DB GRANT = NOT VERIFIED

| 项 | 状态 | 原因 |
| --- | --- | --- |
| 真实 MySQL8（迁移 0007 / NOT NULL 约束 / DSR 落库） | **NOT VERIFIED** | DSR/审计/下载以**内存 SQLite 替身**验证；本机无 Docker/MySQL8 |
| 真实 Redis（限流计数 / 多实例一致性） | **NOT VERIFIED** | 限流默认**进程内 InMemory**；`RedisRateLimitStore` 未接入真实 Redis |
| 真实 Celery / 后台任务 | **NOT VERIFIED** | 本批无异步执行真实验证 |
| AUD-1 真实 MySQL 8 GRANT 执行 / `UPDATE/DELETE audit_logs` 被拒 | **NOT VERIFIED** | 仅 `audit_grants.sql` **脚本语义 + 单测静态断言**；真实权限执行与「篡改被拒」未在真实实例验证 |
| 导出文件 0600 权限位 | **NOT VERIFIED on Windows** | POSIX-only 用例 skip；目录 0700 与过期清理行为已断言 |
| F7（`reason`/`requested_by_user_id` NOT NULL）真实执行 | **NOT VERIFIED** | SQLite 不校验 DB NOT NULL 约束语义 |

**准确表述（AUD-1）**：DB 权限边界只约束**应用运行账号**；**不得宣称管理员/DBA 也无法篡改审计**（DBA 拥有更高权限）。本报告严格遵守该表述。

---

## 六、需 CTO 决策 / 前置

| # | 事项 | 说明 |
| --- | --- | --- |
| 1 | 提供 **Docker + 虚拟化验证机或 CI** | 复验真实 MySQL8（迁移/约束/AUD-1 GRANT 执行与篡改被拒）/Redis（限流）/Celery |
| 2 | 由 DBA 在真实 MySQL 8 执行 `audit_grants.sql` 并回填结果 | 解除 AUD-1「真实 GRANT 执行 / UPDATE·DELETE 被拒」NOT VERIFIED |
| 3 | **法务确认 90 天 PII 保留/清理策略**（生产启用前） | 90 天清理开关本批保持默认关闭；真实启用前置 |
| 4 | 批准 **P2.6-003 收口并由 Tech Lead 串行提交**（回填 Git Commit 哈希/附录 A），随后暂停等 CTO 审核 | 阶段推进（**不进入 Phase 3**） |

---

## 七、遗留（非阻断 low，如实记录）

| # | 项 | 说明 | 影响 |
| --- | --- | --- | --- |
| N1 | 删除路径**先写 `delete_executed(completed)` 审计、再实际删除 PII** | 若随后 purge 失败（`delete_subject_pii` 返回 False→DsrNotFound），会留下「已记录 completed 但实际未删」的过早成功审计（边缘路径） | 非阻断；建议后续将删除成功审计移至 purge 成功之后（与导出路径一致） |
| N2 | `_reconcile_status` 在只读 `get()` 内 `commit()` | GET 读路径内含写事务提交（语义略意外），功能正确 | 非阻断；可后续改为读时仅 reflect 或显式事务边界 |

---

## 八、明确约束

**不得进入 Phase 3。** 本轮仅完成 P2.6-003（SEC-P2 PII 导出/删除受控 API + AUD-1 审计防篡改，复用既有审批/审计/租户引擎）：不新造审批/审计引擎，90 天清理生产开关保持默认关闭。真实中间件与真实 DB 权限执行须由 CTO 决策并创造条件后推进。

---

## 九、附录 A · 串行提交后回填（待 Tech Lead）

> 正文与上表数字为**真实复跑最终态**；本附录为**权威**，覆盖正文中「未提交 / 待 Tech Lead 串行提交 / HEAD=407e019 / 工作树非 clean」等阶段性表述。以下 commit 短哈希由 Tech Lead 串行提交后回填。

| 子任务 | 交付范围 | Git Commit |
| --- | --- | --- |
| P2.6-003-01 | `app/api/pii.py`、`app/services/pii_dsr_service.py`、`app/services/rate_limit.py`、`app/models/pii_dsr.py`、`app/repositories/pii_dsr.py`、`alembic/versions/0007_pii_dsr_requests.py`、`alembic/audit_grants.sql`、`backend/tests/test_pii_dsr_api.py`、`main.py`/`models/{__init__,enums}.py`/`api/exception_handlers.py`/`core/config.py`/`security/errors.py`/`.env.example`、`docs/{API_SPEC,SECURITY,DATABASE}.md` | `02b3862` |
| P2.6-003-02 | （审查门 round1=needs_revision，无独立提交） | 不适用 |
| P2.6-003-03 | F1–F7 修复（同上文件内改动） | `02b3862`（修复与 003-01 修改同一批文件，按最终工作树合并提交） |
| P2.6-003-04 | （复评门 round2=pass，无独立提交） | 不适用 |
| P2.6-003-05 | `qa/test_sec_p2_pii_api.py`、`docs/QA_STRATEGY_PHASE2.md §10` | `52838b6` |
| 本验收报告 | `docs/P2_6_003_ACCEPTANCE.md`、`docs/P2_TASKS.md` | 随本报告提交（收口 commit，见 `git log`） |

- 提交后 HEAD 前进、工作树 clean（P2.6-003 与 004 一并串行提交）；哈希由 Tech Lead 回填本表与 [`P2_TASKS.md`](P2_TASKS.md)。

---

## 十、证据索引

| 文档/路径 | 说明 |
| --- | --- |
| [`P2_6_003_004_CONTRACT.md`](P2_6_003_004_CONTRACT.md) §1/§3 | P2.6-003 冻结契约与验收口径 |
| [ADR-0003](ADR/0003-pii-dsr-approval-design.md) | PII DSR 审批设计 |
| [`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md) | SEC-P2 安全设计（端点/权限/AUD-1） |
| [`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md) §10 | P2.6-003 QA 覆盖矩阵与真实运行结果 |
| `backend/app/api/pii.py`、`backend/app/services/pii_dsr_service.py`、`backend/app/services/rate_limit.py` | 端点 / DSR 服务 / 限流 |
| `backend/app/models/pii_dsr.py`、`backend/app/repositories/pii_dsr.py`、`backend/alembic/versions/0007_pii_dsr_requests.py` | 模型 / 仓库 / 迁移 0007 |
| `backend/alembic/audit_grants.sql` | AUD-1 审计防篡改 DB 权限脚本 |
| `backend/tests/test_pii_dsr_api.py`（26 项） | 后端单测 |
| `qa/test_sec_p2_pii_api.py`（47 项：46 passed + 1 skip） | QA SP2-M01~M10 + F1~F6 独立回归 |
| [`P2_TASKS.md`](P2_TASKS.md) | 任务状态（含 P2.6-003/004 子任务表） |
| **P2_6_003_ACCEPTANCE.md（本文件）** | P2.6-003 验收汇总 |

---

_（本文件为 P2.6-003 验收归档：SEC-P2 PII 导出/删除 API + AUD-1 审计防篡改经审查 round1→修复→round2 pass 闭合，单元/集成测试全绿；真实 MySQL8/Redis/Celery、AUD-1 DB GRANT 真实执行、0600 POSIX、F7 迁移真实执行均标 NOT VERIFIED，未验证不计通过；不得进入 Phase 3。）_

---

## 十一、收口补充（CTO P2.6-003/004 收口指令 · TASK-02 N1）

- **N1 修复（commit `a008bea`）**：删除流程不再在删除成功前记录 `delete_executed(completed)`；区分 `pii.delete_started`（删除前，fail-closed）/ `pii.delete_executed`（**删除成功后**）/ `pii.delete_failed`（失败）；删除成功审计失败 → 回滚删除并 `503 audit_failed`，不返回成功；重复确认幂等、终态不可变。
- **新增测试**：backend `tests/test_pii_dsr_api.py` +4；qa `test_sec_p2_pii_api.py` +4（删除成功 / 失败 / 审计失败回滚 / 重复+终态）。
- **复跑（Python 3.13.16；Python 3.12 本机不可用 = NOT VERIFIED）**：backend **180 passed / 3 skipped**；qa **226 passed / 2 skipped**。
- **环境 NOT VERIFIED**：真实 MySQL8 / Redis / Celery（无 Docker）；真实 AUD-1 DB GRANT 执行；0600 POSIX；Python 3.12。
- **Git**：本收口代码提交 `a008bea`；既有实现/审查/QA/验收提交见附录 A（`02b3862` / `52838b6` / `ff07eb9`）。**未进入 Phase 3。**
