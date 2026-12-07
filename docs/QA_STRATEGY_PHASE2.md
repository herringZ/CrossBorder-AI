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
> **状态声明（更新，P2.6-003）：API 已实现（`backend/app/api/pii.py`），SP2-M01~M10 已有真实可运行测试并全部通过——见 §10「P2.6-003 QA 落地结果」。** 下表 §7.2 为**设计期矩阵（历史）**，端点形态以 P2.6-003 冻结契约为准（`/api/v1/pii/export-requests`、`.../deletion-requests`，创建 201），与下方历史 202 形态不同；以 §10 为准。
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

---

## 10. P2.6-003 SEC-P2 QA 落地结果（SP2-M01~M10 + reviewer F1~F7，QA-OWNED，已真实运行）

> 任务：**P2.6-003 QA（SP2-M01~M10 测试与全量回归）**。新增 `qa/test_sec_p2_pii_api.py`（**47 项：46 passed + 1 POSIX-only skip**），
> 独立复核 `docs/P2_6_003_004_CONTRACT.md` §1/§3 与 CTO 任务书列出的 12 项控制点，并**对齐 reviewer needs_revision 的 F1~F7 修复后正确行为**
> （不硬编码旧行为）。复用既有 `ApprovalService`/`ApprovalGuard`/`AuditService`/`PiiService`/`TenantScopedRepository`，**不重复造轮子**；
> API 全链路经 FastAPI `TestClient`，内存 SQLite + 合成 PII，**未删除任何既有用例**。

### 10.1 SP2-M01~M10 映射与覆盖（真实断言）

| ID | 控制点（CTO 任务书） | 关键测试（`qa/test_sec_p2_pii_api.py`） | 状态 |
|---|---|---|---|
| **SP2-M01** | 未授权 / 角色授权矩阵 | `test_sp2_m01_no_token_401`、`_owner_can_create_export_pending`、`_admin_can_create_deletion_pending`、`_operator_create_forbidden_403`、`_viewer_create_forbidden_403`、`_operator_confirm_forbidden_403`、`_operator_read_status_allowed_but_masked` | ✅ |
| **SP2-M02** | 跨租户隔离（403/404 不泄露） | `test_sp2_m02_cross_tenant_store_create_403`、`_cross_tenant_get_by_id_403`、`_cross_tenant_order_404_no_leak` | ✅ |
| **SP2-M03** | 越权导出 | `test_sp2_m03_operator_export_create_forbidden`、`_viewer_export_create_forbidden`、`_operator_download_forbidden`、`_cross_tenant_export_403` | ✅ |
| **SP2-M04** | 越权删除 | `test_sp2_m04_operator_delete_create_forbidden`、`_viewer_delete_create_forbidden`、`_operator_delete_confirm_forbidden`、`_cross_tenant_delete_403`、`_owner_delete_happy_path_purges` | ✅ |
| **SP2-M05** | 自审批（maker-checker）+ token 绑定发起人（F5） | `test_sp2_m05_self_approval_forbidden_and_audited`（403 + `pii.access_denied`）、`_confirm_without_approval_403`（`approval_required`）、`_other_admin_approval_allows_execution`、`_delete_self_approval_forbidden`、`_confirm_token_bound_to_initiator_rejects_other_user`（**F5**：他人持发起人 token → 拒绝、DSR 未完成） | ✅ |
| **SP2-M06** | 重复提交幂等 | `test_sp2_m06_repeat_create_same_idempotency_same_dsr`、`_different_idempotency_new_dsr`、`_repeat_delete_same_idempotency_same_dsr` | ✅ |
| **SP2-M07** | 重复确认 / 终态不可变 / 状态机（F4） | `test_sp2_m07_state_machine_pending_approved_completed`（**F4**：审批后 GET=approved，confirm→completed）、`_repeat_confirm_completed_idempotent_200`、`_confirm_executing_conflict_409`、`_failed_terminal_conflict_409` | ✅ |
| **SP2-M08** | 导出过期 / 导出文件受控（F2） | `test_sp2_m08_expired_confirm_token_403`、`_expired_download_token_403`、`_export_file_in_restricted_dir_cleaned_on_expiry`（**F2**：受限目录、过期清理不滞留）、`_export_file_mode_0600`（POSIX 0600；Windows skip） | ✅（0600 见 §10.3） |
| **SP2-M09** | 下载二次鉴权 | `test_sp2_m09_owner_download_once_then_invalidated`（200→二次 403、TTL≤15min）、`_download_wrong_token_403`、`_download_before_confirm_conflict_409`、`_cross_tenant_download_403`（+ M03 operator 403） | ✅ |
| **SP2-M10** | 审计 fail-closed（F3）/ AUD-1 语义（F1）/ PII 明文泄露 | `test_sp2_m10_audit_failure_failclosed_on_create`、`_on_confirm_no_execute`、`_success_audit_failure_no_orphan_failclosed`（**F3**：成功审计失败→503、无孤儿明文文件、不执行导出）、`_aud1_grant_script_semantics`（**F1**：无 `crossborder.*` UPDATE/DELETE 库级授权、audit_logs 仅 SELECT/INSERT、账号分离、DBA 可篡改）、`_audit_service_no_mutation_api`、`_no_pii_plaintext_in_responses_audit_result_logs`、`_download_audit_written_once` | ✅ |
| **F6 限流** | 按 (org,user) 限流 429（reviewer 加固项） | `test_sp2_f6_rate_limit_429_per_org_user`（**F6**：超阈 → 429 `rate_limited`，不误伤其他用户） | ✅ |

> 覆盖核对：任务书 12 项控制点（未授权/跨租户/越权导出/越权删除/自审批/重复提交/重复确认/导出过期/下载二次鉴权/审计写入失败/审计 UPDATE-DELETE 被拒/PII 泄露）**全部落到真实断言**；并覆盖 reviewer 加固项 F1/F2/F3/F4/F5/F6（F7=迁移列 NOT NULL 属 backend 迁移层，见 §10.3）。无占位/无空壳。

### 10.2 真实运行结果（复跑证据，P2.6-003 修复后）

| 命令 | 结果 |
|---|---|
| `backend\.venv\Scripts\python.exe -m pytest qa -q` | **166 passed, 2 skipped**（168 收集；既有 120 passed + 新增 46 passed；2 skip = docker CLI 缺失 1 + 0600 POSIX-only 1；无删除） |
| `cd backend ; .\.venv\Scripts\python.exe -m pytest -q` | **170 tests → 167 passed, 3 skipped, 0 failed, 0 error**（JUnit 统计） |
| `... -m pytest qa/test_sec_p2_pii_api.py -q` | **46 passed, 1 skipped**（0600 POSIX-only skip） |

### 10.3 NOT VERIFIED（如实标注，不计通过）

- **真实 MySQL 8 / Redis / Celery**：DSR API、审计、下载均以**内存 SQLite**替身验证；限流用**进程内 InMemory 计数器**；真实中间件（MySQL8/Redis/Celery）运行 **NOT VERIFIED**（本机无 Docker/Redis）。
- **AUD-1 DB GRANT 真实执行/篡改被拒**：仅以 `backend/alembic/audit_grants.sql` **语义静态断言**（无 `crossborder.*` 级 UPDATE/DELETE、audit_logs 仅 SELECT/INSERT、账号分离、DBA 可篡改）；**真实 MySQL 8 权限与 `UPDATE/DELETE audit_logs` 被拒 NOT VERIFIED**。
- **导出文件 0600 权限位**：`test_sp2_m08_export_file_mode_0600` 仅在 POSIX 断言精确 0600；**Windows 不强制 POSIX 模式位 → 0600 NOT VERIFIED on Windows**（本机为 Windows；目录 0700 与过期清理行为已断言）。
- **F7（0007 迁移 reason/requested_by_user_id NOT NULL）**：属 backend 迁移层，SQLite 替身不校验 DB NOT NULL 约束语义，**迁移约束真实执行 NOT VERIFIED**（本任务不强制，由 backend 迁移验收）。
- 导出文件真实落盘加密/异地存储、一次性下载 token 的真实分布式存储：以本地临时文件 + DB hash 验证，**生产存储方案 NOT VERIFIED**。

---

## 11. P2.6-004 能力驱动 Shopee Adapter QA 落地结果（Mock 全场景，QA-OWNED，已真实运行）

> 任务：**P2.6-004 QA（Adapter Mock 全场景与全量回归）**。新增 `qa/test_p2_6_004_shopee_adapter.py`（**51 项，全部通过**），
> 独立复核 `docs/P2_6_003_004_CONTRACT.md` §2 + ADR-0004，自建 QA 夹具（不复制 backend 单测组织），
> 全部内存 Mock 客户端执行、**无网络**；**未删除任何既有用例**。

### 11.1 场景覆盖矩阵（契约 §2.6 必需，逐项真实断言）

| 场景（契约 §2.6） | 关键测试（`qa/test_p2_6_004_shopee_adapter.py`） | 状态 |
|---|---|---|
| 签名 | `test_signature_shop_base_string`、`_merchant_and_public_base_string`、`_requires_token_and_shopid`、`_hmac_sha256_independent_vector`（独立 HMAC 计算）、`_signed_query_contains_partner_timestamp_sign_and_extra`、`test_adapter_request_records_signed_query_and_params` | ✅ |
| 请求参数 | `test_request_params_passed_through`（offset/page_size/item_status/订单时间窗字段真实进入请求） | ✅ |
| 分页 | `test_pagination_three_pages`（more/next_offset/total_count）、`test_product_page_size_bounds`、`test_order_time_range_15_day_boundary` | ✅ |
| 业务错误 | `test_map_error_semantics`（12 类错误码参数化 → 语义异常）、`test_map_error_ok_is_noop` | ✅ |
| Token 失效 | `test_token_invalid_fail_closed` | ✅ |
| 限流 | `test_rate_limit_retried_then_success`、`test_rate_limit_exhausted_raises`、`test_retry_backoff_delay_for_capped` | ✅ |
| 超时 | `test_timeout_transient_exhausted_raises`（TransientError=超时/抖动） | ✅ |
| 重试 | `test_rate_limit_retried_then_success`（精确 2 calls/1 sleep）、`test_resilient_call_nontransient_error_not_retried`、`_backoff_delay_for_capped` | ✅ |
| 不支持能力 | `test_write_capabilities_disabled_fail_closed`、`test_write_methods_absent_phase3_not_entered`、`test_registry_unverified_fail_closed`、`test_registry_scope_not_granted_fail_closed`、`test_registry_region_restriction_metadata_driven` | ✅ |
| Local/CB 差异 | `test_local_and_cb_same_interface_same_structure`、`test_local_support_does_not_imply_cb`、`test_no_shop_type_branch_in_source`（静态：base/services/local/cb 无 `if shop_type`） | ✅ |
| 凭证缺失 | `test_access_token_missing_fail_closed`、`test_partner_key_missing_fail_closed`、`test_token_invalid_fail_closed` | ✅ |
| Secret 泄露检测 | `test_no_secret_leak_in_results_auth_and_reprs`（page/auth/AccessTokenRef/ToolCredential/StoreToken repr）、`test_exception_no_secret_leak`、`test_shop_authorization_context_repr_safe`、订单 PII 默认脱敏 `test_order_pii_masked_by_default` | ✅ |
| 订单 PII 需审批 | `test_order_pii_requires_approval_fail_closed`、`test_capability_set_require_pii_gate` | ✅ |
| Mock≠真实联调 | `test_real_platform_status_not_verified_and_mock_marker`、`test_responses_marked_mock` | ✅ |

### 11.2 真实运行结果（复跑证据）

| 命令 | 结果 |
|---|---|
| `backend\.venv\Scripts\python.exe -m pytest qa -q` | **217 passed, 2 skipped**（219 收集；既有 166 passed + 新增 51 passed；2 skip 不变；无删除） |
| `cd backend ; .\.venv\Scripts\python.exe -m pytest -q` | **170 tests → 167 passed, 3 skipped, 0 failed, 0 error**（JUnit 统计） |
| `... -m pytest qa/test_p2_6_004_shopee_adapter.py -q` | **51 passed** |

### 11.3 NOT VERIFIED（如实标注，不计通过）

- **真实 Shopee Open Platform = NOT VERIFIED**：无 Partner Key / 未联调；本文件全部经 `MockShopeeClient`（内存替身）执行，**Mock 通过 ≠ 真实联调通过**。响应带 `mock:true` / `MOCK_MARKER`，`REAL_PLATFORM_STATUS="NOT_VERIFIED"`。
- **真实限流 QPS / retry_after / 错误码明细**：官方 `rate_limit=[0,0,0]` 未公布 → 重试/退避按 Mock 注入验证，真实退避参数 **NOT VERIFIED**。
- **真实 HTTP 客户端 / 网络超时**：本批未接真实 HTTP（Mock 以注入异常模拟超时）；真实网络超时/5xx 行为 **NOT VERIFIED**。
- **真实 MySQL8/Redis/Celery**：本线纯 Adapter（无 DB/网络）**NOT VERIFIED**（本机无 Docker）。

---

## 附：P2.6-003/004 CTO 收口补充测试（2026-12-07）

收口新增自动化用例（全部真实执行；内存 SQLite + Mock，无网络/真实平台）：

- **N1（P2.6-003 删除审计顺序）**：backend `tests/test_pii_dsr_api.py` +4、qa `test_sec_p2_pii_api.py` +4 —— 删除成功（started+executed）、删除失败（started+failed、无 executed）、成功审计失败回滚（503、未删除）、重复确认幂等 + 终态不可变（409）。
- **L1（重试错误包络）**：backend `tests/test_shopee_adapter.py` +3、qa `test_p2_6_004_shopee_adapter.py` +2 —— 官方错误包络 rate_limit/transient 进入统一重试、非可重试错误单次抛出。
- **L2（Mock 凭证脱敏）**：backend +2、qa +1 —— calls 记录无明文 access_token/Secret，非敏感参数与 sign 仍可验证。
- **L3（能力授权门控）**：backend +4、qa +2 —— granted_capabilities 参与 fail-closed 交集、不可越权升级、Local/CB 元数据差异。

**真实执行结果（Python 3.13.16；3.12 不可用=NOT VERIFIED）**：backend **180 passed / 3 skipped**；qa **226 passed / 2 skipped**。
**NOT VERIFIED**：真实 Shopee Open Platform、真实 MySQL8/Redis/Celery、AUD-1 真实 GRANT 执行、0600 POSIX、Python 3.12。

---

## 12. P2.6-BIZ 只读业务 API 测试覆盖（Backend 自测，已真实运行）

> 任务：P2.6-BIZ（商品/订单/库存只读 Service + REST）。新增 `backend/tests/test_biz_api.py`（**26 项，全部通过**），
> 内存 SQLite + `MockShopeeClient`（无网络）；**未删除任何既有用例**。QA 侧独立用例可在后续批次增补（本批 Backend 主责实现 + 单测）。

### 12.1 场景覆盖矩阵（对照任务验收要求，逐项真实断言）

| 验收要求 | 关键用例（`backend/tests/test_biz_api.py`） | 状态 |
|---|---|---|
| 正常查 / 分页 | `test_products_list_and_pagination`、`test_inventory_list` | ✅ |
| 状态筛选 | `test_products_status_filter_passed_to_adapter`（断言 item_status 进入 Adapter 请求参数） | ✅ |
| 名称或 ID 过滤 | `test_products_item_id_filter`、`test_products_keyword_name_filter` | ✅ |
| 商品详情 / 不存在 | `test_product_detail`、`test_product_detail_not_found_404` | ✅ |
| 订单列表 / 时间窗（≤15 天） | `test_orders_list_within_window`、`test_orders_time_range_over_15_days_422` | ✅ |
| 订单详情 PII 脱敏 / 不存在 | `test_order_detail_pii_masked`、`test_order_detail_not_found_404` | ✅ |
| 库存详情 / SKU 查询 | `test_inventory_item`、`test_inventory_by_sku_and_not_found` | ✅ |
| 店铺不存在 404 | `test_store_not_found_404` | ✅ |
| 跨租户拒绝 403 | `test_cross_tenant_store_forbidden_403` | ✅ |
| 店铺未授权 409 | `test_store_not_authorized_409` | ✅ |
| ID 越权（跨店/不存在 404） | `test_product_detail_not_found_404`、`test_order_detail_not_found_404` | ✅ |
| 凭证失效 401 | `test_credential_revoked_401` | ✅ |
| 能力未授予 403 | `test_capability_not_granted_order_403` | ✅ |
| 未验证 403 | `test_capability_unverified_403` | ✅ |
| 禁用 403 | `test_capability_disabled_403` | ✅ |
| 限流 429 | `test_upstream_rate_limit_429` | ✅ |
| 超时 503 | `test_upstream_timeout_503` | ✅ |
| Secret 不泄露 | `test_no_secret_leak_in_responses` | ✅ |
| 只读（无写能力）/ 未认证 / 参数校验 | `test_write_methods_absent`（POST/PUT/DELETE/PATCH→405）、`test_products_require_auth_401`、`test_products_page_size_validation` | ✅ |

### 12.2 真实运行结果（复跑证据）

| 命令 | 结果 |
|---|---|
| `cd backend ; .\.venv\Scripts\python.exe -m pytest tests/test_biz_api.py -q` | **26 passed** |
| `cd backend ; .\.venv\Scripts\python.exe -m pytest` | **215 passed, 3 skipped** |
| `.\.venv\Scripts\python.exe -m pytest qa` | **235 passed, 2 skipped**（无回归） |

### 12.3 NOT VERIFIED（如实标注，不计通过）

- **真实 Shopee Open Platform / 数据 API / 限流 QPS / 错误码明细**：Mock 客户端执行，**NOT VERIFIED**。
- **真实 MySQL8 / Redis / Celery / Python 3.12**：本机无 Docker、仅 Python 3.13.16 -> **NOT VERIFIED**。
- **未脱敏订单 PII 与访问审计**：BIZ 只读 API 一律默认脱敏、不写读审计；受控明文需走 P2.6-003 审批流（本批不接入）。

---

## 13. QA 全量测试矩阵 + 回归（P2.6-005 / BIZ / 006，QA-OWNED，已真实运行）

> 任务：t5「QA：全量测试矩阵 + 回归（P2.6-005/BIZ/006）」。QA 侧**独立**编写测试（不复用实现方用例、不删除任何既有用例），
> 只改 `qa/**` 与本文档。内存 SQLite + `MockShopeeClient` + 本地 Fake 业务 API（无真实网络/中间件）。
> 新增文件（QA 独立用例）：
> - `qa/test_p2_6_biz_read_api_qa.py` —— 商品/订单/库存**只读 REST API** 独立安全矩阵（**43 项**）。
> - `qa/test_p2_6_005_deletion_txn_qa.py` —— OBS-1 删除流程事务一致性**独立回归锁**（**8 项**）。
> - `qa/test_p2_6_mcp_readonly_qa.py` —— MCP 只读工具**静态/AST 安全断言**（backend venv，**10 项**）。
> - `qa/verify_p2_6_mcp_readonly.py` —— MCP 只读工具**功能独立验证**（mcp venv，**19/19 checks**）。

### 13.1 覆盖矩阵（任务要求维度 → 独立断言，逐项真实运行）

| 要求维度 | 关键独立用例 | 状态 |
|---|---|---|
| **租户隔离** | `test_stores_list_tenant_scoped`（stores 列表仅本 org）、`test_cross_tenant_get_store_403`、跨租户 products/orders/inventory 均 403 | ✅ |
| **越权（改 store_id/商品/订单/SKU）** | `test_store_not_found_404`、`test_product_not_found_404`、`test_order_not_found_404`、`test_sku_not_found_404`、`test_product_id_cannot_be_redirected_across_store`、`test_cross_tenant_*_403`（改 URL store_id 到他人店 → 403，不串店/不泄露存在性） | ✅ |
| **脱敏** | `test_order_detail_pii_masked_no_plaintext`（姓名/电话/地址占位符 `***MASKED***`，响应体无明文）、`test_orders_list_has_no_pii_fields`（列表仅 order_sn/status） | ✅ |
| **Secret 不泄露** | BIZ `test_no_secret_leak_in_responses`（无 partner_key/access_token/MOCK secret）；MCP `get_order` 无明文 PII、`verify_biz_live`「no access_token/secret leaked」 | ✅ |
| **能力门控（未授予/未验证/禁用）** | `test_capability_scope_not_granted_order_403`（未授予）、`test_capability_unverified_inventory_403`（UNVERIFIED）、`test_capability_disabled_order_403`（DISABLED）——均 fail-closed 403 `capability_not_supported` | ✅ |
| **限流 / 超时** | BIZ `test_upstream_rate_limit_429`（上游限流→429 rate_limited）、`test_upstream_timeout_503`（上游超时→503 upstream_unavailable）；MCP `upstream_timeout(504)`、`429 -> rate_limited`、`500 -> 不伪造成功` | ✅ |
| **MCP 只读可用 + 无任意写/execute 入口** | 功能：`qa/verify_p2_6_mcp_readonly.py` 6 工具可用 + 错误/超时/脱敏/追踪/无 org/缺凭证 fail-closed（19/19）；静态：`test_tool_specs_exactly_six_readonly`、`test_biz_client_uses_only_get`（仅 GET）、`test_biz_tools_no_generic_execute_or_db`（无 execute/sql/subprocess/DB 直连）、`test_no_org_not_trusting_client_side`、`test_app_registers_only_system_ping_tool`、`test_biz_tool_functions_exist_and_no_org_param`（工具 schema 无 org） | ✅ |
| **错误处理** | BIZ `test_products_require_auth_401`、`test_products_page_size_over/below_422`、`test_orders_time_window_over_15_days_422`、`test_orders_invalid_time_range_field_422`、`test_store_not_authorized_409`、`test_credential_revoked_401`；MCP `403/404/429/500/超时` 映射 | ✅ |
| **P2.6-005 OBS-1 事务一致性** | `test_obs1_a_partial_flush_rolled_back`（部分删除必回滚）、`test_obs1_b_started_committed_independently`（started 独立提交不丢失、started<failed）、`test_obs1_c_failure_result_consistency`（error 类型/无 PII/completed_at 空）、`test_obs1_d_success_n1_order`（started<executed、PURGED）、`test_obs1_e_executed_audit_failure_rollback`（503 fail-closed 回滚）、`test_obs1_f_cross_tenant_rejected`、`test_obs1_g_without_approval_no_delete`、`test_obs1_h_repeat_confirm_idempotent`（仅一次 executed） | ✅ |
| **禁止 Phase 3 写能力** | `test_write_methods_absent_405[post/put/delete/patch × products/orders/inventory]`（12 组 405）；MCP 注册表无 write/delete/execute 工具 | ✅ |

### 13.2 真实运行结果（复跑证据，命令 + 输出）

| 命令 | 结果 |
|---|---|
| `cd backend ; .\.venv\Scripts\python.exe -m pytest` | **215 passed, 3 skipped**（无回归；3 skip 为需真实中间件的集成用例） |
| `backend\.venv\Scripts\python.exe -m pytest qa -q` | **296 passed, 2 skipped**（既有 235 + 新增 43+8+10；未删除任何用例） |
| `... -m pytest qa/test_p2_6_biz_read_api_qa.py -v` | **43 passed** |
| `... -m pytest qa/test_p2_6_005_deletion_txn_qa.py -v` | **8 passed** |
| `... -m pytest qa/test_p2_6_mcp_readonly_qa.py -v` | **10 passed** |
| `mcp\.venv\Scripts\python.exe qa\verify_p2_6_mcp_readonly.py`（QA 独立功能验证） | **19/19 checks passed**（6 工具可用 + 错误/超时/脱敏/追踪/无 org/缺凭证 fail-closed/无写工具） |
| `cd mcp ; PYTHONPATH=.\ ; .\.venv\Scripts\python.exe tests\verify_biz_tools.py` | **19/19 checks passed**（既有） |
| `cd mcp ; PYTHONPATH=.\ ; .\.venv\Scripts\python.exe tests\verify_biz_live.py` | **16/16 checks passed**（真实多进程 MCP→真实 REST→Service→Mock Adapter；真实后端 + 真实 MCP server） |

> 运行环境：Python **3.13.16**（backend venv / mcp venv）；pytest 8.3.4。**本机无 Python 3.11/3.12、无 Docker/MySQL8/Redis**。

### 13.3 NOT VERIFIED（如实标注，不计通过）

- **真实 Shopee Open Platform / 真实数据 API / 限流 QPS / 错误码明细**：全部经 `MockShopeeClient`（内存替身）执行，响应带 `mock:true`，**Mock 通过 ≠ 真实联调通过 → NOT VERIFIED**。
- **真实 MySQL8（真实事务/回滚/GRANT）/ Redis / Celery / Beat**：本机无 Docker/MySQL/Redis，OBS-1 事务一致性仅在内存 SQLite 验证，**真实 MySQL8 行级事务回滚语义 = NOT VERIFIED**。
- **真实 Python 3.12**：本机仅 Python 3.13.16，3.12 运行时 **NOT VERIFIED**；3.11 不可用（mcp/.venv 用 3.13 重建）。
- **MCP 真实 DSH 主机内联调用 / 真实 Agent→MCP 全链路**：`verify_biz_live` 为 MCP SDK 客户端 + 真实 MCP server + 真实后端（进程内网络），**真实 DSH 运行时宿主联调 = NOT VERIFIED**。
- **未脱敏订单 PII 与 BIZ 读审计**：BIZ 只读 API 一律默认脱敏、不写读审计，受控明文需走 P2.6-003 审批流（本批不接入），**NOT VERIFIED**。
