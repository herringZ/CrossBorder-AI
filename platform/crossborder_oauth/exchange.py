"""Code 兑换 / Token 刷新 的 **TokenExchanger 抽象** 与 **Mock 实现**。

本模块只定义**抽象协议** ``TokenExchanger`` 与数据结构 ``TokenPair``，以及仅用于
测试/显式开发的 ``MockShopeeTokenExchanger``（``is_mock=True``，不联网、不伪造真实返回）。

真实 Shopee 兑换适配器见 ``real_exchange.py``（``RealShopeeTokenExchanger``），工厂/模式选择与
生产 fail-closed 见 ``exchange_factory.py``。**生产不得默认使用 Mock**。

协议方法签名（保留抽象，向后兼容地扩展可选账号定位入参）：
- ``exchange_code(code, redirect_uri, code_verifier=None, *, shop_id=None, main_account_id=None)``
- ``refresh(refresh_token, *, shop_id=None, merchant_id=None)``

官方 token/get 需要 ``shop_id`` 或 ``main_account_id`` 之一定位账号；refresh 需要
``shop_id`` 或 ``merchant_id`` 之一。Mock 接受并忽略这些参数（无联网）。
"""
from __future__ import annotations

import itertools
import secrets
from dataclasses import dataclass
from typing import Protocol

from .errors import TokenExchangeError


@dataclass(frozen=True)
class TokenPair:
    """兑换/刷新得到的 token 对（服务端内部使用，绝不入日志/响应）。

    真实返回字段映射（官方《Authorization and Authentication》§GetAccesstoken /
    §RefreshAccessToken）：
    - ``access_token`` 有效期 4h（``expire_in`` 秒）；
    - ``refresh_token`` 有效期 30d；
    - ``external_account_id`` = shop_id（店铺）/ merchant_id（主账号）等，用于定位账号。
    """

    access_token: str
    refresh_token: str
    access_expires_in: int = 14400          # 4h（官方 access_token 有效期）
    refresh_expires_in: int = 2592000       # 30d
    external_account_id: str | None = None  # Shopee 返回的 shop_id/merchant_id（真实时用于定位账号）
    shop_id: str | None = None
    merchant_id: str | None = None


class TokenExchanger(Protocol):
    is_mock: bool

    def exchange_code(
        self,
        code: str,
        redirect_uri: str,
        code_verifier: str | None = None,
        *,
        shop_id: int | str | None = None,
        main_account_id: int | str | None = None,
    ) -> TokenPair: ...

    def refresh(
        self,
        refresh_token: str,
        *,
        shop_id: int | str | None = None,
        merchant_id: int | str | None = None,
    ) -> TokenPair: ...


class MockShopeeTokenExchanger:
    """Mock 兑换器：确定性返回 MOCK token，绝不联网。**仅测试/显式开发使用**。"""

    is_mock = True

    def __init__(self, fail_refresh: bool = False) -> None:
        self._counter = itertools.count(1)
        self.fail_refresh = fail_refresh

    def exchange_code(
        self,
        code: str,
        redirect_uri: str,
        code_verifier: str | None = None,
        *,
        shop_id: int | str | None = None,
        main_account_id: int | str | None = None,
    ) -> TokenPair:
        if not code:
            raise TokenExchangeError("缺少 authorization code")
        if code.upper() == "REVOKED":
            raise TokenExchangeError("mock: code 已被撤销")
        n = next(self._counter)
        external = str(shop_id) if shop_id is not None else (
            str(main_account_id) if main_account_id is not None else "MOCK-ACCOUNT-1"
        )
        return TokenPair(
            access_token=f"MOCK_ACCESS_{n}_{secrets.token_hex(6)}",
            refresh_token=f"MOCK_REFRESH_{n}_{secrets.token_hex(6)}",
            external_account_id=external,
            shop_id=str(shop_id) if shop_id is not None else None,
        )

    def refresh(
        self,
        refresh_token: str,
        *,
        shop_id: int | str | None = None,
        merchant_id: int | str | None = None,
    ) -> TokenPair:
        if self.fail_refresh:
            raise TokenExchangeError("mock: refresh 失败（用于测试退避/告警）")
        if not refresh_token:
            raise TokenExchangeError("缺少 refresh_token")
        n = next(self._counter)
        return TokenPair(
            access_token=f"MOCK_ACCESS_R{n}_{secrets.token_hex(6)}",
            refresh_token=f"MOCK_REFRESH_R{n}_{secrets.token_hex(6)}",
        )


__all__ = [
    "TokenPair",
    "TokenExchanger",
    "MockShopeeTokenExchanger",
]
