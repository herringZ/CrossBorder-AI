"""Shopee Open API v2 真实对接配置（域名 / 版本 / 超时）。

来源：官方《API calls》(developer-guide/16) 与《Sandbox Testing V2》(developer-guide/644)。

**真实环境 = NOT VERIFIED**：本模块仅固化官方文档公布的域名与默认超时；
真实域名可用性、站点就近路由、TLS 证书、限流阈值均需联调确认（无凭证/无网络证据）。
因此默认 ``environment="sandbox"``，生产需显式切换并具备 Live Partner 凭证。

安全约定：
- 本模块**不含任何 Secret**；partner_id/partner_key/access_token 由 CredentialProvider 提供，
  仅在签名时于服务端内存中使用，不进入本配置、日志或响应。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 当前官方默认 API 版本（Path 前缀 ``/api/v2/``）。
API_VERSION = "v2"

#: 默认 HTTP 超时（秒）。官方未公布 SLA；保守取值，可配置覆盖。
DEFAULT_TIMEOUT_SECONDS = 10.0

#: User-Agent（不含敏感信息；便于平台侧报障定位）。
DEFAULT_USER_AGENT = "CrossBorderAI-ShopeeAdapter/1.0 (+read-only)"

#: 生产环境各站点就近域名（官方《API calls》）。
#: 注意：仅 SG/CN/BR 在官方文档中明确；其它站点默认回落 SG，站点路由 UNVERIFIED。
PRODUCTION_HOSTS: dict[str, str] = {
    "SG": "https://partner.shopeemobile.com",
    "CN": "https://openplatform.shopee.cn",
    "BR": "https://openplatform.shopee.com.br",
}

#: 沙箱环境域名（官方《Sandbox Testing V2》）。
SANDBOX_HOSTS: dict[str, str] = {
    "SG": "https://openplatform.sandbox.test-stable.shopee.sg",
    "CN": "https://openplatform.sandbox.test-stable.shopee.cn",
    "BR": "https://openplatform.sandbox.test-stable.shopee.com.br",
}

_DEFAULT_REGION = "SG"
_ENVIRONMENTS = ("sandbox", "production")


def resolve_base_url(region: str | None = None, environment: str = "sandbox") -> str:
    """按站点/环境解析 API 基址（不带尾斜杠）。

    - ``environment`` 取值 ``sandbox`` / ``production``；其它值报 ``ValueError``。
    - 未公布站点回落 SG，并在调用方文档标注 **站点路由 UNVERIFIED**。
    """
    env = (environment or "sandbox").strip().lower()
    if env not in _ENVIRONMENTS:
        raise ValueError(f"未知 environment: {environment!r}（应为 {_ENVIRONMENTS}）")
    key = (region or _DEFAULT_REGION).strip().upper()
    table = SANDBOX_HOSTS if env == "sandbox" else PRODUCTION_HOSTS
    return table.get(key, table[_DEFAULT_REGION]).rstrip("/")


def is_supported_api_version(api_path: str, version: str = API_VERSION) -> bool:
    """判断 api_path 是否使用受支持的版本前缀（``/api/v2/``）。"""
    return f"/api/{version}/" in (api_path or "")


@dataclass(frozen=True)
class ShopeeApiConfig:
    """真实 HTTP 客户端配置（不含任何 Secret）。

    默认 ``environment="sandbox"``（安全默认）；生产需显式切换。
    ``base_url`` 可覆盖自动解析（如测试或私有代理）。
    """

    region: str = _DEFAULT_REGION
    environment: str = "sandbox"
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    api_version: str = API_VERSION
    user_agent: str = DEFAULT_USER_AGENT
    verify_tls: bool = True
    base_url: str | None = None

    def resolved_base_url(self) -> str:
        if self.base_url:
            return self.base_url.rstrip("/")
        return resolve_base_url(self.region, self.environment)

    def __repr__(self) -> str:  # 无 Secret，安全 repr
        return (
            "ShopeeApiConfig("
            f"region={self.region!r}, environment={self.environment!r}, "
            f"api_version={self.api_version!r}, timeout_seconds={self.timeout_seconds!r})"
        )


__all__ = [
    "API_VERSION",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_USER_AGENT",
    "PRODUCTION_HOSTS",
    "SANDBOX_HOSTS",
    "ShopeeApiConfig",
    "resolve_base_url",
    "is_supported_api_version",
]
