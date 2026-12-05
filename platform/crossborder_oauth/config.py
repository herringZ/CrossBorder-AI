"""OAuth 安全层配置（独立于后端 Settings，避免改动 backend 范围）。

通过环境变量注入；测试可直接构造 dataclass 覆盖。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(p.strip() for p in value.split(",") if p.strip())


@dataclass(frozen=True)
class OAuthSecurityConfig:
    """OAuth 安全策略。

    - ``state_secret``：state 绑定哈希所用的服务端密钥（高熵；不落库、不进日志）。
    - ``state_ttl_seconds``：state 有效期（默认 600s，与 Shopee code 10 分钟对齐）。
    - ``allowed_redirect_uris``：回调 URI 精确白名单（推荐）。
    - ``allowed_redirect_hosts``：回调 host 白名单（无法枚举完整 URI 时使用）。
    - ``require_https``：回调必须 https（本地回环例外）。
    - ``pkce_enabled``：是否启用 PKCE。**注意**：Shopee 官方支持性未核实，
      默认 False；即便置 True 也仅本地生成/保存 code_verifier，不假设平台接受。
    - 刷新退避：``refresh_backoff_base_seconds`` × 2^attempt（上限 ``..._max``）。
    """

    state_secret: str
    state_ttl_seconds: int = 600
    allowed_redirect_uris: tuple[str, ...] = ()
    allowed_redirect_hosts: tuple[str, ...] = ()
    require_https: bool = True
    pkce_enabled: bool = False
    refresh_backoff_base_seconds: int = 30
    refresh_backoff_max_seconds: int = 3600
    refresh_alert_after_attempts: int = 3

    def __post_init__(self) -> None:
        if not self.state_secret:
            raise ValueError("OAuthSecurityConfig.state_secret 不能为空")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "OAuthSecurityConfig":
        e = env if env is not None else os.environ
        secret = e.get("PLATFORM_OAUTH_STATE_SECRET") or e.get("AUTH_JWT_SECRET") or ""
        return cls(
            state_secret=secret,
            state_ttl_seconds=int(e.get("PLATFORM_OAUTH_STATE_TTL_SECONDS", "600")),
            allowed_redirect_uris=_split_csv(e.get("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS")),
            allowed_redirect_hosts=_split_csv(e.get("PLATFORM_OAUTH_ALLOWED_REDIRECT_HOSTS")),
            require_https=e.get("PLATFORM_OAUTH_REQUIRE_HTTPS", "true").lower()
            in ("1", "true", "yes", "on"),
            pkce_enabled=e.get("PLATFORM_OAUTH_PKCE_ENABLED", "false").lower()
            in ("1", "true", "yes", "on"),
            refresh_backoff_base_seconds=int(e.get("PLATFORM_OAUTH_REFRESH_BACKOFF_BASE", "30")),
            refresh_backoff_max_seconds=int(e.get("PLATFORM_OAUTH_REFRESH_BACKOFF_MAX", "3600")),
            refresh_alert_after_attempts=int(e.get("PLATFORM_OAUTH_REFRESH_ALERT_AFTER", "3")),
        )
