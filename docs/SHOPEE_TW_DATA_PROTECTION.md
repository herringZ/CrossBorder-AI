# Shopee 台湾站 · 买家个人资料（PII）安全与数据合规

> 任务：P2-002（CTO《Shopee Taiwan 专项任务书》）。范围：数据合规设计与安全基础设施实现，**不开发商品/订单业务**。
> 执行：Backend。唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。

## 0. 结论速览 / 状态
| 项 | 状态 |
|---|---|
| PII 独立表 + 应用层加密（EncryptedString） | **已实现**（模型 + 迁移 0005） |
| 90 天删除/永久去标识化 | **已实现机制**（服务 + Celery Beat 任务 + 单测）；真实定时运行 **NOT VERIFIED** |
| 90 天规则**适用范围**官方原文确认 | **已定位官方引用（政策全文部分 UNVERIFIED）**：developer-guide/646 引用《资料保护政策》§10.6「删除超过90天个人资料」/§10.2「90天内个资加密」；范围=PII、不连带删订单业务数据；政策全文 doc32 未取到（见 §1） |
| 不持久化含 PII 的物流标签 | **已实现约束 + 巡检测试**（无标签字段） |
| PII 访问控制 + 审计 | **已实现**（TenantScopedRepository + AuditService） |
| 导出 / 删除（数据主体权利） | **已实现**（Service；API 未暴露） |
| 真实买家 PII 处理 / 真实清洗 | **NOT VERIFIED**（无凭证、无 Sandbox） |

## 1. 关于「90 天规则」的官方核实（重要）

> 要求：必须以 **Shopee 台湾开发者指南 + 适用数据保护政策原文** 确认 90 天规则的**适用范围**，落官方 URL；**不得误解为“所有订单业务数据都要删除”**。

### 1.1 官方来源（已核实，由 P2-001 补证）
- **可引用官方来源**：`https://open.shopee.com/developer-guide/646`（TW Developer Screening）明确引用《虾皮开放平台资料保护政策》**§10.6「删除超过 90 天的个人资料」**、**§10.2「90 天内个资按产业标准加密」**（详见 `SHOPEE_TW_ACCESS_RESEARCH.md §D`）。
- 官方“资料保存验证范例”：**>90 天订单资料应完整移除；如因财务目的留存，须将 PII 栏位（姓名/手机/地址）永久去标识化后储存**；**含 PII 的物流面单一律不得存储**；≤90 天不得直接展示完整 PII 且须加密。
- 仍未取到：资料保护政策**全文 doc32**（数据接口多次超时 / web_fetch 失败）、`shopee.tw` 隐私页（不可达）→ 全文 **UNVERIFIED**（不推测其覆盖非 PII 业务数据）。

### 1.2 结论：**已定位官方引用（政策全文部分 UNVERIFIED）**
- **90 天规则 = 针对「买家个人资料 PII」的保留/删除期限**（姓名/电话/地址等）；**不等于删除全部订单业务数据**；官方范例明确允许财务目的留存订单业务数据，但 PII 必须永久去标识化。
- **起算点/例外**：官方以“订单资料”为对象；本实现保守按 `collected_at + PII_RETENTION_DAYS(默认90)` 计算 `retention_expire_at`（起算点=入库时间，属**实现假设，待政策全文/法务最终确认**，标 UNVERIFIED）。
- 本实现把 90 天作为**可配置项**（`PII_RETENTION_DAYS`，默认 90），**只作用于 `order_buyer_pii` 表 PII 字段**，绝不清除订单业务表。
- **上线硬门槛**：对真实台湾买家 PII 开启生产自动删除/去标识化前，须由法务/DPO 依政策 doc32 全文最终确认（对应 QA CMP-1/CMP-2）。

## 2. PII 存储与加密（已实现）

- 独立表 `order_buyer_pii`（不与订单业务数据同表）：`app/models/pii.py::OrderBuyerPII`。
- 字段（PII 均加密）：`buyer_name` / `buyer_phone` / `buyer_address` 使用 `EncryptedString`（Fernet/MultiFernet，库内密文、ORM 透明解密）；`encryption_key_version` 记录密钥版本。
- 非 PII：`external_order_id`（订单号）、`store_id`、`region`、`status`、`collected_at`、`retention_expire_at`。
- 复用：`TenantMixin`（organization_id 租户隔离）、`AuditMixin`（created_by/updated_by/时间）。
- 迁移：`backend/alembic/versions/0005_buyer_pii.py`（真实执行见 §6）。

## 3. 保留期限与自动清理/去标识化（已实现机制）

- 每行 `retention_expire_at = collected_at + PII_RETENTION_DAYS(默认90)`。
- 清理模式 `PII_CLEANUP_MODE`：
  - `deidentify`（默认）：清空加密 PII 字段并标记 `status=deidentified`、记录 `deidentified_at`（**不可逆**）。
  - `purge`：清空 PII 并标记 `status=purged`。
- 服务：`app/services/pii_service.py::PiiRetentionService.run_cleanup(now, mode, batch_size)`；按 `status=active AND retention_expire_at<=now` 批处理；每组织写审计 `pii.retention_cleanup`。
- 定时：Celery Beat 任务 `app.tasks.pii_cleanup`，`beat_schedule["pii-cleanup-daily"]` 每日 03:00（Asia/Shanghai）触发。
- **真实定时运行 NOT VERIFIED**：本机无 Redis/Worker（见 P1-002），仅验证任务注册与 Beat 配置，并用合成数据单测验证清理逻辑。

## 4. 不持久化含 PII 的物流标签（已实现约束）

- 约束：任何表**不得**存储面单/物流标签（含 PII 的文本/PDF/AWB/waybill）。
- 落地：`pii_service.forbidden_label_columns(metadata)` 巡检所有模型列名；单测 `test_no_shipping_label_persistence` 断言为空。
- 使用约定：标签按需在内存/流式生成并即时交付，**不落库、不落日志、不进 MCP 响应**。

## 5. 访问控制、审计、导出/删除（数据主体权利）

- **访问控制**：所有读取经 `PiiService` + `TenantScopedRepository`（强制 `organization_id` 过滤）。`get_by_id` 跨租户 → `TenantAccessError(403)`；按订单查询跨租户返回 `None`（不泄露存在性）。
- **审计**：每次 `pii.read` / `pii.export` / `pii.delete` / `pii.access_denied` 写 `audit_logs`（**不记录 PII 明文**，仅订单号/掩码标记/结果）。
- **脱敏**：`mask_name/mask_phone/mask_address` 供展示层；`masked=True` 时返回脱敏数据。
- **导出**：`PiiService.export_subject_pii(store_id, external_order_id)` 返回该 PII 明文（供合法查阅/导出请求），并写审计。
- **删除**：`PiiService.delete_subject_pii(...)` 清空 PII 并置 `purged`，写审计。
- 说明：对外 HTTP API 暂未暴露（避免越权面）；由 Service 层供 Web/MCP 后续受控接入。

## 6. 数据模型变更 + Alembic（真实执行）

新增表 `order_buyer_pii`。迁移文件：`backend/alembic/versions/0005_buyer_pii.py`。

真实命令与结果（SQLite 替身 + MySQL 离线 DDL，无 MySQL 实例）：
```
alembic upgrade head            -> exit 0（0001→0005，含 order_buyer_pii）
alembic check                   -> No new upgrade operations detected（模型=迁移）
alembic downgrade base          -> exit 0
alembic upgrade head --sql (mysql) -> CREATE TABLE order_buyer_pii (…)
```
> **NOT VERIFIED**：未对真实 MySQL 8 执行（本机无 Docker/MySQL，见 P1-002）。

## 7. 合成数据单测（真实运行）
`backend/tests/test_pii_compliance.py`（9 项，全部通过）：
- PII 加密落库（库内密文、ORM 明文）；
- 脱敏函数；
- 90 天到期清理/去标识化（旧数据清理、新数据保留；purge 模式）；审计写入；
- 访问控制（同租户可读+审计、跨租户 None / TenantAccessError + denied 审计）；
- 导出/删除 + 审计；
- 无物流标签字段；
- Celery Beat 任务注册；
- 保留到期计算。

## 8. 未验证 / 待确认
1. **90 天规则官方原文与适用范围**：**已定位官方引用**（developer-guide/646 → 政策 §10.6/§10.2，范围=PII、不连带删订单业务数据）；政策全文 doc32 与起算点字面条文 **UNVERIFIED**（见 §1.2；法务/DPO 上线前确认）。
2. **真实 PII 处理与真实清洗**：NOT VERIFIED（无 Shopee 凭证、无 Sandbox、无真实订单）。
3. **真实 MySQL 8 落库 / Celery Beat 实际触发**：NOT VERIFIED（本机无 Docker/Redis/Worker）。
4. 跨境数据传输、数据本地化、当事人同意记录等法律层面：需法务/合规确认（本文不含法律意见）。

## 9. 数据保护约定（给实现者）
- 订单业务数据（金额/状态/时间）与 PII 分表存储，**PII 到期清理不得连带删除订单业务数据**。
- 新增任何含 PII 的字段必须走 `EncryptedString` 并纳入本保留策略。
- 禁止在日志、Prompt、MCP 响应、审计 detail 中出现 PII 明文（复用 `redaction` 与其扩展）。
- 物流标签禁止持久化。
