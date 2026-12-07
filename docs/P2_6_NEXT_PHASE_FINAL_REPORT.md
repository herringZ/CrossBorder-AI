# CrossBorder AI · P2.6 下一阶段最终交付报告（P2_6_NEXT_PHASE_FINAL_REPORT）

> 任务：**P2.6 下一阶段最终报告（CTO 十节 16 项）**　执行：**Docs Agent（docs）**　团队：`P26-005-BIZ-006`
> 汇总依据（4 份验收文档）：
> [`P2_6_005_ACCEPTANCE.md`](P2_6_005_ACCEPTANCE.md)（OBS-1 安全整改）、
> [`P2_6_BIZ_ACCEPTANCE.md`](P2_6_BIZ_ACCEPTANCE.md)（商品/订单/库存只读）、
> [`P2_6_006_ACCEPTANCE.md`](P2_6_006_ACCEPTANCE.md)（MCP 只读工具 + DSH 集成）、
> [`P2_6_INFRA_ACCEPTANCE.md`](P2_6_INFRA_ACCEPTANCE.md)（真实 Infra 验证）。
> 口径：**真实结果为准，不粉饰；未验证一律计 NOT VERIFIED；Mock 通过 ≠ 真实联调通过。**
> 汇总日期：2026-12-07（Asia/Shanghai）。

---

## 零、16 项速览（CTO 第十节口径 → 本报告定位）

| # | CTO 项 | 结论 | 详见 |
|---|---|---|---|
| 1 | 目标 | 4 项任务全部按只读 / 安全整改口径完成，未进入 Phase 3 | §一 |
| 2 | 基线 HEAD | `477d59a`（clean） | §一 |
| 3 | 最终 HEAD | 写作时 `6f683b5`（clean）；本报告 docs 提交后以 `git rev-parse HEAD` 为准 | §一 |
| 4 | 完成 | P2.6-005 / P2.6-BIZ / P2.6-006 / QA 矩阵 / Infra 验证 全部完成 | §二 |
| 5 | 未完成 | **无阻断项**（仅 "真实平台/容器/CI/GUI 宿主" 未验证，如实计 NOT VERIFIED） | §三 |
| 6 | 每任务提交 | 5 个代码/测试/脚本提交（ebfd8f0/34a0862/d94e336/57ea56d/6f683b5）+ 本报告 docs 提交 | §四 |
| 7 | backend 测试 | **215 passed / 3 skipped**（218 collected，exit 0） | §五 |
| 8 | qa 测试 | **296 passed / 2 skipped**（exit 0） | §五 |
| 9 | MCP 测试 | verify_mcp **9/9**、DSH 同款 SDK 探针 **4/4**、verify_biz_tools **19/19**、verify_biz_live **16/16** | §五 |
| 10 | Reviewer 结果 | **PASS**（477d59a→6f683b5，5 commits；0 Critical / 0 High；4 项 Low 非阻塞） | §六 |
| 11 | Python 版本 | 3.13.16（backend/.venv 复跑）+ **3.12.14 真实 venv 复跑全绿** | §七 |
| 12 | MySQL/Redis/Celery | MySQL **8.0.37** PASS、Redis **8.12.1** PASS、Celery+Beat PASS（真实二进制/进程） | §七 |
| 13 | Mock 与真实区分 | 默认 MockShopeeClient（`mock:true` 上浮）；真实 Shopee = NOT VERIFIED | §八 |
| 14 | 已知风险 | Reviewer L1–L4 + 4 类边界 NOT VERIFIED（均非阻断） | §九 |
| 15 | git clean 证据 | 写作时 `git status --porcelain` 空（clean） | §十 |
| 16 | Phase 3 关闭确认 | **Phase 3 未进入，写能力全部关闭**（只读路由写方法 405；MCP 无写/execute/SQL/HTTP 工具） | §十 |

---

## 一、目标 / 基线 HEAD / 最终 HEAD

### 1.1 目标（CTO P2.6 下一阶段）

本轮目标（团队目标原文）：**P2.6-005 OBS-1 安全整改、P2.6-BIZ 商品/订单/库存只读 Service+REST API、P2.6-006 MCP 只读工具+DSH 集成、Infra 真实验证（Py3.12/MySQL8/Redis/Celery/Beat，能测则测否则 NOT VERIFIED）、全量回归+独立 Reviewer、最终报告。** 硬约束：**禁止 Phase 3 写能力**。

落实方式：四项任务分别由 Security / Backend / MCP / Infra Agent 执行，QA Agent 做独立全量矩阵回归，独立 Reviewer 做安全+代码复审，Docs Agent 汇总本报告（只改 `docs/**`）。

### 1.2 基线 HEAD 与最终 HEAD

| 项 | 值 | 证据 |
|---|---|---|
| 基线 HEAD（本轮开始） | **`477d59a`**（clean，`P2.6-003/004 closure`） | `git log --oneline` 起点 |
| 写作时 HEAD | **`6f683b5`**（`chore(infra): real-env verification ...`，工作树 clean） | `git rev-parse HEAD` |
| 最终 HEAD | **本报告作为 docs 提交后以 `git rev-parse HEAD` 为准**（写作时 = `6f683b5` + 本报告的 docs commit） | 见 §十 |

> 说明：任务书基线 `477d59a`；本轮 5 个代码/测试/脚本提交全部落在 `477d59a..6f683b5` 区间（见 §四）。本报告自身为第 6 个（docs）提交，写入后最终 HEAD 会前移一位，故以提交后实测 `git rev-parse HEAD` 为准。

---

## 二、完成事项（已完成 / 已实现 / 已验证）

四项任务全部**已完成**，并各自附独立验收文档；QA 与 Reviewer 已独立复核。**均为只读 / 安全整改口径，未新增任何 Phase 3 写能力。**

| 任务 | 归属 | 交付要点 | 验收文档 |
|---|---|---|---|
| **P2.6-005** OBS-1 安全整改 | Security | 修复 `pii_dsr_service.py` 通用 `except` 分支事务一致性：执行失败**先 rollback**（丢弃已 flush 的部分 PII 删除）→ 独立事务置 `FAILED` + 记 `delete_failed`（fail-closed）；`delete_started` 独立事务先提交保 N1 顺序；不伪造 `delete_executed`；审计失败 503 fail-closed。新增 8 类用例（backend/qa 各 9），含「移除 rollback 则必失败」核心回归锁。 | [`P2_6_005_ACCEPTANCE.md`](P2_6_005_ACCEPTANCE.md) |
| **P2.6-BIZ** 商品/订单/库存只读 | Backend | 分层 `Router → Pydantic Schema → CatalogQueryService → (org/store/account/credential 服务端解析) → ShopeeShopAdapter`；复用 CapabilityRegistry / CredentialProvider / TenantContext；**无 Router 直调 SDK、无 shop_type 硬编码分支、无写能力（写方法 405）**；多租户 org 仅服务端、跨租户 403 / 不存在 404、平台调用绑定该店 shop_id；能力 fail-closed；订单时间窗 ≤15 天（超限 422）、买家 PII 默认脱敏、Secret 不泄露。新增 26 项 API 测试。 | [`P2_6_BIZ_ACCEPTANCE.md`](P2_6_BIZ_ACCEPTANCE.md) |
| **P2.6-006** MCP 只读工具 + DSH 集成 | MCP | 新增 6 只读工具 `list_stores/list_products/get_product/list_orders/get_order/get_inventory`，经 `mcp/server/biz_client.py` 调后端只读 REST（`/api/v1/stores…`）→ CatalogQueryService → Adapter；**MCP 不直连 DB、不自带业务逻辑**；两层认证（Agent→MCP Bearer `MCP_TOKEN`；MCP→后端服务凭证 `BIZ_API_TOKEN`，org 由后端解析、工具无 org 参数）；统一结构化信封 + `X-Request-Id`；超时→`upstream_timeout`；**无写工具 / 无 execute/SQL/HTTP 绕过**；复用 `dsh/mcp-bundle-example` 更新 DSH 配置/健康检查/认证失败/演示。 | [`P2_6_006_ACCEPTANCE.md`](P2_6_006_ACCEPTANCE.md) |
| **Infa 真实验证**（TASK-04） | Infra | 以**真实二进制/真实进程**验证 Python 3.12.14 / MySQL 8.0.37 / Redis 8.12.1 / Celery 5.4.0 + Beat，全部 PASS；交付 `scripts/infra/**` 可复用脚本 + 7 探针。边界（容器编排 / GitHub Actions CI）如实计 NOT VERIFIED。 | [`P2_6_INFRA_ACCEPTANCE.md`](P2_6_INFRA_ACCEPTANCE.md) |
| QA 全量矩阵 + 回归 | QA | 新增 4 个独立 QA 文件（`test_p2_6_biz_read_api_qa.py` 43、`test_p2_6_005_deletion_txn_qa.py` 8、`test_p2_6_mcp_readonly_qa.py` 10、`verify_p2_6_mcp_readonly.py` 功能 19/19）；仅追加不删既有测试。全量 backend 215/3、qa 296/2。 | [`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md) §13 |

---

## 三、未完成事项（无阻断项）

**无阻断（blocking）遗留项。** 本轮 4 项任务 + QA + Reviewer 均完成，Reviewer 结论 PASS（0 Critical / 0 High）。以下仅为**未验证边界**（非缺陷、非阻断，须在具备真实环境/凭证时复验），本报告不计为通过：

| 类别 | 状态 |
|---|---|
| 真实 Shopee Open Platform（商品/订单/库存真实读、限流 QPS、错误码明细） | **NOT VERIFIED**（无 Partner Key / 未联调，Mock 执行） |
| docker-compose 容器编排链路（`mysql:8.0` / `redis:7-alpine` 镜像） | **NOT VERIFIED**（本机无 Docker/WSL2；以原生真实二进制 8.0.37 / 8.12.1 等价验证） |
| GitHub Actions 真实 CI 实跑 | **NOT VERIFIED**（无远端 runner） |
| DSH 真实宿主 GUI 会话内联联调 | **NOT VERIFIED**（DSH 同款 SDK 协议栈已验证发现/调用，共享 desktop GUI 未写入） |
| BIZ 未脱敏 PII 读取 + 读审计（真实环境） | **NOT VERIFIED**（BIZ 一律默认脱敏，受控明文走既有 P2.6-003 审批流，本批不接入） |

> 上述均为「能力/链路尚未在真实生产环境跑」的如实缺口，不影响本轮只读能力交付的可用性与安全不变量；CTO 若需生产验收，需提供凭证/真实环境后复验。

---

## 四、每任务提交清单

本轮代码/测试/脚本提交（按边界，`477d59a..6f683b5`）：

| 提交 | 类型 | 说明 | 关键变更规模 |
|---|---|---|---|
| `ebfd8f0` | fix(pii) | **P2.6-005** OBS-1 删除流程事务一致性 + 测试 | 5 文件，+658/−34 |
| `34a0862` | feat(biz) | **P2.6-BIZ** 商品/订单/库存只读 Service + REST API + 测试 | 15 文件，+1863/−2 |
| `d94e336` | feat(mcp) | **P2.6-006** MCP 只读业务工具 + DSH 集成 + 测试 | 20 文件，+1964/−60 |
| `57ea56d` | test(qa) | **QA** P2.6-005/BIZ/006 全量矩阵 + 回归（qa 296/2） | 5 文件，+1494 |
| `6f683b5` | chore(infra) | **Infra** 真实验证报告 + 可复用脚本（Py3.12/MySQL8/Redis/Celery-Beat）+ ignore celerybeat | 16 文件，+1591 |
| （本报告） | docs | **P2_6_NEXT_PHASE_FINAL_REPORT.md** 最终汇总报告 | 随本报告提交，见 `git log` |

> 已提交的 commit 均落在本轮基线之后；`git log --oneline 477d59a..HEAD` 应恰好列出上述 5 项（`ebfd8f0`…`6f683b5`）。本报告作为第 6 个 docs 提交串行提交。

---

## 五、测试结果（真实命令 + 真实输出）

> 以下 backend / qa / MCP 结果**均为本报告写作时在 docs agent 本机复跑所得**（Windows 11、`backend/.venv` = Python 3.13.16、`mcp/.venv` = Python 3.13.16）。DSH 同款 SDK 探针 4/4 引自 P2.6-006 验收报告（需 DSH node 运行时，docs 未单独复跑，如实标注）。

### 5.1 backend 测试（CTO 项 7）

```
cd backend
backend\.venv\Scripts\python.exe -m pytest
```
真实输出（尾）：
```
215 passed, 3 skipped in 7.52s
EXIT_BACKEND=0
```
结论：**215 passed / 3 skipped（218 collected，exit 0）**。3 个 skip 为环境相关既有 skip（真实中间件集成用例）。

### 5.2 qa 测试（CTO 项 8）

```
cd backend
backend\.venv\Scripts\python.exe -m pytest ..\qa
```
真实输出（尾）：
```
296 passed, 2 skipped, 449 warnings in 8.87s
EXIT_QA=0
```
结论：**296 passed / 2 skipped（exit 0）**。增长自 235 既有 + 61 新增。2 个 skip = `docker CLI 用例` + `0600 POSIX-only`（Windows 不强制 POSIX 模式位）。

### 5.3 API 规范一致性

```
backend\.venv\Scripts\python.exe scripts\ci\check_api_spec.py
```
真实输出：
```
[check_api_spec] OK: 17 endpoints present in app.routes and API_SPEC.md
```

### 5.4 MCP 测试（CTO 项 9）

| # | 验证 | 命令（cwd=`mcp`，`PYTHONPATH=mcp`） | 真实结果 |
|---|---|---|---|
| a | 协议 + 工具发现（system_ping + 6 只读业务工具；认证 401/握手/未知工具/畸形 JSON-RPC） | 启 `python -m server.app` 后 `tests\verify_mcp.py` | **SUMMARY 9/9 checks passed** |
| b | DSH 同款 SDK（`@modelcontextprotocol/client` 2.2.0）连接/发现/调用 | `tests/dsh_client_probe.cjs`（需 DSH node，docs 未复跑，引自 P2.6-006 §7） | **4/4 PASS**（发现 7 工具、调用 system_ping） |
| c | 只读业务工具契约（Fake 内部 API：正常/分页/403/404/500/超时/追踪/无 org/缺凭证 fail-closed/注册表无写） | `mcp\.venv\Scripts\python.exe tests\verify_biz_tools.py` | **SUMMARY 19/19 checks passed** |
| d | 真实集成：MCP→真实后端 REST→Service→Mock Adapter（真实多进程） | `mcp\.venv\Scripts\python.exe tests\verify_biz_live.py` | **LIVE SUMMARY 16/16 checks passed** |

`verify_mcp.py` 关键真实行（复跑摘录）：
```
PASS  missing token rejected (401)  | HTTP 401 {"jsonrpc":"2.0",...,"code":-32001,...}
PASS  initialize handshake  | server=crossborder-ai-mcp v0.2.0 protocol=2025-11-25
PASS  tools/list discovery contains 6 read-only biz tools  | missing=[]
PASS  tools/call system_ping returns status ok  | version 0.2.0
SUMMARY 9/9 checks passed
```

`verify_biz_tools.py` 关键真实行（复跑摘录）：
```
PASS  missing BIZ_API_TOKEN -> biz_api_not_configured (fail-closed, no upstream call)  upstream_calls=0
PASS  registry exposes 6 biz tools + system_ping  | tools=['get_inventory','get_order','get_product','list_orders','list_products','list_stores','system_ping']
PASS  no write/execute/sql/http tools registered (read-only, no bypass)  | forbidden=[]
PASS  no biz tool input schema exposes org/organization_id  | leak=[]
SUMMARY 19/19 checks passed
```

`verify_biz_live.py` 关键真实行（复跑摘录）：
```
PASS  MCP /mcp rejects missing bearer token (401)  | HTTP 401
PASS  tools/list exposes 7 tools (system_ping + 6 read-only biz)
PASS  LIVE get_order ok + buyer PII masked (no plaintext)  | masked=True name=***MASKED***
PASS  LIVE get_product 999 -> not_found (404 surfaced)  | err={'code':'not_found',...,'http_status':404}
PASS  LIVE cross-tenant store -> forbidden (403)  | err={'code':'forbidden',...,'http_status':403}
PASS  LIVE no access_token/secret leaked to MCP client  | checked last response
PASS  LIVE structured envelope carries request_id (tracing)  | request_id=f30bd6e0...
LIVE SUMMARY 16/16 checks passed
```

> **真实 ≠ Mock 提醒**：`verify_biz_live` 走的是**真实后端 FastAPI + 真实 MCP Server + 内存 SQLite + MockShopeeClient**，响应带 `mock=true`；**真实 Shopee = NOT VERIFIED**。

---

## 六、独立 Reviewer 结论（CTO 项 10）

独立安全 + 代码复审（范围 `477d59a → 6f683b5`，5 commits）结论：**PASS**。

- **无 Critical、无 High**；仅 **4 项 Low/观察项（非阻塞，建议后续加固，不阻断）**（详见 §九）。
- **CTO 12 点逐项全部 PASS**：① 租户隔离（跨租户 403 / 不存在 404，账号/凭证按 org 服务端过滤，MCP 无 org 参数）；② 凭证加密/脱敏（Adapter 仅持 `AccessTokenRef`，明文 token 仅 CredentialProvider 内部解引用，错误/响应不含 token/secret/PII）；③ CapabilityRegistry 绕过（fail-closed，未授予/未验证/禁用→403）；④ PII/Secret 泄露（默认脱敏，BIZ 无 `include_pii` 入口，live 实测 masked=True 无明文，no-secret-leak 测试）；⑤ 未授权写（products/orders/inventory 全 GET，写方法 405；DSR 删除需 owner/admin+审批+confirm_token）；⑥ MCP 任意调用入口（BizApiClient 仅 httpx GET、路径硬编码、`store_id=int()`、`order_id=quote(safe='')`，无 DB/SQL/execute/subprocess/eval，恰好 6 只读工具 + system_ping）；⑦ 跨店铺访问（平台调用绑定该店 shop_id，跨店 404 不泄露存在性）；⑧ 异常事务不一致 OBS-1（先 rollback 再独立事务 FAILED，有「移除 rollback 则必失败」回归锁）；⑨ Mock 不冒充真实（默认 Mock 且 `mock:true` 上浮，文档明确 NOT VERIFIED）；⑩ 无必要重构（改动均新增/最小化，仅 pii_dsr_service 因 OBS-1 合理重构）；⑪ 未删除/弱化既有测试（test_pii_dsr_api.py +234、test_sec_p2_pii_api.py +185 均纯追加）；⑫ 独立回归（backend 215/3、qa 296/2、MCP 真实集成 16/16）。
- **Reviewer 独立复跑**：backend 218（215/3）、qa 296/2、MCP 16/16、OBS-1 回归锁通过；**未独立重跑** MySQL8/Redis/Celery 全链路（已核对 `scripts/infra` 与报告真实、边界如实）。

---

## 七、Infra 真实环境结果（CTO 项 11 / 12）

> 原则：**能测则测；无法取得真实服务则如实标 NOT VERIFIED，绝不伪造 PASS。** 本节数据来自 [`P2_6_INFRA_ACCEPTANCE.md`](P2_6_INFRA_ACCEPTANCE.md)（真实二进制/进程）。

### 7.1 Python 版本（CTO 项 11）

| 项 | 结果 | 依据 |
|---|---|---|
| 内置运行时 | **Python 3.12.14**（真实 venv 建库、`pip check` 通过、pytest 8.3.4） | `scripts/infra/verify_python312.ps1` |
| backend（3.12.14 venv） | tests=**218**，failures=0，errors=0，skipped=3，exit=0 | 真实输出 |
| qa（3.12.14 venv） | tests=**298**，failures=0，errors=0，skipped=2，exit=0 | 真实输出 |
| 仓库 `backend/.venv` | Python **3.13.16**（本报告 §五 复跑环境） | `python --version` |

结论：**Python 3.12 = PASS（真实 3.12.14 venv，backend + qa 全绿）**；3.13.16 为本机默认工作 venv（结果与 3.12 一致）。

### 7.2 MySQL 8 / Redis / Celery+Beat（CTO 项 12）

| 项 | 结论 | 真实依据（版本/关键实测） |
|---|---|---|
| **MySQL 8** | **PASS** | 真实 MySQL Community Server **8.0.37**；`alembic upgrade head` → `0007_pii_dsr_requests(head)`，**17 表**；`pii_dsr_requests` NOT NULL/FK/索引、租户 `organization_id` NOT NULL 通过；应用真实 `audit_grants.sql`（18 语句 0 错误）；运行账号 `crossborder_app` 对 `audit_logs` 仅 SELECT,INSERT，**UPDATE/DELETE 实测被拒 errno 1142**、DDL 被拒；迁移账号 `crossborder_migrator` 可 DDL；**账号分离成立**。 |
| **Redis** | **PASS** | 真实 redis-server **8.12.1**；PING / 缓存 SET-GET-DEL / 分布式锁 SETNX 互斥 / 多实例 SETNX 去重 / 断连(停服不可达) + 恢复(重启 PING OK) 全部通过。 |
| **Celery + Beat** | **PASS** | celery 5.4.0 + 真实 Redis broker + 真实 MySQL；真实 worker 执行 `ping_task.delay().get()` → `pong=True`；beat 启动且 `pii-cleanup-daily@03:00` 调度断言通过；重试(失败2次后成功 retries=2)与幂等(SETNX first=True/dup=False)通过；PII 清理默认关闭(skipped, processed=0, 行未改)与开启后(processed=1, 去标识化, PII 清空)均按预期。 |

> **Infra 边界 NOT VERIFIED（如实）**：本机无 Docker/WSL2，`docker-compose.yml` 的 `mysql:8.0` / `redis:7-alpine` **容器编排链路未真实运行**，改以原生真实二进制（MySQL 8.0.37、Redis 8.12.1）等价验证；**GitHub Actions 真实 CI 未运行**。详见 [`P2_6_INFRA_ACCEPTANCE.md`](P2_6_INFRA_ACCEPTANCE.md) §7。

---

## 八、Mock 与真实区分 + NOT VERIFIED 汇总（CTO 项 13）

### 8.1 Mock 与真实的区分（关键，不得混淆）

| 层 | 本轮实际使用 | 是否「真实」 |
|---|---|---|
| 平台客户端 | **默认 `MockShopeeClient`**，响应带 `mock:true` 上浮到信封 | ❌ Mock（真实 Shopee = NOT VERIFIED） |
| 后端 Web/API、Service、租户/能力/凭证逻辑 | **真实 FastAPI + SQLAlchemy + 真实代码路径**（MCP live 用真实后端进程） | ✅ 真实代码路径 |
| 数据库（BIZ/MCP/OBS-1 单测） | 内存 **SQLite** 替身 | ⚠️ 真实 ORM 语义，非 MySQL8 |
| MySQL8 / Redis / Celery+Beat | Infra 任务中以**真实二进制/进程**验证（8.0.37 / 8.12.1 / 5.4.0） | ✅ 真实（但非 docker 容器编排） |
| DSH 集成 | DSH **同款 SDK** 协议栈真实验证；共享 desktop GUI 会话未写入 | ⚠️ 协议栈真实验证，宿主 GUI 联调 NOT VERIFIED |

> 一句话：**代码路径真实、Mock 只在平台与（单测的）数据库替身；真实 Shopee 未联调。**

### 8.2 NOT VERIFIED 汇总（如实标注，不计通过）

1. **真实 Shopee Open Platform**：商品/订单/库存真实读取、限流 QPS、`retry_after`、错误码明细 —— **NOT VERIFIED**（无 Partner Key / 未联调；Mock ≠ 真实）。
2. **docker-compose 容器编排链路**：`mysql:8.0` / `redis:7-alpine` 镜像/网络/健康检查未真实运行 —— **NOT VERIFIED**（以原生真实二进制等价验证）。
3. **GitHub Actions 真实 CI**：无远端 runner，未实跑 —— **NOT VERIFIED**。
4. **DSH 真实宿主 GUI 联调**：同款 SDK 协议栈已验证，真实 desktop GUI 会话内联未做 —— **NOT VERIFIED**。
5. **BIZ 未脱敏 PII 读取 + 读审计（真实环境）**：一律默认脱敏、不写读审计，受控明文走既有 P2.6-003 审批流 —— **NOT VERIFIED**。
6. （既有沿用）**OBS-1 在真实 MySQL8 InnoDB 行级事务回滚/并发锁语义**：仅在内存 SQLite 验证 —— **NOT VERIFIED**（Infra 已验证 MySQL8 迁移/权限，未复跑 OBS-1 并发回滚）。

---

## 九、已知风险（CTO 项 14：Reviewer L1–L4 + 边界）

来自独立 Reviewer 的 **4 项 Low/观察项（非阻塞，建议后续加固）**：

| ID | 风险 | 等级 | 建议 |
|---|---|---|---|
| **L1** | `resolve_biz_access` 在 `credential.scopes` 为空时回退到全局 env `SHOPEE_GRANTED_APP_PERMISSIONS`——服务端可控、非客户端可绕过，但会使「按店铺 scope」在空 scope 时退化为全局 | Low | 明确文档化，或生产禁用该回退（改读店铺能力快照字段） |
| **L2** | `list_stores` 向 MCP 返回本租户 `organization_id`——不跨租户泄露，但可最小化 | Low | 响应字段投影时剔除 `organization_id` |
| **L3** | `order.package_list` 透传 `list[dict]`——结构宽松，建议防御性字段投影 | Low | 对 `package_list` 做显式字段白名单投影 |
| **L4** | DSR `delete confirm` 既有并发窗口（**非 OBS-1 引入**）——建议行锁/条件更新严格幂等 | Low | 引入行锁或条件更新保证严格幂等 |

**边界类风险（NOT VERIFIED，非代码缺陷）**：
- 真实 Shopee 未联调（最高运营风险：Mock 通过 ≠ 真实通过；限流/错误码/字段真实值 UNVERIFIED）。
- 无 Docker 引擎：容器编排层（镜像/网络/健康检查）未验证（原生二进制已等价验证语义）。
- 无 GitHub 远端 runner：CI 实跑未验证。
- 单服务凭证：MCP→后端当前为**单一服务身份**（固定 org），按 DSH 会话逐用户映射后端 JWT 属后续工作（当前 Agent 无法切租户，符合安全要求，但不支持一部署多租户用户）。

> 以上均**不阻断**本轮交付；Reviewer 明确「PASS，无 Critical/High」。

---

## 十、Git 状态证据 + Phase 3 关闭确认（CTO 项 15 / 16）

### 10.1 git clean 证据（CTO 项 15）

写作本报告前实测（`git` 位于 `C:\Users\78636\AppData\Local\Programs\Git\cmd\git.exe`）：

```
$ git rev-parse HEAD
6f683b56e485b8524c8585687e989bca1e7ccb4f
$ git status --porcelain
(clean —— 空输出)
$ git log --oneline 477d59a..HEAD
6f683b5 chore(infra): real-env verification (Python3.12/MySQL8/Redis/Celery-Beat) report + reusable scripts; ignore celerybeat artifacts (P2.6 Infra)
57ea56d test(qa): add P2.6-005/BIZ/006 QA matrix + regression (qa 296 passed/2 skipped)
d94e336 feat(mcp): add read-only business tools (list_stores/products/orders/inventory) + DSH integration (P2.6-006)
34a0862 feat(biz): add read-only product/order/inventory services + REST API (P2.6-BIZ)
ebfd8f0 fix(pii): resolve DSR deletion transaction consistency (OBS-1) + tests (P2.6-005)
```

> 工作树在写作时为 **clean**；本报告为新增 docs 文件，提交后工作树仍应 clean（最终以提交后 `git status` 为准）。

### 10.2 Phase 3 关闭确认（CTO 项 16）

**本轮未进入 Phase 3，写能力全部关闭：**

- **业务 REST**：`products / orders / inventory` 全部仅 `GET`；**写方法（POST/PUT/DELETE/PATCH）返回 405**（参数化测试覆盖）；无商品发布/编辑/删除、无调价、无库存写入、无订单取消/发货。
- **MCP**：注册表仅 `system_ping + 6 只读 GET 工具`；**无写工具、无通用 execute、无 SQL、无任意 HTTP 绕过**（`forbidden=[]` 静态断言 + live 实测）。
- **能力门控**：写能力（`product.write` / `inventory.write` 等）保持 **DISABLED / fail-closed**。
- **敏感写操作**（DSR 删除）仍走既有 owner/admin + 审批 + `confirm_token` 受控路径，本批仅修复其事务一致性，不新增写能力。

结论：**Phase 3 边界守住，本轮为纯只读 / 安全整改交付。**

---

## 十一、需 CTO 决策 / 后续建议（无阻断）

- **D1**：是否提供真实 Shopee Partner Key / Sandbox 账号与授权店铺，以补「真实平台读 + 限流」联调（当前 NOT VERIFIED）。
- **D2**：是否在具备 Docker 的验证机/CI 上复跑 `docker-compose.yml` 容器编排链路（当前以原生二进制等价验证）。
- **D3**：是否提供 GitHub 远端 + Secrets 以实跑 `.github/workflows/infra-integration.yml`（当前 CI 未实跑）。
- **D4**：Reviewer L1–L4 是否纳入下一轮加固（均为 Low）；其中 L1（scope 回退）建议优先文档化/收紧。
- **D5**：MCP 单服务凭证 → 多身份按会话映射（当前固定 org，安全但不支持一部署多租户用户），是否纳入后续。
- **D6**：是否批准进入真实环境联调 / 下一阶段（**本报告不自行宣布进入 Phase 3**）。

---

## 十二、证据索引

| 文档 / 路径 | 说明 |
|---|---|
| [`P2_6_005_ACCEPTANCE.md`](P2_6_005_ACCEPTANCE.md) | OBS-1 删除事务一致性整改 + 8 类测试 + 回归锁 |
| [`P2_6_BIZ_ACCEPTANCE.md`](P2_6_BIZ_ACCEPTANCE.md) | 商品/订单/库存只读 Service + REST API + 26 项测试 |
| [`P2_6_006_ACCEPTANCE.md`](P2_6_006_ACCEPTANCE.md) | MCP 6 只读工具 + DSH 集成 + 验证 9/9、4/4、19/19、16/16 |
| [`P2_6_INFRA_ACCEPTANCE.md`](P2_6_INFRA_ACCEPTANCE.md) | Python3.12 / MySQL8 / Redis / Celery+Beat 真实验证 + 边界 |
| [`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md) §13 | QA 全量矩阵 + 回归（qa 296/2）+ §13.3 NOT VERIFIED |
| [`SECURITY.md`](SECURITY.md) §6.5.1 | OBS-1 事务一致性整改记录 |
| [`API_SPEC.md`](API_SPEC.md) §5.7/§5.8、[`MCP_TOOLS.md`](MCP_TOOLS.md) §12/§13 | BIZ REST + MCP 工具规范 / NOT VERIFIED |
| `scripts/infra/**` | 4 个 verify 脚本 + run_all + lib + 7 探针 + README |
| `backend/tests/test_biz_api.py`、`qa/test_p2_6_*_qa.py`、`mcp/tests/verify_*.py` | 本轮测试代码 |
| git | 基线 `477d59a`；写作时 HEAD `6f683b5`；本报告 docs 提交后以 `git rev-parse HEAD` 为准 |

---

_（P2.6 下一阶段最终报告：P2.6-005 / BIZ / 006 / Infra / QA / Reviewer 全部完成；backend 215/3、qa 296/2、MCP 9/9·4/4·19/19·16/16；Infra 四项真实 PASS；Reviewer PASS（0 Critical/High，4 Low 非阻塞）；真实 Shopee / 容器编排 / CI / DSH 宿主 GUI 如实计 NOT VERIFIED；未进入 Phase 3，写能力全部关闭。）_
