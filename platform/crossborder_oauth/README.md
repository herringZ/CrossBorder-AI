# platform/crossborder_oauth — Shopee OAuth 安全层（P1-006）

平台集成层实现的 **Shopee OAuth 授权安全加固**。复用后端阶段 0/1 能力，不重复造轮子：

- 加密：`app.core.crypto`（Fernet/MultiFernet）+ `app.db.types.EncryptedString`（P1-004）
- 租户：`app.security.tenant.TenantContext` / `assert_tenant_access`（P1-003）
- 模型：`OAuthState` / `PlatformAccount` / `PlatformCredential`（阶段 0，**未改表结构、无迁移**）

> ⚠️ **MOCK 声明**：当前无真实 Shopee 授权。Code 兑换与 Token 刷新使用
> `MockShopeeTokenExchanger`（`is_mock=True`），**不联网、不伪造真实返回**。

## 安全项与实现

| 安全项 | 实现 | 关键文件 |
|---|---|---|
| ① OAuth State（一次性/绑定会话/防 CSRF） | `HMAC_SHA256(secret, raw_state+session_id)` 只存 Hash；条件 UPDATE 原子单次消费；有效期 | `state.py` |
| ② redirect_uri 白名单 | 绝对地址 + https + host/URI 白名单；空白名单 fail-closed；回调与绑定一致 | `redirect.py` |
| ③ Authorization Code 一次性 | `SHA-256(code)` 幂等门（内存 / Redis NX） | `code_store.py` |
| ④ 防回调重放 | state 单次 + code 幂等 双层 | `callback.py` |
| ⑤ PKCE 核实 | 官方文档未明确 → **待验证**，默认关闭 | `pkce.py` |
| ⑥ Token 加密保存/防泄漏 | `EncryptedString` 落库；对外仅安全视图；不进日志/提示/MCP | `tokens.py` |
| ⑦ 刷新/失败处理 | refresh 轮换保存 + 指数退避 + 告警占位（无 token） | `refresh.py` |

## 配置（环境变量）

| 变量 | 说明 |
|---|---|
| `PLATFORM_OAUTH_STATE_SECRET` | state HMAC 密钥（必填；缺省回退 `AUTH_JWT_SECRET`） |
| `PLATFORM_OAUTH_STATE_TTL_SECONDS` | state 有效期（默认 600） |
| `PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS` | 回调 URI 精确白名单（逗号分隔，推荐） |
| `PLATFORM_OAUTH_ALLOWED_REDIRECT_HOSTS` | 回调 host 白名单（逗号分隔） |
| `PLATFORM_OAUTH_REQUIRE_HTTPS` | 是否强制 https（默认 true） |
| `PLATFORM_OAUTH_PKCE_ENABLED` | 是否启用 PKCE（默认 false，官方支持未核实） |
| `PLATFORM_OAUTH_REFRESH_BACKOFF_BASE` / `_MAX` / `_ALERT_AFTER` | 刷新退避与告警阈值 |

## 运行测试（真实执行）

使用后端 Python 3.12 虚拟环境（含 SQLAlchemy / cryptography / pytest）：

```powershell
backend\.venv\Scripts\python.exe -m pytest platform\crossborder_oauth\tests -q
```

预期：`26 passed`（内存 SQLite；真实 Fernet 加密；PKCE 结论/防线/刷新均覆盖）。

## 集成说明（后续）

1. **接入 HTTP 路由**：在 `backend/app/api/` 新增 OAuth 回调端点，构造 `TenantContext` 后调用
   `OAuthCallbackHandler.handle(...)`；本层不做协议适配。
2. **真实兑换器**：用调用 Shopee `POST /api/v2/auth/token/get` 与 `/api/v2/auth/access_token/get`
   的实现替换 `MockShopeeTokenExchanger`（签名见 `platform/mock/shopee_sign.py`）。
3. **多实例 code 去重**：`InMemoryCodeConsumptionStore` → `RedisCodeConsumptionStore`。
4. **PKCE**：仅在官方确认支持并记录 URL 后再启用 `pkce_enabled=True`（当前标「待验证」）。
5. **刷新调度**：由 Celery 定时任务按 `TokenRefresher.refresh(attempt=...)` 驱动，`next_retry_at` 决定重试。

## 限制 / 未验证

- 未与真实 Shopee 联调（无 Partner App/店铺授权），兑换与刷新为 Mock。
- PKCE 官方支持性未明确（待验证）。
- Redis code 去重、MySQL 8 加密列落库未实测（本机 SQLite）。
- 本层不改表结构；若后续新增字段/表，必须补 Alembic 迁移。
