"""Token 管理（真实调用链的令牌生命周期协调，P2.12.1 D-08 统一接入）。

职责：在**不接触明文**的前提下，经 ``CredentialProvider``（服务端内部）协调
令牌的「校验 → 按需刷新 → 重试一次」。Adapter 仍只持 ``AccessTokenRef``（不透明），
本模块不持久化任何 token，也不把明文 token 写入日志 / DTO / 异常。

P2.12.1 D-08 统一语义（全部真实 Shopee 入口共用本协调器）：

- **临近过期主动刷新**：``ensure_usable`` 在令牌仍可用但已进入刷新窗口
  （``provider.needs_refresh``，基于 ``refresh_precheck(skew)``）时做一次**尽力而为**
  的主动刷新；主动刷新失败**不阻断**仍有效的读取（真实刷新未接入时如实降级），
  只有令牌**实际不可用**才 fail-closed。
- **401 触发刷新**：Adapter ``_call`` 捕获 ``AuthenticationError`` 后调用 ``try_refresh``，
  刷新成功则重签并**仅对幂等请求重试一次**（见 ``BaseShopeeAdapter._call``）。
- **刷新委托可插拔（unified）**：构造时可注入 ``refresher``（``ServiceTokenRefresher``
  把刷新委托给 ``TokenRefreshService``：Redis 分布式锁 + 原子保存不覆盖新版本 +
  等待重读 + 失败 fail-closed 标记授权失效）。未注入时回退到 ``provider.refresh``
  前置检查（fail-closed，向后兼容，真实刷新 NOT VERIFIED）。
- **限次不无限重试**：``max_refresh_attempts`` 默认 1；Adapter 级重试最多再多一次。
- **失败 fail-closed**：刷新失败/不可用一律抛 ``AuthenticationError``，绝不伪造成功。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .auth import CredentialProvider
from .exceptions import AuthenticationError
from .models import AccessTokenRef


@dataclass(frozen=True)
class RefreshOutcome:
    """一次刷新的结构化结果（不含明文 token）。

    - ``ok``：是否刷新成功（且令牌随后可用）。
    - ``error_type``：失败原因（非敏感；如 invalid_grant / refresher_not_configured）。
    - ``needs_reauth``：失败是否意味着授权已失效、**需要重新授权**（fail-closed 标记）。
    - ``refreshed_by_other``：是否由**其它 worker**（持锁方）完成刷新（并发等待重读）。
    """

    ok: bool
    error_type: str | None = None
    needs_reauth: bool = False
    refreshed_by_other: bool = False


@runtime_checkable
class TokenRefresher(Protocol):
    """刷新委托协议：把「真正执行刷新」交给上层（``TokenRefreshService`` 适配）。"""

    def refresh(self, token_ref: AccessTokenRef) -> RefreshOutcome: ...


class TokenManager:
    """令牌生命周期协调器（可注入 ``CredentialProvider`` / ``refresher``，便于单测）。

    典型用法（Adapter ``_call`` 内）：

    - 调用前：``ensure_usable(token_ref)`` 做一次廉价校验（不可用则刷新；临近过期则主动刷新）；
    - 调用中：捕获 ``AuthenticationError``（token 失效/过期）→ ``try_refresh`` →
      成功则**重新签名**后再试一次（由调用方重放，且仅幂等请求）。
    """

    def __init__(
        self,
        provider: CredentialProvider,
        *,
        max_refresh_attempts: int = 1,
        refresher: TokenRefresher | None = None,
        skew_seconds: int = 0,
    ) -> None:
        self._provider = provider
        self._max_refresh_attempts = max(1, int(max_refresh_attempts))
        self._refresher = refresher
        self._skew_seconds = max(0, int(skew_seconds))
        #: 最近一次刷新结果（供调用方判定是否需要重新授权；不含明文）。
        self.last_outcome: RefreshOutcome | None = None

    # --- 只读校验 ---
    def is_usable(self, token_ref: AccessTokenRef) -> bool:
        """令牌当前是否可用（存在/未过期/未撤销）。异常一律视为不可用（fail-closed）。"""
        try:
            return bool(self._provider.validate(token_ref))
        except Exception:  # noqa: BLE001 - 校验异常视为不可用（fail-closed）
            return False

    def needs_refresh(self, token_ref: AccessTokenRef) -> bool:
        """令牌是否**临近过期**（进入刷新窗口）。provider 不支持则视为 False。"""
        fn = getattr(self._provider, "needs_refresh", None)
        if fn is None:
            return False
        try:
            return bool(fn(token_ref, skew_seconds=self._skew_seconds))
        except Exception:  # noqa: BLE001 - 判定异常视为无需主动刷新（读取不被阻断）
            return False

    # --- 刷新 ---
    def try_refresh(self, token_ref: AccessTokenRef) -> bool:
        """尝试刷新令牌；成功返回 ``True``。

        注入 ``refresher`` 时委托给它（服务端统一刷新：锁/原子保存/等待重读/fail-closed）；
        否则回退到 ``provider.refresh`` 前置检查（真实刷新未接入时抛 ``AuthenticationError``
        -> 返回 False，**不伪造**刷新成功）。
        """
        if self._refresher is not None:
            try:
                outcome = self._refresher.refresh(token_ref)
            except Exception:  # noqa: BLE001 - 刷新异常一律 fail-closed
                self.last_outcome = RefreshOutcome(ok=False, error_type="refresh_error")
                return False
            self.last_outcome = outcome
            return bool(outcome.ok)
        # --- 向后兼容：provider 前置检查路径 ---
        for _ in range(self._max_refresh_attempts):
            try:
                self._provider.refresh(token_ref)
            except AuthenticationError:
                self.last_outcome = RefreshOutcome(ok=False, error_type="provider_refresh_unavailable")
                return False
            except Exception:  # noqa: BLE001 - 其它刷新异常一律 fail-closed
                self.last_outcome = RefreshOutcome(ok=False, error_type="refresh_error")
                return False
            # 刷新后校验（避免 provider 声称成功但实际不可用）
            if self.is_usable(token_ref):
                self.last_outcome = RefreshOutcome(ok=True)
                return True
        self.last_outcome = RefreshOutcome(ok=False, error_type="refresh_not_effective")
        return False

    def ensure_usable(self, token_ref: AccessTokenRef) -> None:
        """确保令牌可用。

        - 令牌可用但临近过期：做一次**尽力而为**主动刷新（失败不阻断仍有效的读取）。
        - 令牌不可用：刷新；刷新成功且可用则继续，否则 ``AuthenticationError``（fail-closed）。
        """
        if self.is_usable(token_ref):
            if self.needs_refresh(token_ref):
                # 尽力而为：主动刷新刷失败也不影响本次仍有效的读取。
                self.try_refresh(token_ref)
            return
        if self.try_refresh(token_ref) and self.is_usable(token_ref):
            return
        raise AuthenticationError("店铺 access_token 不可用（校验/刷新失败）", api_name="token.ensure")

    @property
    def last_needs_reauth(self) -> bool:
        """最近一次刷新是否判定「需重新授权」（授权失效）。"""
        return bool(self.last_outcome is not None and self.last_outcome.needs_reauth)

    def __repr__(self) -> str:  # 无 Secret
        return (
            f"TokenManager(max_refresh_attempts={self._max_refresh_attempts}, "
            f"refresher={'service' if self._refresher is not None else 'provider'}, "
            f"skew_seconds={self._skew_seconds})"
        )


__all__ = ["TokenManager", "RefreshOutcome", "TokenRefresher"]
