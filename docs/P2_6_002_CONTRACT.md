# CrossBorder AI · P2.6-002 数据模型与 API 契约冻结（Tech Lead Freeze）

> 依据：CTO《P2.6-001 审查批准与 P2.6-002 执行授权》。
> 本文件为 **P2.6-002 的实施基线契约**（Tech Lead 冻结）。Backend/Platform 必须据此实现；任何偏离须先报 Tech Lead 修订。
> 基线：HEAD `4256e6c`（clean）。
> 范围：仅 P2.6-002（Store 模型/迁移、SEC-1 Membership、凭证/授权服务、OAuth 路由、Token 刷新、解绑/重授权、API_SPEC、QA）。**不含 P2.6-003/004/006**。

---

## 0. 归属与不变量
- **DB 模型/Migration/main.py 注册** 仅 Backend 修改；**OAuth HTTP 路由** 由 Platform 新建 `backend/app/api/oauth.py` 并使用 `platform/crossborder_oauth/**`，`main.py` 的 `include_router` 由 Backend 一行接入（协调）。
- 平台应用凭证（Partner ID/Key）与卖家店铺 Token **分离**；普通卖家不填 Partner Key。
- 任何 API/日志/MCP 结果**不得返回明文 Token/Secret**。
- 真实 Shopee OAuth/API = **NOT VERIFIED**（无凭证）；Mock 不得冒充实联。

## 1. Store 数据模型冻结（P2.6-002-01）
### 1.1 枚举
```
class ShopType(str, Enum):
    LOCAL = "local"
    CROSS_BORDER = "cross_border"
    UNKNOWN = "unknown"        # 默认；现有数据一律回填 UNKNOWN，禁止猜测
```
（写入 `app/models/enums.py`，配 `sa_enum`。）

### 1.2 Store 新增列
| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `shop_type` | Enum(ShopType) | NOT NULL, default/server_default=`unknown`, index | 店铺类型；现有行迁移为 `unknown` |
| `merchant_id` | String(64) | NULL, index | 跨境店可空；本地店通常 NULL（由 get_shop_info 得到后回填，本期不强填） |

- `region` 保持独立列（不并入 shop_type）。
- `external_store_id` 唯一性范围：**`UNIQUE(organization_id, platform, external_store_id)`（维持现有 uq）**。
- **禁止** 未经验证批量回填真实店铺类型；迁移只把现有行置 `UNKNOWN`。

### 1.3 Migration 0006（`alembic/versions/0006_store_shop_type.py`）
- upgrade：加 `shop_type`（server_default `'unknown'`，把已有行置 unknown）、加 `merchant_id`（nullable）；建索引。
- downgrade：删除两列与索引。
- 兼容测试：已有 Store 行升级后 `shop_type=UNKNOWN` 且其余字段不变；回滚后恢复。SQLite 替身执行 `upgrade head`/`downgrade -1`/`check`；MySQL 离线 DDL 校验。

## 2. SEC-1 Membership 实时校验冻结（P2.6-002-02）
- 每个受保护请求：以 JWT `user_id` 为唯一可信身份 → 实时查 `organization_members`（`user_id`,`organization_id`）+ `organizations.status`，校验：成员存在且 `status=ACTIVE`、`role` 有效、组织 `ACTIVE`。
- **禁止只信 JWT 内 role/org**；org 必须以服务端解析结果为准，客户端 `X-Organization-Id` 一律忽略。
- 变更即时生效：成员被禁用/退组/角色降级后，旧 JWT **立即失效**（下次请求即拒绝）。
- 缓存：如用缓存须短 TTL（建议 ≤30s）且以 `(org_id,user_id,membership_version|updated_at)` 为键；提供失效钩子；**不得造成禁用后长期残留**。
- 失败语义：未认证 401；成员无效/禁用/退组/角色不足 403；组织不存在 404（与越权可区分）。
- 复用现有 `security/{context,deps,auth}.py` + `TenantScopedRepository`。

## 3. 凭证与授权 Service 冻结（P2.6-002-03）
- `PlatformCredentialService`：加解密（复用 `EncryptedString`/`core.crypto`）、状态管理（connected/expired/invalid/revoked）、`expires_at` 判定、刷新前置检查（是否临期/可刷新）、异常封装。
- `StoreAuthorizationService`：店铺授权状态机 `UNAUTHORIZED → AUTHORIZING → AUTHORIZED → EXPIRED/REVOKED`（迁移/查询/解绑/重授权）。
- 平台应用凭证（Partner ID/Key）由平台级配置/表统一管理（**不得要求卖家提供**）；店铺 Access/Refresh Token 按店铺/`PlatformAccount` 独立存储。
- **不返回明文**：Service 对外 DTO 只返回状态/到期时间/掩码。

## 4. OAuth HTTP 路由冻结（P2.6-002-04，Platform）
- `GET /api/v1/oauth/authorize` → 生成 state（一次性，绑定 user+org，Hash 存 `oauth_states`），返回 `{ authorize_url, state }`（不返回任何 token）。
- `GET /api/v1/oauth/callback?code=&state=` → 校验 state（一次性/未过期/绑定一致）→ code exchange（Mock，NOT VERIFIED）→ 加密保存 Token → 绑定/更新 Store（`external_store_id`=shop_id, `shop_type`/`merchant_id` 依回调/get_shop_info；取不到则 UNKNOWN）→ 返回 `{ store_id, status }`。
- 回调域名白名单校验；state/code 防重放（复用 `platform/crossborder_oauth`）。
- `GET /api/v1/oauth/status?state=` → 授权过程状态。
- 失败：state 非法/过期/重放 → 400/409；下游错误 → 502（映射，不泄敏感）。

## 5. Token 自动刷新冻结（P2.6-002-05）
- Celery 任务 `app.tasks.token_refresh`；Beat 调度（如每 30 分钟扫描临期凭证）。
- 分布式锁：`lock:token_refresh:{credential_id}`，Redis `SET NX EX`（TTL 建议 60s），拿不到跳过本轮。
- 原子更新：仅当旧 token 未被他人更新（按 `rotated_at`/版本）才写新；**禁止旧覆盖新**。
- 失败：指数退避 + 记录 `refresh_status/failure_reason/attempts`；refresh_token 失效 → 凭证置 `EXPIRED`，店铺授权置 `EXPIRED`（需重授权）。
- 审计：`token.refresh_success/refresh_failed/refresh_skipped_locked`（不含 token 明文）。

## 6. 解绑 / 重授权冻结（P2.6-002-06）
- `POST /api/v1/stores/{store_id}/unbind`：校验 org/store 归属 → 凭证置 `revoked`/删除敏感值、店铺 `UNAUTHORIZED`、写审计；**解绑后立即拒绝该店铺凭证使用**。Shopee 官方 revoke 未确认前**不得声称平台侧已撤销**（标 NOT VERIFIED）。
- `POST /api/v1/stores/{store_id}/reauth`：返回新的授权发起（等同 oauth/authorize 绑定该 store）。
- `GET /api/v1/stores/{store_id}/authorization`：授权状态查询。
- 幂等：上述 POST 支持 `Idempotency-Key`。

## 7. API 契约通用规范
- 认证：`Authorization: Bearer <JWT>`（HS256）；org 由服务端解析。
- 分页：`limit`(默认20,≤100)/`offset`。
- 幂等：写操作支持 `Idempotency-Key`（Redis SET NX 24h）。
- 错误码：400 参数 / 401 未认证 / 403 无权限 / 404 不存在 / 409 冲突(重放/状态) / 422 校验 / 429 限流 / 500·503 `audit_failed`(审计失败 fail-closed)。
- 安全：响应/日志不含 token/secret；错误信息不泄露内部细节。
- 全部契约汇总进 `docs/API_SPEC.md`（P2.6-002-07，Backend 主笔，Tech Lead 审）。

## 8. 执行顺序与依赖
```
[Tech Lead 冻结: 本文档] ✓
002-01 Store模型+迁移(Backend) 
   → 002-02 SEC-1 Membership(Backend)
   → 002-03 凭证/授权 Service(Backend)
   → 002-05 Token 刷新(Backend)  |  002-04 OAuth 路由(Platform, 依赖 002-03)
   → 002-06 解绑/重授权(Backend)
   → 002-07 API_SPEC(Backend)
   → 002-08 QA 测试(QA, 依赖 001~007)
   → P2.6-002-ACCEPT(Docs 汇总, Tech Lead 审)
```
Backend 串行执行 001/02/03/05/06/07（单成员不并发改核心文件）。

## 9. 验收（CTO §五）映射
Migration 升级/兼容、Membership 即时生效、OAuth Mock 全流程、Token 加密落库、刷新并发锁、解绑后禁用、跨租户、无 Token 泄露、QA 回归 —— 均需真实命令+输出；**真实 Shopee Sandbox = NOT VERIFIED**。

---

_（P2.6-002 契约冻结版；Backend/Platform 据此实现，偏离先报 Tech Lead。仅 P2.6-002 范围。）_
