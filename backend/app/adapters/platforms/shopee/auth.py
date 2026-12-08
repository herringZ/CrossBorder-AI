"""统一 CredentialProvider（契约 §2.2）。

作用域区分 **平台应用 / 组织 / 店铺**：
- 平台应用级：Partner ID / Partner Key（签名用），由平台统一配置，非卖家提供。
- 组织机构级：组织（tenant）维度访问校验（org+store 权限）。
- 店铺级：OAuth access_token / refresh_token（加密存储于 PlatformCredential）。

安全不变量：
- **Secret 绝不作普通业务参数传递**：Adapter 只拿 ``AccessTokenRef``（不透明引用）。
- 明文 secret 只在本模块内部经 ``resolve_access_token`` 解引用，仅用于构造签名请求，
  **不进入 DTO / 日志 / Prompt / MCP（Brief 约束 4）**。
- 支持凭证 ``validate / invalidate / refresh``（复用 P2.6-002 PlatformCredentialService /
  PlatformAppCredentialService）。
- 读取经 org+store 权限校验（assert_tenant_access）。

凭证模式由平台配置/官方协议决定，本模块以抽象 ``CredentialProvider`` 定义接口，
Shopee 实现 ``ShopeeCredentialProvider``；后续可扩展其它平台 Provider。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.models.enums import CredentialType
from app.services.platform_app_credentials import (
    PlatformAppCredentialError,
    PlatformAppCredentialService,
)
from app.services.platform_credential_service import (
    CredentialUnusableError,
    PlatformCredentialService,
)

from .exceptions import AuthenticationError, CredentialMissingError
from .models import AccessTokenRef


@dataclass(frozen=True)
class ToolCredential:
    """平台应用级凭证（仅服务端内部使用；repr 隐藏明文）。"""

    partner_id: int
    partner_key: str

    def __repr__(self) -> str:
        return f"ToolCredential(partner_id={self.partner_id}, partner_key=***)"


@dataclass(frozen=True)
class StoreToken:
    """店铺级 token 解引用结果（仅服务端内部使用；repr 隐藏明文）。"""

    access_token: str

    def __repr__(self) -> str:
        return "StoreToken(access_token=***)"


@runtime_checkable
class CredentialProvider(Protocol):
    """抽象凭证 Provider 接口。"""

    def validate(self, token_ref: AccessTokenRef) -> bool: ...

    def invalidate(self, token_ref: AccessTokenRef) -> None: ...

    def refresh(self, token_ref: AccessTokenRef) -> None: ...

    def resolve_access_token(self, token_ref: AccessTokenRef) -> StoreToken: ...

    def app_credentials(self) -> ToolCredential: ...


class ShopeeCredentialProvider:
    """Shopee 凭证 Provider：平台应用级 partner_key + 店铺级 access_token。"""

    def __init__(
        self,
        token_service: PlatformCredentialService,
        app_service: PlatformAppCredentialService,
        *,
        platform_account_id: int,
    ) -> None:
        self._tokens = token_service
        self._apps = app_service
        self._account_id = platform_account_id

    # --- 店铺级 ---
    def validate(self, token_ref: AccessTokenRef) -> bool:
        """校验 access_token 是否有效（存在且未过期/未 revoke）。"""
        try:
            tok = self._tokens.get_plaintext_internal(self._account_id, CredentialType.ACCESS_TOKEN)
        except CredentialUnusableError:
            return False
        except Exception:  # noqa: BLE001 - 其它异常一律视为不可用（fail-closed）
            return False
        if not tok:
            return False
        return not self._tokens.is_expired(self._account_id, CredentialType.ACCESS_TOKEN)

    def invalidate(self, token_ref: AccessTokenRef) -> None:
        """使凭证失效（revoke，清除敏感值）。"""
        self._tokens.revoke_account_credentials(self._account_id, purge_secret=True)
        # revoke 已将凭证置 REVOKED 并清除敏感值；解绑后立即不可用。

    def needs_refresh(self, token_ref: AccessTokenRef, *, skew_seconds: int = 300) -> bool:
        """令牌是否临近过期（进入刷新窗口）——供 ``TokenManager`` 做**主动刷新**判定。

        仅当 **access token 维度的临近/已过期** 才返回 True（missing refresh token /
        refresh token 不可用属于「不可刷新」，不在此处主动刷新）。判定异常一律 False
        （不因探测失败阻断仍有效的读取）。
        """
        try:
            pre = self._tokens.refresh_precheck(self._account_id, skew_seconds=int(skew_seconds))
        except Exception:  # noqa: BLE001 - 探测异常视为无需主动刷新（fail-safe）
            return False
        if not pre.get("should_refresh"):
            return False
        return str(pre.get("reason") or "").startswith("access_token")

    def refresh(self, token_ref: AccessTokenRef) -> None:
        """刷新前置检查（真实刷新由 P2.6-002 TokenRefresher 负责；此处 fail-closed）。"""
        pre = self._tokens.refresh_precheck(self._account_id)
        if not pre["should_refresh"] and pre["reason"] not in ("not_due",):
            raise AuthenticationError(
                f"凭证刷新不可用（{pre['reason']}）", api_name="credential.refresh"
            )
        # 真实刷新需外部 OAuth 服务；本批未接真实平台 -> 不臆造实现。
        # 若无需刷新则直接 no-op；若需要刷新则提示由 TokenRefresher 处理。
        if pre["should_refresh"]:
            raise AuthenticationError(
                "刷新需 P2.6-002 TokenRefresher（真实刷新 NOT VERIFIED）",
                api_name="credential.refresh",
            )

    def resolve_access_token(self, token_ref: AccessTokenRef) -> StoreToken:
        """内部解引用 access_token（明文只在本进程内用于签名，不出 DTO/日志）。"""
        try:
            tok = self._tokens.get_plaintext_internal(self._account_id, CredentialType.ACCESS_TOKEN)
        except CredentialUnusableError as exc:
            raise AuthenticationError("凭证不可用", api_name="credential") from exc
        if not tok:
            raise CredentialMissingError("店铺 access_token 缺失", api_name="credential")
        return StoreToken(access_token=tok)

    # --- 平台应用级 ---
    def app_credentials(self) -> ToolCredential:
        try:
            partner_id, partner_key = self._apps.require()
        except PlatformAppCredentialError as exc:
            raise CredentialMissingError("平台应用凭证未配置", api_name="credential") from exc
        return ToolCredential(partner_id=int(partner_id), partner_key=partner_key)


def make_access_token_ref(credential_id: int) -> AccessTokenRef:
    """构造不透明令牌引用（不含明文）。"""
    return AccessTokenRef(credential_id=credential_id)
