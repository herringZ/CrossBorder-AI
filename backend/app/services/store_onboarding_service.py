"""P2.13 店铺接入 Onboarding（按平台适配、封装）。

新增店铺时，用户在「店铺管理 → 新增店铺」选择平台 + 输入授权凭证（access_token / api_key）。
本服务按平台选择 Provider（封装不同平台的授权差异），创建/更新 Store + PlatformAccount，
并将凭证 **加密** 存入 PlatformCredential（按 store 隔离）。

真实平台连通性验证需真实凭证 + 网络 → 当前为 NOT_VERIFIED（不伪造）。
"""
from __future__ import annotations

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.platform import PlatformAccount
from app.models.store import Store
from app.security.tenant import TenantContext
from app.services.platform_credential_service import PlatformCredentialService


class StoreOnboardingError(Exception):
    """店铺接入参数非法。"""


class _Provider(Protocol):
    def resolve(self, credential_type: str) -> tuple[str, CredentialType]: ...
    def verify(self, credential: str) -> str: ...


class _ShopeeProvider:
    """Shopee：店铺级可取 access_token（OAuth 结果）或 api_key（自定义）；封装差异。"""

    def resolve(self, credential_type: str) -> tuple[str, CredentialType]:
        ct = str(credential_type or "access_token").strip().lower()
        if ct in ("access_token", "token", "auth_code"):
            return ("access_token", CredentialType.ACCESS_TOKEN)
        if ct == "api_key":
            return ("api_key", CredentialType.API_KEY)
        raise StoreOnboardingError("Shopee 授权方式应为 access_token 或 api_key")

    def verify(self, credential: str) -> str:
        # 真实 get_shop_info 校验需联网 + 有效 token → NOT VERIFIED（不阻断创建）
        return "NOT_VERIFIED"


class _GenericProvider:
    def resolve(self, credential_type: str) -> tuple[str, CredentialType]:
        ct = str(credential_type or "api_key").strip().lower()
        if ct in ("api_key", "apikey"):
            return ("api_key", CredentialType.API_KEY)
        return ("access_token", CredentialType.ACCESS_TOKEN)

    def verify(self, credential: str) -> str:
        return "NOT_VERIFIED"


_PROVIDERS: dict[Platform, _Provider] = {Platform.SHOPEE: _ShopeeProvider()}


def _provider_for(platform: Platform) -> _Provider:
    return _PROVIDERS.get(platform, _GenericProvider())


class StoreOnboardingService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.db = session
        self.ctx = context

    def onboard(
        self,
        *,
        platform: str,
        name: str,
        external_store_id: str,
        region: str | None = None,
        shop_type: ShopType = ShopType.UNKNOWN,
        credential_type: str = "access_token",
        credential: str,
        refresh_token: str | None = None,
        scopes: str | None = None,
    ) -> dict:
        if not credential or not str(credential).strip():
            raise StoreOnboardingError("授权凭证不能为空")
        if not external_store_id:
            raise StoreOnboardingError("店铺 Shop ID 不能为空")
        try:
            plat = Platform(str(platform).strip().lower())
        except ValueError as exc:
            raise StoreOnboardingError(f"未知平台: {platform!r}") from exc

        provider = _provider_for(plat)
        auth_method, ctype = provider.resolve(credential_type)
        verify = provider.verify(credential)

        store = self.db.execute(
            select(Store).where(
                Store.organization_id == self.ctx.organization_id,
                Store.platform == plat,
                Store.external_store_id == str(external_store_id),
            )
        ).scalar_one_or_none()
        if store is None:
            store = Store(
                organization_id=self.ctx.organization_id,
                platform=plat,
                name=name,
                external_store_id=str(external_store_id),
                region=region,
                shop_type=shop_type,
                status=StoreStatus.AUTHORIZED,
                auth_method=auth_method,
                auth_status="authorized",
                token_status="valid",
            )
            self.db.add(store)
            self.db.flush()
        else:
            store.name = name
            store.region = region
            store.shop_type = shop_type
            store.status = StoreStatus.AUTHORIZED
            store.auth_method = auth_method
            store.auth_status = "authorized"
            store.token_status = "valid"

        account = self.db.execute(
            select(PlatformAccount).where(
                PlatformAccount.organization_id == self.ctx.organization_id,
                PlatformAccount.platform == plat,
                PlatformAccount.external_account_id == str(external_store_id),
            )
        ).scalar_one_or_none()
        if account is None:
            account = PlatformAccount(
                organization_id=self.ctx.organization_id,
                store_id=store.id,
                platform=plat,
                account_type=AccountType.SHOP,
                external_account_id=str(external_store_id),
                status=AccountStatus.CONNECTED,
            )
            self.db.add(account)
            self.db.flush()
        else:
            account.store_id = store.id
            account.status = AccountStatus.CONNECTED

        pcs = PlatformCredentialService(self.db, self.ctx)
        pcs.save_credential(account.id, ctype, credential, scopes=scopes)
        if refresh_token:
            pcs.save_credential(account.id, CredentialType.REFRESH_TOKEN, refresh_token)

        self.db.commit()
        return {
            "store_id": store.id,
            "platform": plat.value,
            "external_store_id": str(external_store_id),
            "auth_method": auth_method,
            "credential_type": ctype.value,
            "verify": verify,
        }


__all__ = ["StoreOnboardingService", "StoreOnboardingError"]
