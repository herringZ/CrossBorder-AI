# CrossBorder AI · 数据库设计（DATABASE）

> 状态：阶段 0 **T006 定稿**（Backend 主笔）。核心领域模型已落到 `backend/app/models/` 与 Alembic 迁移 `0002_core_domain_models`；**P1-004** 追加 `0003_encryption_key_version`（加密密钥版本，支持轮换）；**P1-005** 追加 `0004_audit_approval`（审计日志 + 审批流）；**P2-002** 追加 `0005_buyer_pii`（台湾站买家 PII 独立表）；**P2.6-002-01** 追加 `0006_store_shop_type`（店铺 shop_type/merchant_id）；**P2.6-003** 追加 `0007_pii_dsr_requests`（PII 数据主体请求导出/删除载体 + AUD-1 审计防篡改 GRANT 脚本）。
> 唯一权威规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。

## 1. 技术选型

- 数据库：**MySQL 8.0**，字符集 `utf8mb4` / 排序 `utf8mb4_unicode_ci`。
- ORM：**SQLAlchemy 2.x**（`DeclarativeBase` + `Mapped[]` / `mapped_column`）。
- 迁移：**Alembic**（`backend/alembic`）。基线 `0001_baseline` → 核心模型 `0002_core_domain_models` → 密钥版本 `0003_encryption_key_version` → 审计/审批 `0004_audit_approval` → 买家 PII `0005_buyer_pii`。
- 驱动：**PyMySQL**；会话：同步 Engine + `sessionmaker` + `get_db`。

## 2. 设计原则

1. **模块化单体**：单库、单进程应用；表结构按领域组织，不跨库拆微服务。
2. **多租户**：`Organization` 为租户根；所有租户级表带 `organization_id`（`TenantMixin`），服务端强制过滤（见 §5 与 [`SECURITY.md`](SECURITY.md)）。
3. **加密**：平台凭证（Token）应用层加密存储（`EncryptedString`，密钥来自 `CREDENTIAL_ENCRYPTION_KEY`）。
4. **Hash-only**：激活码、OAuth state、机器指纹只存 Hash，不存明文。
5. **可审计**：关键表带 `created_at/updated_at/created_by_user_id/updated_by_user_id`（`AuditMixin`）；另设**独立** `audit_logs` 事件表（P1-005）记录重要操作。
6. **敏感操作审批**：`AgentTask.requires_approval` + `approved_by_user_id/approved_at`；独立 `approval_requests` 表 + 状态机（P1-005）。
7. **可回滚**：统一命名约定 + 成对 `upgrade/downgrade`。

## 3. ER 图

```mermaid
erDiagram
    User ||--o{ OrganizationMember : "belongs to (user_id)"
    Organization ||--o{ OrganizationMember : "has member"
    Organization ||--o{ Store : "owns"
    Organization ||--o{ License : "issued"
    License ||--o{ LicenseActivation : "activated by"
    Store ||--o{ PlatformAccount : "linked to"
    PlatformAccount ||--o{ PlatformCredential : "has credential"
    Organization ||--o{ OAuthState : "oauth flow"
    Store ||--o{ SyncJob : "syncs"
    Store ||--o{ SyncCursor : "cursor"
    Organization ||--o{ AgentTask : "tasks"
    Organization ||--o{ AuditLog : "audit"
    Organization ||--o{ ApprovalRequest : "approvals"
    User ||--o{ AuditLog : "actor"
    User ||--o{ ApprovalRequest : "requested/decided"
    Organization ||--o{ OrderBuyerPII : "buyer pii"
    Store ||--o{ OrderBuyerPII : "order pii"
    Organization ||--o{ PiiDsrRequest : "pii dsr"
    Store ||--o{ PiiDsrRequest : "targets"
    ApprovalRequest ||--o{ PiiDsrRequest : "maker-checker"
    Organization ||--o{ CatalogProduct : "owns (P2.8-03)"
    Store ||--o{ CatalogProduct : "product mirror"
    CatalogProduct ||--o{ CatalogProductSku : "has sku"
    Organization ||--o{ CatalogOrder : "owns (P2.8-03)"
    Store ||--o{ CatalogOrder : "order mirror"
    CatalogOrder ||--o{ CatalogOrderItem : "has item"
    Organization ||--o{ CatalogInventory : "owns (P2.8-03)"
    Store ||--o{ CatalogInventory : "inventory mirror"

    User {
        bigint id PK
        varchar email UK
        varchar password_hash
        bool is_active
        bool is_superadmin
        datetime created_at
    }
    Organization {
        bigint id PK
        varchar name
        varchar slug UK
        varchar status
        varchar plan
    }
    OrganizationMember {
        bigint id PK
        bigint organization_id FK
        bigint user_id FK
        varchar role
        varchar status
    }
    License {
        bigint id PK
        bigint organization_id FK
        varchar code_hash UK
        varchar plan
        varchar status
        int max_stores
        int max_activations
    }
    LicenseActivation {
        bigint id PK
        bigint organization_id FK
        bigint license_id FK
        varchar machine_fingerprint_hash
        varchar status
    }
    Store {
        bigint id PK
        bigint organization_id FK
        varchar platform
        varchar external_store_id
        varchar status
    }
    PlatformAccount {
        bigint id PK
        bigint organization_id FK
        bigint store_id FK
        varchar platform
        varchar external_account_id
        varchar status
    }
    PlatformCredential {
        bigint id PK
        bigint organization_id FK
        bigint platform_account_id FK
        varchar credential_type
        text secret_value "ENCRYPTED"
        datetime expires_at
    }
    OAuthState {
        bigint id PK
        bigint organization_id FK
        varchar state_token_hash UK
        text code_verifier "ENCRYPTED"
        varchar status
    }
    SyncJob {
        bigint id PK
        bigint organization_id FK
        bigint store_id FK
        varchar resource
        varchar status
        varchar idempotency_key
    }
    SyncCursor {
        bigint id PK
        bigint organization_id FK
        bigint store_id FK
        varchar resource
        varchar cursor_value
    }
    AgentTask {
        bigint id PK
        bigint organization_id FK
        varchar task_type
        varchar status
        bool requires_approval
        bigint approved_by_user_id
    }
    AuditLog {
        bigint id PK
        bigint organization_id FK
        bigint actor_user_id FK
        varchar action
        varchar object_type
        varchar object_id
        varchar result
        json detail
        varchar ip_address
        varchar trace_id
        datetime created_at
    }
    ApprovalRequest {
        bigint id PK
        bigint organization_id FK
        varchar action
        varchar object_type
        varchar object_id
        varchar status
        bigint requested_by_user_id FK
        bigint decided_by_user_id FK
        datetime requested_at
        datetime decided_at
        text reason
        json payload
    }
    OrderBuyerPII {
        bigint id PK
        bigint organization_id FK
        bigint store_id FK
        varchar external_order_id
        varchar region
        text buyer_name "ENCRYPTED"
        text buyer_phone "ENCRYPTED"
        text buyer_address "ENCRYPTED"
        varchar status
        datetime collected_at
        datetime retention_expire_at
        datetime deidentified_at
    }
    PiiDsrRequest {
        bigint id PK
        bigint organization_id FK
        bigint store_id FK
        varchar external_order_id
        varchar action "export|delete"
        varchar status
        bigint approval_id FK
        bigint requested_by_user_id
        text reason
        json scope
        varchar idempotency_key "UK(org,key)"
        varchar confirm_token_hash "HASH"
        varchar download_token_hash "HASH"
        datetime download_expires_at
        json result
        datetime requested_at
        datetime decided_at
        datetime completed_at
        datetime expires_at
    }
```

## 4. 表字典（21 张）

> 全部 `id BIGINT AUTO_INCREMENT PK`；所有时间列为 `DATETIME`（`created_at/updated_at` 由 DB `CURRENT_TIMESTAMP` 填充）。

| # | 表 | 租户级 | 关键字段与约束 |
|---|---|---|---|
| 1 | `users` | 否（全局） | `email` UK；`password_hash`；`is_active/is_superadmin`；`last_login_at` |
| 2 | `organizations` | 租户根 | `slug` UK；`status`(active/suspended)；`plan`；审计字段 |
| 3 | `organization_members` | 是 | `(organization_id,user_id)` UK；`role`(owner/admin/operator/viewer)；`status`(invited/active/disabled)；`invited_by_user_id` |
| 4 | `licenses` | 是 | `code_hash` **UK（仅 Hash）**；`code_prefix`；`plan`；`status`；`max_stores`；`max_activations`；`issued_at/expires_at` |
| 5 | `license_activations` | 是 | `(license_id,machine_fingerprint_hash)` UK；`machine_fingerprint_hash`（仅 Hash）；`status`；`activated_at/revoked_at/last_seen_at` |
| 6 | `stores` | 是 | `(organization_id,platform,external_store_id)` UK；`platform`；`external_store_id`（平台店铺 id，如 Shopee shop_id）；`region`；`status` |
| 7 | `platform_accounts` | 是 | `(organization_id,platform,external_account_id)` UK；`store_id`→stores；`account_type`(shop/merchant/partner)；`status` |
| 8 | `platform_credentials` | 是 | `(platform_account_id,credential_type)` UK；`secret_value` **加密**；`encryption_key_version`（密文密钥版本，默认 1）；`expires_at`；`scopes`；`rotated_at` |
| 9 | `oauth_states` | 是 | `state_token_hash` UK（仅 Hash）；`code_verifier` **加密**；`encryption_key_version`；`redirect_uri`；`status`(pending/consumed/expired)；`expires_at/consumed_at` |
| 10 | `sync_jobs` | 是 | `(organization_id,idempotency_key)` UK；`store_id`；`resource`(shop/products/orders)；`job_type`(full/incremental)；`status`；`stats` JSON；`error_message` |
| 11 | `sync_cursors` | 是 | `(organization_id,store_id,resource)` UK；`cursor_value`；`last_synced_at` |
| 12 | `agent_tasks` | 是 | `task_type`；`status`；`requires_approval`；`payload/result` JSON；`requested_by_user_id/approved_by_user_id/approved_at`；`error_message` |
| 13 | `audit_logs` | 组织可空 | 独立审计事件（不可变）：`organization_id`(可空)、`actor_user_id`、`action`、`object_type/object_id`、`result`(success/failure/denied)、`detail` JSON（**脱敏**）、`ip_address/user_agent/trace_id`、`created_at`；索引 (organization_id,created_at)、(object_type,object_id) |
| 14 | `approval_requests` | 是 | 敏感操作审批：`action`、`object_type/object_id`、`status`(pending/approved/rejected/cancelled)、`requested_by_user_id`、`decided_by_user_id`、`requested_at/decided_at/expires_at`、`reason`、`payload` JSON（**脱敏**）；索引 (organization_id,status) |
| 15 | `order_buyer_pii` | 是 | 台湾站买家 PII（独立表）：`store_id`、`external_order_id`、`region`、`buyer_name/buyer_phone/buyer_address`（**加密**）、`status`(active/deidentified/purged)、`collected_at`、`retention_expire_at`、`deidentified_at`、`encryption_key_version`；唯一 (organization_id,store_id,external_order_id)；索引 (status,retention_expire_at) |
| 16 | `pii_dsr_requests` | 是 | PII 数据主体请求（导出/删除，P2.6-003）：`store_id`、`external_order_id`、`action`(export/delete)、`status`(pending/approved/executing/completed/failed/expired/cancelled)、`approval_id`→approval_requests、`requested_by_user_id`(NOT NULL)、`reason`(**NOT NULL**)、`scope` JSON、`idempotency_key`、`confirm_token_hash`/`download_token_hash`（**仅 Hash**）、`download_expires_at`、`result` JSON（无明文）、`requested_at/decided_at/completed_at/expires_at`；**唯一 (organization_id,idempotency_key)**；索引 (organization_id,status)、(organization_id,action) |
| 17 | `shopee_products` | 是 | **P2.8-03** 商品镜像：`store_id`、`platform`、`external_item_id`（平台 item_id）、`item_name`、`item_sku`、`category_id`、`item_status`、`has_model`、`price_info/image/dimension/logistic_info` JSON、`source_updated_at`、`synced_at`；**唯一 (organization_id,store_id,external_item_id)** |
| 18 | `shopee_product_skus` | 是 | **P2.8-03** SKU/型号（商品-SKU）：`product_id`→shopee_products(CASCADE)、`sku_key`(`{item_id}:{model_id\|sku}`)、`external_model_id`、`model_sku`、`model_status`、`price_info/stock_info_v2` JSON；**唯一 (organization_id,store_id,sku_key)** |
| 19 | `shopee_orders` | 是 | **P2.8-03** 订单镜像：`external_order_sn`、`order_status`、`currency`、`total_amount`(NUMERIC(18,4))、`create_time/update_time`、`buyer_name_masked/buyer_phone_masked/buyer_address_masked`（**仅脱敏占位**）、`synced_at`；**唯一 (organization_id,store_id,external_order_sn)** |
| 20 | `shopee_order_items` | 是 | **P2.8-03** 订单明细（订单-明细）：`order_id`→shopee_orders(CASCADE)、`line_key`(`{item_id}:{model_id}`)、`external_item_id`、`external_model_id`、`model_sku`、`item_name`、`quantity_purchased`、`synced_at`；**唯一 (organization_id,store_id,order_id,line_key)** |
| 21 | `shopee_inventory` | 是 | **P2.8-03** 库存快照（库存-SKU）：`stock_key`(`{item_id}:{model_id\|''}`)、`external_item_id`、`external_model_id`、`item_status`、`model_status`、`available`、`reserved`、`stock_info_v2` JSON、`synced_at`；**唯一 (organization_id,store_id,stock_key)** |

### 枚举取值（应用层校验，库内 VARCHAR）
- `organization_status`: active / suspended
- `member_role`: owner / admin / operator / viewer；`member_status`: invited / active / disabled
- `platform`: shopee（可扩展）
- `store_status`: active / inactive / unauthorized
- `account_type`: shop / merchant / partner；`account_status`: connected / expired / revoked
- `credential_type`: access_token / refresh_token
- `oauth_state_status`: pending / consumed / expired
- `license_status`: active / expired / revoked；`activation_status`: active / revoked
- `approval_status`: pending / approved / rejected / cancelled
- `audit_result`: success / failure / denied
- `pii_status`: active / deidentified / purged
- `dsr_action`: export / delete；`dsr_status`: pending / approved / executing / completed / failed / expired / cancelled
- `sync_resource`: shop / products / orders / inventory；`sync_job_type`: full / incremental；`sync_job_status`: pending / running / success / partial_success / failed / cancelled（P2.8-03）
- `agent_task_status`: pending / awaiting_approval / approved / rejected / running / succeeded / failed / cancelled

> 采用 `native_enum=False, create_constraint=False`：库内为 `VARCHAR(32)`，业务层用 Python 枚举约束；便于后续扩展取值而无需改表。

## 5. 多租户模型

- `TenantMixin` 为所有租户级表注入 `organization_id BIGINT NOT NULL`（FK→organizations，`ON DELETE CASCADE`，索引）。
- **服务端强制校验**：`app/security/tenant.py`
  - `TenantContext(organization_id, user_id, role)`：由认证层根据登录态构造，**不取自客户端参数**。
  - `assert_tenant_access(ctx, obj)`：对象归属非当前租户 → `TenantAccessError`。
  - `TenantScopedRepository`：Repository 基类，`_base_stmt()` 自动 `WHERE organization_id = ctx.organization_id`；`get()` 命中后再校验归属；`add()` 强制写入当前租户。
- 唯一键均含租户维度（如 `uq_stores_org_platform_external`），避免跨租户数据碰撞。

## 6. 安全相关列（详见 SECURITY.md）

| 列 | 表 | 处理方式 |
|---|---|---|
| `secret_value` | platform_credentials | `EncryptedString`（Fernet/MultiFernet，密钥 `CREDENTIAL_ENCRYPTION_KEY`；版本见 `encryption_key_version`） |
| `code_verifier` | oauth_states | `EncryptedString`（同上，含 `encryption_key_version`） |
| `buyer_name` / `buyer_phone` / `buyer_address` | order_buyer_pii | `EncryptedString`（PII 加密；到期清空/去标识） |
| `code_hash` | licenses | HMAC-SHA256(code, `LICENSE_CODE_PEPPER`)，不可逆 |
| `machine_fingerprint_hash` | license_activations | 只存 Hash |
| `state_token_hash` | oauth_states | 只存 Hash |
| `code_hash` | device_pairing_codes | HMAC-SHA256(code, `PAIRING_CODE_PEPPER`)，**只存 Hash**（P2.7-001） |
| `credential_hash` | devices | HMAC-SHA256(secret, `DEVICE_CREDENTIAL_PEPPER`)，**只存 Hash**；撤销时置为不可复原唯一占位（P2.7-001） |
| `device_fingerprint_hash` | devices | 机器指纹 Hash（可选，不存明文，P2.7-001） |

## 7. 迁移

```bash
# backend/ 目录
alembic -c alembic.ini upgrade head     # 0001 -> ... -> 0008 -> 0009 -> 0010 -> 0011
alembic -c alembic.ini downgrade base   # 回滚
alembic -c alembic.ini check            # 校验模型与迁移是否一致
```

实测（阶段 0/Phase1，SQLite 作为 DDL 执行替身 + MySQL 离线 DDL 校验）：
- `alembic upgrade head` → exit 0，生成 12 张业务表 + `alembic_version`；P1-004 追加 `0003` 给 `platform_credentials` / `oauth_states` 增列 `encryption_key_version`；P1-005 追加 `0004` 建 `audit_logs` / `approval_requests`；P2-002 追加 `0005` 建 `order_buyer_pii`（台湾站买家 PII，PII 列加密）；
- `alembic check` → "No new upgrade operations detected"（模型与迁移一致）；
- `alembic downgrade base` → exit 0，仅余 `alembic_version`；
- `alembic upgrade head --sql`（MySQL 方言）→ `BIGINT AUTO_INCREMENT`、`VARCHAR(32)`、`DEFAULT CURRENT_TIMESTAMP`，以及 `ALTER TABLE ... ADD COLUMN encryption_key_version INTEGER NOT NULL DEFAULT '1'` 的合法 MySQL 8 DDL。

### 7.0 PII DSR 表与 AUD-1 账号分离（P2.6-003）
- 迁移 `0007_pii_dsr_requests` 创建 `pii_dsr_requests`（表字典 #16）。`requested_by_user_id` 与 `reason` 均为 **NOT NULL**（F7，与契约 §1.2 一致，应用层已校验 reason 非空）。token 仅存 hash；结果摘要无 PII 明文；审批后状态反映 `approved`（pending→approved→executing→completed，F4）。
- **迁移账号 / 运行账号分离**：DDL 由独立「迁移账号」执行（`alembic upgrade`）；应用使用「运行账号」（仅 DML，无 DDL）。运行账号对 `audit_logs` **仅 SELECT/INSERT**（禁 UPDATE/DELETE，**逐表最小授权**，绝不对库级 `crossborder.*` 授 UPDATE/DELETE），参考脚本 [`backend/alembic/audit_grants.sql`](../backend/alembic/audit_grants.sql)。准确表述：DB 权限仅约束应用运行账号；DBA 拥有更高权限，仍可篡改——不宣称管理员无法篡改（AUD-1 / SECURITY.md §6.6）。

### 7.1 加密密钥版本与轮换（P1-004）
- `platform_credentials.encryption_key_version`、`oauth_states.encryption_key_version` 记录该行密文使用的密钥版本（默认 1）。
- 轮换流程：新主密钥 + `CREDENTIAL_ENCRYPTION_OLD_KEYS`（旧 key 回退解密）→ 后台重加密并递增 `encryption_key_version` → 清空旧 key。详见 [`SECURITY.md`](SECURITY.md) §3.1.2。

### 7.2 定时同步配置（0008）与多租户身份设备表（0009，P2.7-001）
- `0008_sync_configs`：定时同步配置表 `sync_configs`（`(organization_id, store_id, resource)` 唯一）。
- `0009_identity_devices`：新增两张**用户级（跨租户）**身份表：
  - `device_pairing_codes`：一次性、短时、仅存 Hash 的配对码（`user_id` 绑定签发人；`code_hash` UK；`status∈{pending,consumed,expired,revoked}`；`attempts/max_attempts`；`expires_at`；`consumed_*`）。
  - `devices`：已配对设备（`user_id` 归属；`organization_id` 为**活动组织**，可空；`device_ref` UK 不透明；`credential_hash` UK 只存 Hash；`credential_version`；`status∈{active,revoked,expired}`；`expires_at`；`revoked_*`）。
  - **不套 `TenantMixin`**：设备为跨租户用户级实体，访问控制以 `user_id` 归属为准（见 [`P2.7_IDENTITY.md`](P2.7_IDENTITY.md) §2/§8）。
  - 跨表逻辑关联列 `devices.pairing_code_id` / `device_pairing_codes.consumed_device_id` 以 BIGINT 保存（不建 DB 级 FK），避免两表循环外键 DDL 顺序问题。
  - 迁移实测（SQLite DDL 替身）：`upgrade head` 建表、`downgrade base` 回滚均通过（`backend/tests/test_identity.py::test_migration_upgrade_downgrade`）；真实 MySQL 8 执行 **NOT VERIFIED**。

> 未在本机对**真实 MySQL 8 实例**执行（本机无 Docker/MySQL，见 T005 环境限制）；该步骤需在可用环境复验。

## 8. 后续（T008 及以后）

- ✅ `audit_logs` 独立事件表与 `approval_requests` 审批流（P1-005）。
- ✅ `order_buyer_pii` 买家 PII 独立表（P2-002）；自动清理默认禁用，需 `PII_CLEANUP_ENABLED`+`PII_LEGAL_ACK`（P2-FIX-05）。
- ✅ `pii_dsr_requests` PII 数据主体请求表（P2.6-003，迁移 `0007`）+ AUD-1 审计防篡改 GRANT 脚本（`backend/alembic/audit_grants.sql`）。
- ✅ `devices` / `device_pairing_codes` 多租户身份设备表（P2.7-001，迁移 `0009`）。
- **规划（设计未落地）**：`stores.shop_type`（Local / Cross Border）字段与 capabilities 设计，见 [`SHOPEE_TW_DATA_MODEL.md`](SHOPEE_TW_DATA_MODEL.md)（Alembic 草案，未应用）。
- PII 导出/删除受控 API（SEC-P2）已实现（P2.6-003），表结构见 `pii_dsr_requests`。
- 数据保留/归档、软删除策略、分区与索引优化按真实数据量再评估。

---

## 9. 迁移 0010_web_identity（P2.8-01）

- `users` 新增：`failed_login_count`(INT,0) / `locked_until`(DATETIME?) / `password_changed_at`(DATETIME?) / `auth_epoch`(INT,0)。
- `organization_members` 新增：`member_ref`(VARCHAR(64) UK nullable，不透明成员对外标识)。
- 新表：
  - `membership_invites`（组织级）：`email`、`role`、`token_hash` UK(仅存 HMAC)、`status∈{pending,accepted,revoked,expired}`、
    `attempts/max_attempts`、`expires_at`、`accepted_*`。
  - `auth_refresh_tokens`：`user_id`、`token_hash` UK、`family_id`、`jti`、`expires_at`、`revoked_at`、`replaced_by_jti`（轮换+重放撤销）。
  - `password_reset_tokens`：`user_id`、`token_hash` UK、`expires_at`、`used_at`（一次性、短时）。
- 迁移实测：`upgrade head` / `downgrade 0009_identity_devices` 通过（SQLite 替身；真实 MySQL8 **NOT VERIFIED**）。

## 10. 迁移 0011_catalog_sync（P2.8-03 只读同步镜像）

- `sync_jobs` 新增：`platform`(VARCHAR(32), NOT NULL, default `shopee`，服务端从 store 绑定) / `scope`(JSON，抓取范围快照)。
- 新表（5 张平台数据镜像，租户级 `TenantMixin` + `AuditMixin`）：
  - `shopee_products`：商品主表；`external_item_id` 平台原始 id；唯一 `(organization_id, store_id, external_item_id)`。
  - `shopee_product_skus`：SKU/型号；`product_id`→`shopee_products`（ON DELETE CASCADE）；唯一 `(organization_id, store_id, sku_key)`（`sku_key="{item_id}:{model_id|sku}"`）。
  - `shopee_orders`：订单主表；买家 PII **仅脱敏占位**（`buyer_name_masked/buyer_phone_masked/buyer_address_masked`），唯一 `(organization_id, store_id, external_order_sn)`。
  - `shopee_order_items`：订单明细；`order_id`→`shopee_orders`（ON DELETE CASCADE）；唯一 `(organization_id, store_id, order_id, line_key)`。
  - `shopee_inventory`：库存快照（库存-SKU）；唯一 `(organization_id, store_id, stock_key)`（`stock_key="{item_id}:{model_id|''}"`）。
- 幂等键说明：SKU/明细/库存因含可空列，采用**非空字符串键列**（`sku_key/line_key/stock_key`）参与唯一约束，避免 SQL `NULL != NULL` 造成重复插入。
- 迁移实测：`upgrade head` / `downgrade 0010_web_identity` 通过（SQLite DDL 替身；真实 MySQL 8 **NOT VERIFIED**，本机无 Docker/MySQL）。`alembic check` 在 SQLite 反射下会出现若干**与本次无关的历史反射差异**（BigInteger↔INTEGER、命名唯一约束等），本次新增表/列不在差异中；一致性的最终确认需在真实 MySQL 8 执行。