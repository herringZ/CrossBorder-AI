"""Shopee Client Factory（P2.8-02）— Mock / Live 严格隔离。

目标（契约 P2.8-02）：

- **Mock 模式**：显式构造 ``MockShopeeClient``（内存、无网络、无凭证）。
- **Live 模式**：构造真实 ``HttpShopeeClient``（默认沙箱域名；生产需显式切换）。
- **生产禁静默回退 Mock**：``APP_ENV=production`` 且客户端模式为 mock -> 直接报错
  （绝不静默降级成 Mock 让"看起来连上了"）。
- **Live 配置不完整报错**：缺少 ``SHOPEE_PARTNER_ID`` / ``SHOPEE_PARTNER_KEY`` 或
  API 环境非法 -> ``ShopeeLiveConfigError``（fail-closed，绝不半配置运行）。
- **不因请求失败自动切 Mock**：工厂只在构造期决定客户端类型；请求期失败由上层
  错误映射/重试处理，**绝不会**在运行期回退成 Mock（本模块无任何 try/except 回退）。
- **Client 绑定 org/store**：``ShopeeClientFactory.for_store(org, store)`` 返回
  ``BoundShopeeClient``，仅携带非敏感定位信息用于结构化日志/审计。
- **凭证仅经 ``CredentialProvider``**：本工厂不读取、不保存任何 token/secret；
  店铺 token 由 ``ShopeeCredentialProvider`` 在服务端内部解引用，仅用于签名。
- **Secret 不入日志**：日志/``repr`` 中绝不出现 partner_key / access_token。

设计：``resolve_shopee_client_mode`` / ``build_shopee_client`` 为纯工厂函数，便于单测；
``ShopeeClientFactory`` 为可注入的类封装（可绑定 settings / mode）。

真实 Shopee 联调 = **NOT VERIFIED**（无凭证/无网络证据）。
"""
from __future__ import annotations

import enum
import logging
import os
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.config import (
    DEFAULT_TIMEOUT_SECONDS,
    ShopeeApiConfig,
)
from app.adapters.platforms.shopee.http_client import Transport, build_http_client
from app.adapters.platforms.shopee.mock import MockShopeeClient

logger = logging.getLogger("app.adapters.platforms.shopee")

# --- 环境变量键（配置仅从环境/设置读取，不硬编码 Secret）---
ENV_SHOPEE_CLIENT_MODE = "SHOPEE_CLIENT_MODE"          # mock | live
ENV_SHOPEE_API_ENVIRONMENT = "SHOPEE_API_ENVIRONMENT"  # sandbox | production
ENV_SHOPEE_REGION = "SHOPEE_REGION"                    # SG / CN / BR / TW ...
ENV_SHOPEE_TIMEOUT_SECONDS = "SHOPEE_TIMEOUT_SECONDS"

_PRODUCTION_ENVS = ("production", "prod")
_VALID_API_ENVIRONMENTS = ("sandbox", "production")


# ---------------------------------------------------------------------------
# 错误模型（不含任何 Secret）
# ---------------------------------------------------------------------------
class ShopeeClientError(Exception):
    """Client 工厂错误基类（消息不含 Secret）。"""


class ShopeeClientModeError(ShopeeClientError):
    """客户端模式非法 / 生产环境禁止 Mock（禁止静默回退）。"""


class ShopeeLiveConfigError(ShopeeClientError):
    """Live 模式配置不完整 / 非法（fail-closed）。"""


# ---------------------------------------------------------------------------
# 模式
# ---------------------------------------------------------------------------
class ShopeeClientMode(str, enum.Enum):
    """低层客户端运行模式（严格二选一，无第三种隐式回退）。"""

    MOCK = "mock"
    LIVE = "live"


# ---------------------------------------------------------------------------
# settings 协议（仅读取需要的字段，便于测试注入轻量对象）
# ---------------------------------------------------------------------------
@runtime_checkable
class _SettingsLike(Protocol):
    app_env: str
    shopee_partner_id: str | None
    shopee_partner_key: str | None


def _get_settings(settings: Any | None) -> Any:
    if settings is not None:
        return settings
    from app.core.config import get_settings

    return get_settings()


def _app_env(settings: Any) -> str:
    return str(getattr(settings, "app_env", "development") or "development").strip().lower()


def is_production(settings: Any | None = None) -> bool:
    """当前是否生产环境（``APP_ENV`` 为 production/prod）。"""
    return _app_env(_get_settings(settings)) in _PRODUCTION_ENVS


# ---------------------------------------------------------------------------
# 模式解析
# ---------------------------------------------------------------------------
def resolve_shopee_client_mode(settings: Any | None = None) -> ShopeeClientMode:
    """解析客户端模式（``SHOPEE_CLIENT_MODE``）。

    规则（fail-closed，生产禁静默回退 Mock）：

    - 未显式配置时：**生产环境默认 ``live``，非生产默认 ``mock``**。
      （生产默认 live 而非 mock，杜绝"未配置即静默跑 Mock"。）
    - 显式非法值 -> ``ShopeeClientModeError``。
    - 生产环境显式设为 ``mock`` -> ``ShopeeClientModeError``（生产禁止 Mock）。
    """
    settings = _get_settings(settings)
    raw = getattr(settings, "shopee_client_mode", None) or os.environ.get(ENV_SHOPEE_CLIENT_MODE)
    prod = is_production(settings)

    if raw is None or not str(raw).strip():
        return ShopeeClientMode.LIVE if prod else ShopeeClientMode.MOCK

    value = str(raw).strip().lower()
    try:
        mode = ShopeeClientMode(value)
    except ValueError as exc:
        raise ShopeeClientModeError(
            f"未知的 {ENV_SHOPEE_CLIENT_MODE}={raw!r}（应为 mock|live）"
        ) from exc

    if prod and mode is ShopeeClientMode.MOCK:
        raise ShopeeClientModeError(
            "生产环境禁止 Mock Shopee 客户端（禁止静默回退 Mock；请配置 live 与真实凭证）"
        )
    return mode


# ---------------------------------------------------------------------------
# Live 配置校验 / 构造
# ---------------------------------------------------------------------------
def _resolve_api_environment() -> str:
    s = _get_settings(None)
    env = (
        getattr(s, "shopee_api_environment", None)
        or os.environ.get(ENV_SHOPEE_API_ENVIRONMENT)
        or "sandbox"
    ).strip().lower()
    if env not in _VALID_API_ENVIRONMENTS:
        raise ShopeeLiveConfigError(
            f"非法 {ENV_SHOPEE_API_ENVIRONMENT}={env!r}（应为 {'|'.join(_VALID_API_ENVIRONMENTS)}）"
        )
    return env


def _resolve_timeout() -> float:
    s = _get_settings(None)
    raw = getattr(s, "shopee_timeout_seconds", None)
    if raw is None or str(raw).strip() == "":
        raw = os.environ.get(ENV_SHOPEE_TIMEOUT_SECONDS)
    if raw is None or not str(raw).strip():
        return DEFAULT_TIMEOUT_SECONDS
    try:
        timeout = float(raw)
    except (TypeError, ValueError) as exc:
        raise ShopeeLiveConfigError(
            f"非法 {ENV_SHOPEE_TIMEOUT_SECONDS}={raw!r}（应为正数秒）"
        ) from exc
    if timeout <= 0:
        raise ShopeeLiveConfigError(
            f"非法 {ENV_SHOPEE_TIMEOUT_SECONDS}={raw!r}（应 > 0）"
        )
    return timeout


def _resolve_region() -> str:
    s = _get_settings(None)
    return (getattr(s, "shopee_region", None) or os.environ.get(ENV_SHOPEE_REGION) or "SG").strip().upper()


def validate_live_config(settings: Any | None = None) -> dict[str, str]:
    """校验 Live 模式所需配置；缺失/非法 -> ``ShopeeLiveConfigError``（fail-closed）。

    返回**非敏感**的配置摘要（不含 partner_key / token），仅供日志/诊断。
    """
    settings = _get_settings(settings)
    missing: list[str] = []
    if not getattr(settings, "shopee_partner_id", None):
        missing.append("SHOPEE_PARTNER_ID")
    if not getattr(settings, "shopee_partner_key", None):
        missing.append("SHOPEE_PARTNER_KEY")
    if missing:
        raise ShopeeLiveConfigError(
            "Live 模式配置不完整，拒绝构造真实客户端: " + ", ".join(missing)
        )
    environment = _resolve_api_environment()
    region = _resolve_region()
    _resolve_timeout()  # 校验超时合法
    return {"environment": environment, "region": region}


def build_live_config(settings: Any | None = None) -> ShopeeApiConfig:
    """按环境变量构造 ``ShopeeApiConfig``（不含任何 Secret）。"""
    validate_live_config(settings)
    return ShopeeApiConfig(
        region=_resolve_region(),
        environment=_resolve_api_environment(),
        timeout_seconds=_resolve_timeout(),
    )


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
def build_shopee_client(
    *,
    mode: ShopeeClientMode | str | None = None,
    settings: Any | None = None,
    config: ShopeeApiConfig | None = None,
    transport: Transport | None = None,
) -> ShopeeClient:
    """构造低层客户端（Mock 或 Live，二选一，无运行期回退）。

    - ``mode`` 省略时按 ``resolve_shopee_client_mode`` 解析。
    - ``mode=live`` 时校验 Live 配置（缺则抛 ``ShopeeLiveConfigError``）。
    - **绝不**在构造失败或请求失败时回退到 Mock（不 try/except 捕获后换 Mock）。
    """
    settings = _get_settings(settings)
    resolved = mode if mode is not None else resolve_shopee_client_mode(settings)
    if isinstance(resolved, str):
        try:
            resolved = ShopeeClientMode(resolved.strip().lower())
        except ValueError as exc:
            raise ShopeeClientModeError(f"未知客户端模式: {mode!r}") from exc

    if resolved is ShopeeClientMode.MOCK:
        if is_production(settings):
            # 双保险：即便上游绕过 resolve，也不允许生产用 Mock。
            raise ShopeeClientModeError("生产环境禁止 Mock Shopee 客户端（禁止静默回退）")
        logger.debug("Shopee client built in MOCK mode（真实联调=NOT VERIFIED）")
        return MockShopeeClient()

    # LIVE
    cfg = config if config is not None else build_live_config(settings)
    logger.debug(
        "Shopee client built in LIVE mode（environment=%s, region=%s）",
        cfg.environment,
        cfg.region,
    )
    return build_http_client(cfg, transport=transport)


@dataclass(frozen=True)
class BoundShopeeClient:
    """绑定到 (org, store) 的低层客户端（仅非敏感定位信息）。

    ``client`` 为共享的无状态低层客户端；店铺级凭证/授权上下文由服务端
    ``resolve_biz_access`` 经 ``CredentialProvider`` 解析并绑定（绝不在此持有 Secret）。
    """

    organization_id: int
    store_id: int
    client: ShopeeClient
    mode: ShopeeClientMode

    def log_context(self) -> dict[str, Any]:
        """结构化日志/审计用上下文（无 Secret）。"""
        return {
            "organization_id": self.organization_id,
            "store_id": self.store_id,
            "mode": self.mode.value,
        }

    def __repr__(self) -> str:  # 防泄漏：不含任何 token / secret
        return (
            "BoundShopeeClient("
            f"organization_id={self.organization_id}, store_id={self.store_id}, "
            f"mode={self.mode.value!r})"
        )


class ShopeeClientFactory:
    """可注入的客户端工厂（可缓存 settings / mode）。

    典型用法：
        factory = ShopeeClientFactory()
        client = factory.build()                       # 按环境决定 Mock/Live
        bound = factory.for_store(org_id, store_id)    # 绑定 org/store
    """

    def __init__(
        self,
        *,
        settings: Any | None = None,
        mode: ShopeeClientMode | str | None = None,
    ) -> None:
        self._settings = settings
        self._mode = mode

    def resolve_mode(self) -> ShopeeClientMode:
        if self._mode is not None:
            if isinstance(self._mode, ShopeeClientMode):
                return self._mode
            try:
                return ShopeeClientMode(str(self._mode).strip().lower())
            except ValueError as exc:
                raise ShopeeClientModeError(f"未知客户端模式: {self._mode!r}") from exc
        return resolve_shopee_client_mode(self._settings)

    def build(
        self, *, config: ShopeeApiConfig | None = None, transport: Transport | None = None
    ) -> ShopeeClient:
        return build_shopee_client(
            mode=self._mode, settings=self._settings, config=config, transport=transport
        )

    def for_store(self, organization_id: int, store_id: int) -> BoundShopeeClient:
        """构造绑定 (org, store) 的客户端（绑定信息仅用于日志/审计）。"""
        return BoundShopeeClient(
            organization_id=int(organization_id),
            store_id=int(store_id),
            client=self.build(),
            mode=self.resolve_mode(),
        )

    def __repr__(self) -> str:
        return f"ShopeeClientFactory(mode={self._mode!r})"


__all__ = [
    "ENV_SHOPEE_CLIENT_MODE",
    "ENV_SHOPEE_API_ENVIRONMENT",
    "ENV_SHOPEE_REGION",
    "ENV_SHOPEE_TIMEOUT_SECONDS",
    "ShopeeClientError",
    "ShopeeClientModeError",
    "ShopeeLiveConfigError",
    "ShopeeClientMode",
    "BoundShopeeClient",
    "ShopeeClientFactory",
    "is_production",
    "resolve_shopee_client_mode",
    "validate_live_config",
    "build_live_config",
    "build_shopee_client",
]
