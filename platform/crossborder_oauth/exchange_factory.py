"""TokenExchanger 工厂：**Mock / Live 严格二选一，生产 fail-closed**。

复用后端既有客户端工厂的模式解析（``app.adapters.platforms.shopee.factory``），保持一致的安全语义：

- **非生产且未显式配置** -> 默认 ``Mock``（仅测试/显式开发）；显式 ``SHOPEE_CLIENT_MODE=mock`` 允许。
- **生产（APP_ENV=production/prod）且未显式配置** -> 默认 ``live``（绝不默认 Mock）。
- **生产显式设为 mock** -> 直接报错（禁止静默回退 Mock）。
- **live 但缺少 ``SHOPEE_PARTNER_ID`` / ``SHOPEE_PARTNER_KEY`` 或环境非法** -> 报错（fail-closed，
  绝不半配置运行、绝不降级 Mock）。
- 构造期一次性决定，运行期**绝不**因请求失败自动回退 Mock。

真实平台调用 = **NOT VERIFIED**（无凭证/无网络证据）；本工厂只负责选择与构造，不做真实联调声明。
"""
from __future__ import annotations

from typing import Any

from .exchange import MockShopeeTokenExchanger
from .real_exchange import (
    RealShopeeTokenExchanger,
    ShopeeTokenExchangeError,
    ShopeeTokenExchangeConfigError,
)


class TokenExchangerConfigError(ShopeeTokenExchangeConfigError):
    """TokenExchanger 构建期配置缺失/非法（fail-closed）。"""


def _coerce_mode(mode: Any):
    from app.adapters.platforms.shopee.factory import ShopeeClientMode

    if isinstance(mode, ShopeeClientMode):
        return mode
    try:
        return ShopeeClientMode(str(mode).strip().lower())
    except ValueError as exc:
        raise TokenExchangerConfigError(f"未知 TokenExchanger 模式: {mode!r}（应为 mock|live）") from exc


def build_token_exchanger(
    *,
    mode: Any | None = None,
    settings: Any | None = None,
    config: Any | None = None,
    transport: Any | None = None,
) -> Any:
    """构造 TokenExchanger（Mock 或 Real，二选一，fail-closed）。

    :param mode: 显式模式（mock|live|ShopeeClientMode）；省略则按环境与设置解析。
    :param settings: 设置对象（含 app_env / shopee_partner_id / shopee_partner_key /
        shopee_client_mode / shopee_api_environment / shopee_region / shopee_timeout_seconds）；
        省略则用 ``get_settings()``。
    :param config: 显式 ``ShopeeApiConfig``（测试注入；省略则 ``build_live_config`` 构造）。
    :param transport: 真实适配器注入的传输层（测试用 FakeTransport；省略用 urllib）。
    """
    from app.adapters.platforms.shopee.factory import (
        ShopeeClientMode,
        ShopeeClientModeError,
        ShopeeLiveConfigError,
        build_live_config,
        is_production,
        resolve_shopee_client_mode,
    )

    # 1) 解析模式
    if mode is None:
        try:
            resolved = resolve_shopee_client_mode(settings)
        except ShopeeClientModeError as exc:
            raise TokenExchangerConfigError(str(exc)) from exc
    else:
        resolved = _coerce_mode(mode)
        if resolved is ShopeeClientMode.MOCK and is_production(settings):
            raise TokenExchangerConfigError(
                "生产环境禁止 Mock TokenExchanger（禁止静默回退 Mock；请配置 live 与真实凭证）"
            )

    # 2) Mock（仅非生产）
    if resolved is ShopeeClientMode.MOCK:
        if is_production(settings):
            raise TokenExchangerConfigError(
                "生产环境禁止 Mock TokenExchanger（禁止静默回退 Mock）"
            )
        return MockShopeeTokenExchanger()

    # 3) Live：必须完整配置（fail-closed）
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    partner_id = getattr(settings, "shopee_partner_id", None)
    partner_key = getattr(settings, "shopee_partner_key", None)
    if not partner_id or not partner_key:
        raise TokenExchangerConfigError(
            "真实 Shopee TokenExchanger 缺少 SHOPEE_PARTNER_ID / SHOPEE_PARTNER_KEY（fail-closed）"
        )
    try:
        cfg = config if config is not None else build_live_config(settings)
    except ShopeeLiveConfigError as exc:
        raise TokenExchangerConfigError(str(exc)) from exc
    return RealShopeeTokenExchanger(
        partner_id=partner_id,
        partner_key=partner_key,
        api_config=cfg,
        transport=transport,
    )


__all__ = [
    "TokenExchangerConfigError",
    "ShopeeTokenExchangeError",
    "build_token_exchanger",
]
