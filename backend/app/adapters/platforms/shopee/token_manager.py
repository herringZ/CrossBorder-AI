"""Token 管理（真实调用链的令牌生命周期协调）。

职责：在**不接触明文**的前提下，经 ``CredentialProvider``（服务端内部）协调
令牌的「校验 → 按需刷新 → 重试一次」。Adapter 仍只持 ``AccessTokenRef``（不透明），
本模块不持久化任何 token，也不把明文 token 写入日志 / DTO / 异常。

真实刷新 = **NOT VERIFIED**：``ShopeeCredentialProvider.refresh`` 依赖 P2.6-002
``TokenRefresher`` 与真实 OAuth 端点（本批无凭证、未联调），在需要真实刷新时
会抛 ``AuthenticationError``。本模块如实传播该结果（fail-closed），不伪造刷新成功。
"""
from __future__ import annotations

from .auth import CredentialProvider
from .exceptions import AuthenticationError
from .models import AccessTokenRef


class TokenManager:
    """令牌生命周期协调器（可注入 ``CredentialProvider``，便于单测）。

    典型用法（Adapter ``_call`` 内）：

    - 调用前：``ensure_usable(token_ref)`` 做一次廉价校验（无效则尝试刷新）；
    - 调用中：捕获 ``AuthenticationError``（token 失效/过期）→ ``try_refresh`` →
      成功则**重新签名**后再试一次（由调用方重放）。
    """

    def __init__(self, provider: CredentialProvider, *, max_refresh_attempts: int = 1) -> None:
        self._provider = provider
        self._max_refresh_attempts = max(0, int(max_refresh_attempts))

    # --- 只读校验 ---
    def is_usable(self, token_ref: AccessTokenRef) -> bool:
        """令牌当前是否可用（存在/未过期/未撤销）。异常一律视为不可用（fail-closed）。"""
        try:
            return bool(self._provider.validate(token_ref))
        except Exception:  # noqa: BLE001 - 校验异常视为不可用（fail-closed）
            return False

    # --- 刷新 ---
    def try_refresh(self, token_ref: AccessTokenRef) -> bool:
        """尝试刷新令牌；成功返回 ``True`` 并再次校验可用性。

        真实刷新未接入时 ``provider.refresh`` 会抛 ``AuthenticationError`` -> 返回 False，
        **不伪造**刷新成功。
        """
        for _ in range(self._max_refresh_attempts):
            try:
                self._provider.refresh(token_ref)
            except AuthenticationError:
                return False
            except Exception:  # noqa: BLE001 - 其它刷新异常一律 fail-closed
                return False
            # 刷新后校验（避免 provider 声称成功但实际不可用）
            if self.is_usable(token_ref):
                return True
        return False

    def ensure_usable(self, token_ref: AccessTokenRef) -> None:
        """确保令牌可用；不可用则尝试刷新；仍不可用 -> ``AuthenticationError``。"""
        if self.is_usable(token_ref):
            return
        if self.try_refresh(token_ref):
            return
        raise AuthenticationError("店铺 access_token 不可用（校验/刷新失败）", api_name="token.ensure")

    def __repr__(self) -> str:  # 无 Secret
        return f"TokenManager(max_refresh_attempts={self._max_refresh_attempts})"


__all__ = ["TokenManager"]
