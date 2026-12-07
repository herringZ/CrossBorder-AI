# CrossBorder AI · Phase 2 台湾数据保护安全测试矩阵与合规复核（QA_STRATEGY_PHASE2）

> 任务：**P2-002-QA 台湾数据保护安全测试矩阵与合规复核**　执行：**QA & Security Engineer（qa）**
> 依据：CTO《Shopee Taiwan 专项任务书》P2-002 的 QA 部分；实现方：[`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)（Backend）。
> 范围：**本轮为方案阶段，不写业务代码**；产出安全测试矩阵、合规复核、可运行/待运行测试清单。规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。通用策略见 [`QA_STRATEGY.md`](QA_STRATEGY.md) / [`QA_STRATEGY_PHASE1.md`](QA_STRATEGY_PHASE1.md)。
> 原则：**未执行/未核实一律标注，禁止标为通过**。

---

## 0. 结论速览

| 维度 | 状态 |
|---|---|
| PII 加密落库 / ORM 明文 | ✅ 已实现且 **QA 独立复核通过**（合成数据） |
| 默认脱敏 | ✅ **已修复（P2-FIX-01）**：`get_by_order` 默认 `masked=True`（默认脱敏）；明文路径需 owner/admin + purpose + 审计（审计不含明文） |
| >90 天清理/去标识化 | ✅ 机制 + **生产门控**（默认禁用，需 `PII_CLEANUP_ENABLED=true`+`PII_LEGAL_ACK` 才执行，否则 no-op+审计）+ 单测通过；**真实 Celery Beat 触发 NOT VERIFIED** |
| PII 访问控制 + 审计 | ✅ 跨租户拒绝 + denied 审计通过；**Service 层**，无 HTTP API/角色级授权 |
| 导出/删除（数据主体权利） | ✅ Service 通过（含审计）；**API/鉴权未暴露，待补** |
| 禁止持久化含 PII 物流标签 | ⚠️ 仅**列名启发式**巡检通过；内容级禁存未验证 |
| 双店铺类型（Local / Cross Border） | ⏳ 存储层同一路径已覆盖；**接口层差异待 Sandbox 联调（待验证）** |
| **90 天规则适用范围（官方原文）** | ❌ **NOT VERIFIED（合规 Blocker）** |
| 真实 MySQL 8 落库 / 真实 PII 清洗 | ❌ **NOT VERIFIED（验证 High）** |

---

## 1. PII 安全测试矩阵（实现层，可运行）

> 说明：以下均以**合成数据**+内存 SQLite 执行，无真实 PII、无网络。状态含义：✅通过（QA 已运行）/ ⚠️不满足或部分 / ⏳待补或待验证（含原因）。

| # | 控制目标 | 预期 | 可运行测试（QA/Backend） | 状态 |
|---|---|---|---|---|
| M1 | PII 加密落库（库内密文） | `buyer_name/phone/address` 直查 DB 为密文，非明文 | `test_phase2_pii_security.py::test_pii_encrypted_at_rest_for_both_shop_types`；`backend/tests/test_pii_compliance.py::test_pii_encrypted_at_rest` | ✅ |
| M2 | ORM 读回明文（透明解密） | ORM 属性返回明文，业务无感 | 同上（ORM 断言） | ✅ |
| M3 | 默认脱敏 | 读取默认返回掩码（姓名/电话/地址不可逆展示） | `test_default_read_masked_true`（**断言默认 `masked=True` 且默认读取为掩码**） | ✅ 已修复(P2-FIX-01) |
| M4 | 掩码函数正确性 | 姓名首字+*、电话仅末 3 位、地址截断+**** | `test_mask_functions_and_masked_read` | ✅ |
| M5 | >90 天到期清理/去标识化 | 过期行 PII 清空 + 状态 `deidentified`；未到期不动（测试内显式开启生产门控） | `test_retention_deidentify_old_vs_fresh`（`cleanup_gate_on`） | ✅ |
| M6 | purge 模式 | 过期行置 `purged` 且 PII 清空（测试内显式开启生产门控） | `test_retention_purge_mode`（`cleanup_gate_on`） | ✅ |
| M7 | 清理写审计 | 每批按组织写 `pii.retention_cleanup` | 测试内断言 `audit_logs` | ✅ |
| M8 | 访问控制（跨租户） | 按 id 跨租户 → `TenantAccessError`(403)；按订单 → `None` 不泄露存在性 | `test_cross_tenant_access_denied_and_audited` | ✅ |
| M9 | 访问拒绝审计 | 越权读写 `pii.access_denied`(DENIED)，不含 PII 明文 | 同上 | ✅ |
| M10 | 审计不含 PII 明文 | `audit_logs.detail` 无姓名/电话/地址 | `test_audit_detail_has_no_pii_plaintext` | ✅ |
| M11 | 导出（数据主体查阅） | 返回该 PII 明文 + 写 `pii.export` 审计 | `test_export_and_delete_subject_pii` | ✅（Service）／⏳ API 鉴权待补 |
| M12 | 删除（数据主体删除） | PII 清空 + `purged` + 写 `pii.delete` 审计 | 同上 | ✅（Service）／⏳ API 鉴权待补 |
| M13 | 禁止持久化物流标签（列名） | 全部模型无 awb/waybill/label 列 | `test_no_shipping_label_columns`（`forbidden_label_columns==[]`） | ✅（列名级）／⚠️ 内容级待验证 |
| M14 | 保留期计算 | `collected_at + 90d`（可配置） | `test_retention_expire_helper_is_90_days` | ✅ |
| M15 | Celery Beat 注册 | `beat_schedule["pii-cleanup-daily"]` → `app.tasks.pii_cleanup` | `test_beat_task_registered` | ✅（注册）／⏳ 真实触发待验证 |
| M16 | 密钥版本记录 | 行带 `encryption_key_version`，轮换可解密 | 模型/迁移断言；轮换依赖 `CREDENTIAL_ENCRYPTION_OLD_KEYS` | ✅（模型）／⚠️ 轮换实测待补 |
| M17 | **生产清理门控（默认禁用）** | 默认 `PII_CLEANUP_ENABLED=false` → `run_cleanup` no-op：不删除/不改动数据，写 `pii.cleanup_skipped` 审计 | `test_cleanup_disabled_by_default_is_noop` | ✅ |

### 1.1 默认脱敏（已修复：P2-FIX-01）
- **已修复**：`app/services/pii_service.py::PiiService.get_by_order(..., *, masked: bool = True, purpose: str | None = None)` —— **默认 `masked=True`（默认脱敏）**。
- 明文路径（`masked=False`）为**显式内部场景**：要求 `role ∈ {owner, admin}`，否则抛 `AuthorizationError`(403) 且写 `pii.access_denied` 审计；且必须提供非空 `purpose`（否则拒绝）；明文读取写 `pii.read` 审计（**masked=False + purpose，且审计 detail 不含 PII 明文**）。
- 回归测试：`qa/test_phase2_pii_security.py::test_default_read_masked_true`（默认值=True 且默认读取为掩码）；`backend/tests/test_pii_compliance.py::test_default_masked_true` 与 `::test_raw_pii_requires_role_and_purpose_with_audit`（operator 明文 403+denied；admin 缺 purpose 拒绝；admin+purpose 明文且审计无明文）。→ M3 转 **✅**。

---

## 2. Local Shop / Cross Border Shop 双店铺类型测试矩阵

> 背景：台湾站存在「本地店（Local Shop）」与「跨境店（Cross Border Shop）」两类，PII 字段、采集口径、接口权限可能存在差异。当前实现 `order_buyer_pii` 表与 `PiiService` **未建模店铺类型**（`stores` 无 `shop_type` 字段），两类店铺共用同一加密 PII 路径。

| # | 维度 | Local Shop | Cross Border Shop | 现状 |
|---|---|---|---|---|
| D1 | PII 加密落库 | ✅ 已覆盖（存储层同表） | ✅ 已覆盖 | 参数化测试 `test_pii_encrypted_at_rest_for_both_shop_types[101/201]` |
| D2 | 默认脱敏 | ✅ 默认 masked=True | ✅ 默认 masked=True | 已修复(P2-FIX-01)：默认脱敏；明文需 role+purpose+审计 |
| D3 | >90 天清理 | ✅ 同逻辑 | ✅ 同逻辑 | 清理按 `retention_expire_at`，与店铺类型无关 |
| D4 | 访问控制（租户） | ✅ | ✅ | 同表同租户过滤 |
| D5 | 导出/删除 | ✅（Service） | ✅（Service） | 未区分店铺类型 |
| D6 | 物流标签禁存 | ✅（列名） | ✅（列名） | 内容级待验证 |
| D7 | **字段/采集口径差异** | ⏳ 待验证 | ⏳ 待验证 | 需 Shopee 官方/Sandbox 确认两类店铺订单 PII 字段差异 |
| D8 | **接口权限/授权范围差异** | ⏳ 待验证 | ⏳ 待验证 | 需 Sandbox 联调验证 API 权限、字段可见性 |
| D9 | **订单完成→PII 保留起算点差异** | ⏳ 待验证 | ⏳ 待验证 | 依赖 90 天规则原文（见 §3） |

> **接口层全部标注「待验证」**：本轮无 Partner App/店铺授权/Sandbox，不得声称已联调。建议 P2 后续任务：
> 1) 模型补 `shop_type`（local/cross_border）并在 `OrderBuyerPII` 记录来源类型；
> 2) 分别对两类店铺对接 Sandbox，校验 PII 字段与权限；
> 3) 若两类店铺保留口径不同，按店铺类型参数化 `PII_RETENTION_DAYS`。

---

## 3. 合规复核：90 天规则适用范围（对照官方原文）

### 3.1 官方取证现状（NOT VERIFIED）
- Shopee Open Platform 开发者指南：`https://open.shopee.com/developer-guide/`（HTTP 200，**SPA 空壳，无正文**）
- Shopee Open Platform 文档：`https://open.shopee.com/documents`（HTTP 200，**SPA 空壳**）
- Shopee 台湾隐私政策：`https://shopee.tw/legaldoc/privacy/`（本执行环境**不可达**）
- 结论：**无法取得 90 天规则的原文条款**，其**适用对象/起算点/例外**均 **NOT VERIFIED**。

### 3.2 误读风险（重点警示）
1. **误读 A（严重）**：把 90 天规则理解为「所有订单业务数据超过 90 天必须删除」→ 会导致**误删订单号/金额/状态/财务凭证**，破坏业务与对账、违反法定留存。
2. **误读 B**：把 90 天当作「平台强制我们从数据库物理删除」→ 实际可能是「不应继续用于营销/画像、需去标识化或停止处理」，删除/去标识化的**方式**需按原文。
3. **误读 C（起算点）**：本项目当前 `retention_expire_at = collected_at + 90d`（PII 入库时间）。若原文起算点应为**订单完成/发货/签收**，则实现口径偏差。
4. **误读 D（跨境传输）**：台湾 PDPA 对跨境传输有单独要求；90 天保留≠跨境传输合规，二者不可混淆。

### 3.3 QA 复核意见（对 P2-002 当前口径）
- P2-002 文档已**正确声明** 90 天仅用于**买家 PII（姓名/电话/地址）**的删除/去标识化，**不删除全部订单业务数据**，并把 `PII_RETENTION_DAYS` 设为可配置（默认 90）。→ **方向正确，避免了误读 A**。
- 但**官方原文仍缺失**，起算点采用「入库时间」属**假设**（可能误读 C）。→ 在原文确认前，**不得对真实台湾买家 PII 开启自动物理删除/去标识化的生产调度**。

### 3.4 必须补测/补证项
1. **官方原文**：Platform/CTO 用已登录开发者账号取得 90 天条款原文，回填 **URL + 条款号 + 截图**，明确：适用对象、起算点、例外、处置方式（删除 vs 去标识化 vs 停止处理）。
2. **起算点对齐**：按原文调整 `collected_at` 语义或改为「订单完成/发货时间」，并补边界测试（第 89/90/91 天）。
3. **处置方式对齐**：确认官方要求「删除」还是「去标识化」，据此确定 `PII_CLEANUP_MODE` 默认值。
4. **跨境传输/数据本地化**：法务确认（本文不含法律意见）。
5. **合规签字**：法务/DPO 对最终策略书面确认。

---

## 4. 可运行 / 待运行测试清单（真实现状复跑记录）

### 4.1 已可运行（本轮真实复跑，2026-12-05，Python 3.11.6 / pytest 8.3.4）

| 命令 | 结果 |
|---|---|
| `cd backend && python -m pytest` | **48 passed, 3 skipped**（`3 skipped` = `test_integration_infra` 需真实 MySQL/Redis/Worker） |
| `cd backend && python -m pytest tests/test_pii_compliance.py -q` | **9 passed** |
| `python -m pytest qa -q` | **93 passed**（含 Phase2 新增 `test_phase2_pii_security.py` 12 项） |
| `python -m pytest platform/crossborder_oauth/tests -q` | 26 passed（回归，未受影响） |
| `docker compose -f docker-compose.yml config --quiet`（缺密钥环境） | **exit 1（fail-fast，DEP-1 已修复）** |
| `docker compose -f docker-compose.yml config --quiet`（提供三密钥） | **exit 0** |

**QA 新增可运行矩阵**：`qa/test_phase2_pii_security.py`（13 项）覆盖 M1/M2/M3(默认脱敏已修复)/M4/M5/M6/M7/M8/M9/M10/M11/M12/M13/M14/M15/M17；Local/Cross Border 双店铺加密落库参数化（D1）。

### 4.2 待运行 / 待验证（不得计入通过）

| # | 待运行/待测 | 前提 | 归属 |
|---|---|---|---|
| P1 | 真实 MySQL 8：`alembic upgrade head`(→0005) + 落库后 `buyer_*` 为密文（at-rest） | Docker+MySQL | Backend/QA |
| P2 | Celery Beat 真实触发 `app.tasks.pii_cleanup`（>90 天边界、批量上限、并发、失败重试/告警；**须 `PII_CLEANUP_ENABLED=true` + `PII_LEGAL_ACK`，否则默认禁用 no-op**） | Redis+Worker + 法务确认 | Backend/QA |
| P3 | ~~默认脱敏修正回归（`masked=True` 默认）~~ **已修复(P2-FIX-01)**：默认 `masked=True`，`test_default_read_masked_true` + backend 2 项回归通过 | — | ✅ 已解决 |
| P4 | Local Shop vs Cross Border Shop：Sandbox 字段/权限差异 | Partner App/Sandbox | Platform/QA |
| P5 | 日志/Prompt/MCP/审计 全链路 PII 泄漏扫描（注入合成 PII） | 端到端环境 | QA |
| P6 | 导出/删除 API 的角色级鉴权 + 二次确认 + 审计 | API 实现 | Backend/QA |
| P7 | 物流标签内容级禁存（抓包/落盘，而非仅列名） | 订单/物流流程 | Backend/QA |
| P8 | 官方 90 天原文 + 法务确认 | Platform/CTO/法务 | Platform |

---

## 5. 安全 / 合规审查发现与 Blocker（分级）

分级：**Blocker（生产上线前必须解决）> High > Medium > Low**。

| ID | 发现 | 等级 | 要求 |
|---|---|---|---|
| **CMP-1** | **90 天规则适用范围官方原文缺失**（SPA 空壳、shopee.tw 不可达）；起算点采用「入库时间」属假设。 | **Blocker（合规）** | Platform/CTO 回填官方原文 URL+条款号；法务书面确认；确认前**不得**对真实台湾买家 PII 开启自动删除/去标识化的生产调度。 |
| **CMP-2** | 跨境数据传输/数据本地化/当事人同意记录未评估。 | Blocker（合规） | 法务/DPO 出具意见；必要时补同意记录与跨境传输告知。 |
| **SEC-P1** | ~~默认脱敏不满足~~ **已修复（P2-FIX-01）**：`get_by_order` 默认 `masked=True`；明文路径需 `owner/admin + purpose + 审计`（审计不含明文）。 | ~~High~~ **已解决** | 已回归：`qa/test_phase2_pii_security.py::test_default_read_masked_true` + backend `test_default_masked_true`/`test_raw_pii_requires_role_and_purpose_with_audit`。 |
| **SEC-P2** | PII 服务无 HTTP API / 无**角色级**授权；导出/删除（数据主体权利）当前任意租户内用户可经 Service 触发。 | High | 暴露 API 时强制 owner/admin 或专门角色 + 二次确认 + 强审计；导出限本人/合法请求。 |
| **VER-1** | 真实 MySQL 8 落库/加密列 at-rest、Celery Beat 真实触发均未验证（无 Docker/Redis/Worker）。 | High（验证缺口） | 具备环境后补 P1/P2；不得计为通过。 |
| **SEC-P3** | 物流标签「禁存」仅列名启发式（awb/waybill/label 等），`extra_json`/BLOB 等间接承载无法覆盖。 | Medium | 增内容级校验/代码评审规则/落盘扫描。 |
| **SEC-P4** | PII 加密轮换依赖 `CREDENTIAL_ENCRYPTION_OLD_KEYS`；若未配置旧钥，轮换后历史 PII 无法解密（清理亦失败）。 | Medium | 轮换前确保 OLD_KEYS 覆盖；补轮换实测。 |
| **OPS-1** | 清理批量上限 500/日、无积压/失败告警；大积压可能滞后于 90 天期限。 | Medium | 增积压监控与告警；必要时调批量/并发。 |
| **MODEL-1** | 未建模 `shop_type`（Local/Cross Border），双店铺类型差异无法在数据层区分。 | Medium（待验证） | 增加 `shop_type` 并按类型参数化保留策略（结合 §2）。 |
| **LOW-1** | 去标识化保留 `external_order_id/region/status`；若外部订单业务数据含 PII 可能再识别。 | Low | 明确订单业务数据不含 PII 的边界；评审关联面。 |
| **LOW-2** | `region` 固定默认 `TW`，跨境店铺可能非 TW。 | Low | 以真实店铺区域覆盖，勿硬依赖默认。 |

> **发布判定（数据保护门）：当前不通过（仅余合规阻断）。** 代码级 PII 加密/租户隔离/审计/清理/**默认脱敏**机制可用且 QA 复核通过；**SEC-P1（默认脱敏）已修复（P2-FIX-01：默认 `masked=True`，明文需 role+purpose+审计）**；仍余 **CMP-1（官方 90 天原文与法务确认）+ CMP-2（跨境/本地化）为合规 Blocker**，须补证后方可对真实台湾买家 PII 上线。

---

## 6. 残余风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 90 天口径误读导致误删订单业务数据 | 业务/财务/合规 | 仅清理 `order_buyer_pii` PII 字段；订单业务数据分表保留；官方原文确认前不生产调度 |
| 默认明文读取 | PII 泄露到前端/Agent/日志 | 默认脱敏 + 权限化解敏 + 全链路泄漏扫描 |
| 无真实中间件验证 | 生产迁移/清理行为异常 | 具环境补跑，落库密文断言 + Beat 触发验证 |
| 双店铺类型差异 | 字段/权限不匹配 | 建模 shop_type + Sandbox 分别联调 |
| 数据主体请求越权 | 违规导出/删除 | 角色级授权 + 二次确认 + 审计 |

---

## 7. SEC-P2 测试矩阵（PII 导出/删除 API，**待实现**）

> 依据：CTO **P2.5-004** 设计（[`P2_SECURITY_REVIEW.md`](P2_SECURITY_REVIEW.md) §1–§7、[ADR-0003](ADR/0003-pii-dsr-approval-design.md)）。
> **状态声明：本轮只出测试矩阵/待运行清单，API 尚未实现；下表全部为「待实现（Pending）」——未运行、不得声称通过。**
> 复用既有单测基建：`ApprovalService`/`ApprovalGuard`/`AuditService`/`TenantScopedRepository`/`PiiService`/`exception_handlers`（不重复造轮子）。
> 图例：优先级 P0（安全门禁，必须）/ P1（重要）/ P2（增强）；状态 `⏳待实现`（本轮统一）。

### 7.1 端点与用例基线（矩阵前置）
- 端点（见 P2_SECURITY_REVIEW §1）：`POST /api/v1/pii/export`、`POST /api/v1/pii/delete`、`POST /api/v1/pii/requests/{approval_id}/execute`、`GET /api/v1/pii/requests[?limit&cursor]`、`GET /api/v1/pii/requests/{approval_id}`、`POST /api/v1/pii/confirm-token`。
- 鉴权：`require_role("owner","admin")` + `get_tenant_context`（org 仅来自 JWT）；错误码：400/401/403/404/409/422/429/500-503(`audit_failed`)。
- 测试夹具（待实现时搭建）：内存 SQLite + `dependency_overrides(get_db)`；`encode_hs256` 签发不同 role/org 的 JWT；Fake Redis（`SET NX`）；`AuditService.record` 可被 monkeypatch 抛错以测 fail-closed；可控时钟测 token 过期。

### 7.2 SEC-P2 测试矩阵（10 项）

| ID | 测试项 | 优先级 | 前置条件 | 预期结果 | 状态 |
|---|---|---|---|---|---|
| **SP2-M01** | owner/admin 允许 | P0 | owner/admin JWT（同租户）；有效 `Idempotency-Key`+`confirm_token`+`reason`+`step_up`（删除另加后缀） | `POST /pii/export`/`/pii/delete` → **202**，返回 `request_id`+`approval_id`+`status=pending`；审批通过后 execute → 200 摘要（无明文） | ⏳待实现 |
| **SP2-M02** | operator/viewer 拒绝 | P0 | operator/viewer JWT（同租户） | 发起/审批/执行均 **403**（`forbidden`）；仅「读状态」允许（脱敏） | ⏳待实现 |
| **SP2-M03** | 跨租户隔离（403/404 可区分） | P0 | orgA 的 JWT 访问 orgB 资源 | 按 `approval_id`（id）→ **403**；按 `external_order_id`（订单）→ **404**（不泄露存在性）；无跨租户数据/元数据泄漏 | ⏳待实现 |
| **SP2-M04** | maker-checker 审批（申请人≠审批人） | P0 | 申请人创建审批单；另一 owner/admin 审批 | 申请人自审批 → **403**；非申请人 owner/admin approve → 状态 approved；**缺审批**直接 execute → **403**（`ApprovalGuard`）/`approval_required`；动作/对象不匹配拒绝 | ⏳待实现 |
| **SP2-M05** | 二次确认 token 校验 | P0 | 签发一次性 `confirm_token`（绑定 user+org+action+order，TTL≈5min） | 缺失/过期/篡改/绑定不匹配 → **400/403** 且写 `pii.access_denied`；一次性重复使用拒绝；删除需 `confirm_order_suffix` 匹配后 4 位否则 400 | ⏳待实现 |
| **SP2-M06** | 幂等（同幂等键不重复执行） | P1 | 同一 `Idempotency-Key` 并发/重复提交（Fake Redis SET NX） | 仅首次创建 approval（202）；重复请求返回**同一** `approval_id`（不重复创建/执行）；TTL 24h；不同 key → 新 approval | ⏳待实现 |
| **SP2-M07** | 限流（超阈 429） | P1 | 同一 `org_id+user_id` 单位时间超阈值（建议 10/h，Redis 计数） | 超过阈值 → **429**（`rate_limited`）；未超阈正常；限流不误伤其他用户/租户 | ⏳待实现 |
| **SP2-M08** | 审计事件齐全且不含明文 | P0 | 完成一次 export 与一次 delete 全流程 | 存在 `pii.export_requested`/`delete_requested`/`export_executed`/`delete_executed`（+拒绝时 `pii.access_denied`）；detail 经 `sanitize_detail`，**不含姓名/电话/地址/授权码明文** | ⏳待实现 |
| **SP2-M09** | 审计写入失败 → fail-closed | P0 | monkeypatch `AuditService.record` 抛错 | 端点**拒绝执行** PII 操作并返回 **500/503 `audit_failed`**；**不出现“先执行后补审计”**；PII 数据未被导出/删除（DB 状态不变） | ⏳待实现 |
| **SP2-M10** | 明文 PII 不入普通日志、默认脱敏 | P0 | 注入合成 PII；开启日志捕获；默认读取路径 | 普通日志/Prompt/MCP 响应/HTTP 响应均**不含明文 PII**（`scan_for_secrets`/自定义 PII 扫描为空）；默认 `masked=True`；明文仅受控一次性下载（短 TTL、需登录态），且审计记录 `masked=False`+purpose | ⏳待实现 |

> 说明：SP2-M01/M04/M08 可在 API 未实现前，先以 **Service 层**（`ApprovalService` + `ApprovalGuard` + `PiiService`）建“编排单测”预跑；但**端点级**验收（状态码/错误码/幂等/限流）必须待 API 实现后进行，当前不勾选通过。

### 7.3 与 CTO §五 8 项覆盖映射

| CTO §五 项 | 对应矩阵 | 覆盖说明 |
|---|---|---|
| 1 端点契约（请求/响应/错误码/幂等键/分页） | SP2-M01/M06 + 7.1 | 端点存在性、202 结构、错误码、Idempotency-Key、分页 |
| 2 授权（owner/admin vs operator/viewer 403；跨租户 403/404） | SP2-M01/M02/M03 | 角色授权矩阵 + 租户隔离 |
| 3 二次确认（confirm token + reason + step-up） | SP2-M05 | token 一次性/过期/绑定；删除后缀确认 |
| 4 maker-checker 审批（申请人≠审批人） | SP2-M04 | 自审批 403、缺审批拒绝、动作/对象匹配 |
| 5 幂等 + 限流 | SP2-M06/M07 | Redis SET NX 幂等；org+user 限流 429 |
| 6 审计事件 + 审计失败 fail-closed | SP2-M08/M09 | 事件齐全无明文；record 抛错 → 拒绝执行 500/503 |
| 7 明文 PII 不入普通日志（受控路径+审计） | SP2-M10 | 日志/响应/Prompt/MCP 扫描 + 默认脱敏 |
| 8 数据流图 + 任务拆分 + ADR | §7.2 基线 + 引用 | 数据流/任务拆分/ADR 见 P2_SECURITY_REVIEW §4/§7、ADR-0003（本矩阵据此设计） |

### 7.4 待运行清单（全部 Pending，不得计入通过）
- SP2-M01 ~ SP2-M10（API 实现后逐项补齐真实 pytest 用例并运行；建议新建 `qa/test_sec_p2_pii_api.py`，待 API 落地）。
- 真实压测限流（并发/窗口边界）、幂等并发竞态、step-up/一次性下载真实存储方案 → 待实现/待确认（见 P2_SECURITY_REVIEW §8）。

---

## 8. 交付物

- 本文档：`docs/QA_STRATEGY_PHASE2.md`（PII 安全测试矩阵 + 双店铺矩阵 + 90 天规则合规复核 + 可运行/待运行清单 + **SEC-P2 测试矩阵** + 分级 Blocker）。
- QA 可运行矩阵：`qa/test_phase2_pii_security.py`（13 项，已真实通过）。
- 复用：`backend/tests/test_pii_compliance.py`（回归通过）；`qa/test_docker_deploy.py` 更新为校验 compose 密钥 fail-fast（DEP-1 已修复）。
- SEC-P2 测试矩阵：本文 §7（10 项，**全部待实现**，待 API 落地后补真实用例）。
- 运行记录：见 §4.1（真实命令与结果）。

---

## 9. P2.6-002 QA 自动化覆盖（本期新增，已真实运行）

> 任务：P2.6-002-08（QA）。新增 `qa/test_p2_6_002_*.py`（5 文件 / 27 项，全部真实通过），
> 复用 `platform/crossborder_oauth`、`PlatformCredentialService`、`TokenRefreshService`、`ApprovalService`、`TenantScopedRepository`，不重复造轮子。

| 维度（契约/CTO §五） | QA 文件 | 说明 |
|---|---|---|
| ①⑨ SEC-1 Membership 实时校验（禁用/退组/角色降级旧 JWT 立即失效、缓存不残留、JWT role 不可信、伪造头忽略） | `qa/test_p2_6_002_membership.py`（7） | API 级 + 缓存失效断言 |
| ② Store.shop_type Migration（升级 unknown / downgrade 删列保数据 / 元数据默认） | `qa/test_p2_6_002_lifecycle_migration.py`（2/5） | SQLite 替身真实执行 Alembic 0006 |
| ③ OAuth State/Callback（Mock 全流程、重放/过期/篡改/跨租户拒绝） | `qa/test_p2_6_002_oauth.py`（6） | authorize 仅返回 state；callback 建 Store |
| ④ Token 加密落库（库内密文 / ORM 明文 / 响应无明文） | `qa/test_p2_6_002_oauth.py` + `qa/test_p2_6_002_leak.py` | at-rest 密文断言 |
| ⑤ Token 刷新（锁互斥、并发不覆盖旧→新、失效置 EXPIRED、退避） | `qa/test_p2_6_002_refresh.py`（5） | 内存锁/状态 + FakeRefresher |
| ⑥ 解绑后凭证不可用 | `qa/test_p2_6_002_lifecycle_migration.py`（3/5） | `CredentialUnusableError` + 审计 |
| ⑦ 跨租户 403 / 不存在 404 | 上述 lifecycle + membership | 归属校验 |
| ⑧ Secret/Token 泄露扫描（响应/日志/错误/DTO 不含明文） | `qa/test_p2_6_002_leak.py`（4） | 脱敏/掩码/错误信息 |
| ⑨ 旧 JWT 权限降级 | `qa/test_p2_6_002_membership.py` | 同一旧 JWT 下次请求即时降级 |

- 同时修复 SEC-1 引入的既有 qa 漂移：`qa/test_phase1_tenant_auth.py` / `qa/test_phase1_audit_approval.py` 夹具补种 `organization_members(ACTIVE)`（未删除任何用例）。
- 真实结果：`pytest qa -q` → **121 passed**；`pytest backend` → **101 passed, 3 skipped**。
- **NOT VERIFIED**：真实 MySQL8（SQLite 替身）、真实 Redis 锁/幂等、Celery Beat 真实触发、真实 Shopee OAuth/Token 刷新/revoke（Mock）。
