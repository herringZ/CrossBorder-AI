"""Code 兑换 / Token 刷新 的 exchanger 抽象与 **Mock 实现**。

⚠️ 无真实 Shopee 授权：这里只提供 **MockShopeeTokenExchanger**，不发起任何网络请求，
   返回的 token 均为 MOCK 占位值（``is_mock=True``）。真实接入需替换为调用
   ``POST /api/v2/auth/token/get`` 与 ``POST /api/v2/auth/access_token/get``（见
   docs/SHOPEE_INTEGRATION.md §5/§6），当前不伪造真实返回。
"""
from __future__ import annotations

import itertools
import secrets
from dataclasses import dataclass
from typing import Protocol

from .errors import TokenExchangeError


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    access_expires_in: int = 14400          # 4h（官方 access_token 有效期）
    refresh_expires_in: int = 2592000       # 30d
    external_account_id: str | None = None  # Shopee 返回的 shop_id/merchant_id（真实时用于定位账号）


class TokenExchanger(Protocol):
    is_mock: bool

    def exchange_code(
        self, code: str, redirect_uri: str, code_verifier: str | None = None
    ) -> TokenPair: ...

    def refresh(self, refresh_token: str) -> TokenPair: ...


class MockShopeeTokenExchanger:
    """Mock 兑换器：确定性返回 MOCK token，绝不联网。"""

    is_mock = True

    def __init__(self, fail_refresh: bool = False) -> None:
        self._counter = itertools.count(1)
        self.fail_refresh = fail_refresh

    def exchange_code(
        self, code: str, redirect_uri: str, code_verifier: str | None = None
    ) -> TokenPair:
        if not code:
            raise TokenExchangeError("缺少 authorization code")
        if code.upper() == "REVOKED":
            raise TokenExchangeError("mock: code 已被撤销")
        n = next(self._counter)
        return TokenPair(
            access_token=f"MOCK_ACCESS_{n}_{secrets.token_hex(6)}",
            refresh_token=f"MOCK_REFRESH_{n}_{secrets.token_hex(6)}",
            external_account_id="MOCK-ACCOUNT-1",
        )

    def refresh(self, refresh_token: str) -> TokenPair:
        if self.fail_refresh:
            raise TokenExchangeError("mock: refresh 失败（用于测试退避/告警）")
        if not refresh_token:
            raise TokenExchangeError("缺少 refresh_token")
        n = next(self._counter)
        return TokenPair(
            access_token=f"MOCK_ACCESS_R{n}_{secrets.token_hex(6)}",
            refresh_token=f"MOCK_REFRESH_R{n}_{secrets.token_hex(6)}",
        )
