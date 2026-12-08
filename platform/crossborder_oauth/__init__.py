"""CrossBorder Platform · OAuth 安全层（P1-006）。

本包实现 Shopee OAuth 授权流程的**服务端安全加固**，位于平台集成层（platform/**），
复用后端阶段 0/1 已交付的能力，不重复造轮子：

- 加密：调用 P1-004 `app.core.crypto`（Fernet/MultiFernet）与 `app.db.types.EncryptedString`；
- 租户：复用 P1-003 `app.security.tenant.TenantContext / assert_tenant_access`；
- 模型：复用阶段 0 `OAuthState / PlatformAccount / PlatformCredential`（不新增表，故无迁移）。

覆盖安全项：
1. OAuth State 生成与校验（一次性、绑定会话、防 CSRF）；
2. 回调 redirect_uri 白名单校验；
3. Authorization Code 一次性消费；
4. 防回调重放（state 原子单次消费 + code 单次消费存储）；
5. PKCE 官方支持核实（查官方文档，结论=待验证，见 `pkce.py`）；
6. 平台 Token 服务端加密保存（不进日志/提示/MCP 响应）；
7. Token 刷新与失败处理（refresh_token 轮换保存、指数退避、告警占位）。

Token 兑换（`TokenExchanger` 抽象）：
- `MockShopeeTokenExchanger`：**仅测试/显式开发**（不联网、不伪造真实返回、`is_mock=True`）。
- `RealShopeeTokenExchanger`（`real_exchange.py`）：真实 Shopee GetAccesstoken / RefreshAccessToken
  适配器（官方协议；真实平台调用 = **NOT VERIFIED**，无凭证不联调）。
- `build_token_exchanger`（`exchange_factory.py`）：**生产 fail-closed**——生产默认 live，缺配置报错，
  禁止静默回退 Mock；Mock 仅测试/显式开发。
"""

from __future__ import annotations

__all__ = [
    "OAuthSecurityConfig",
    "OAuthStateService",
    "RedirectUriValidator",
    "TokenVault",
    "TokenRefresher",
    "OAuthCallbackHandler",
    "TokenExchanger",
    "TokenPair",
    "MockShopeeTokenExchanger",
    "RealShopeeTokenExchanger",
    "build_token_exchanger",
    "TokenExchangerConfigError",
    "shopee_pkce_support",
]

__version__ = "1.1.0"
