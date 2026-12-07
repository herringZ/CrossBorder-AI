"""店铺生命周期服务：解绑（unbind）与重授权（reauth）。

- 复用 P2.6-002-03 的 StoreAuthorizationService / PlatformCredentialService。
- 解绑：撤销/清空该店铺所有平台账号凭证（REVOKED + secret 置空）→ 店铺 UNAUTHORIZED → 审计；
  解绑后凭证立即不可用（PlatformCredentialService.get_plaintext_internal 抛 CredentialUnusableError）。
- 重授权：店铺进入 AUTHORIZING，返回授权发起信息（OAuth 由 Platform 路由处理）。
- Shopee 官方 revoke 未确认：响应/审计标注 platform_revoke = NOT_VERIFIED，不声称平台侧已撤销。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import StoreStatus
from app.models.platform import PlatformAccount
from app.models.store import Store
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext
from app.services.audit_service import AuditService
from app.services.platform_credential_service import PlatformCredentialService
from app.services.store_authorization_service import (
    InvalidAuthorizationTransition,
    StoreAuthorizationService,
    StoreNotFoundError,
)


def _value(v) -> str:
    return v.value if hasattr(v, "value") else str(v)


class StoreLifecycleService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.store_repo = StoreRepository(session, context)
        self.store_auth = StoreAuthorizationService(session, context)
        self.cred = PlatformCredentialService(session, context)
        self.audit = AuditService(session)

    def _store(self, store_id: int) -> Store:
        store = self.store_repo.get(store_id)  # 跨租户 -> TenantAccessError
        if store is None:
            raise StoreNotFoundError("店铺不存在")
        return store

    def get_authorization(self, store_id: int) -> dict:
        return self.store_auth.get_status(store_id).as_dict()

    def unbind(self, store_id: int) -> dict:
        store = self._store(store_id)
        accounts = self.session.execute(
            select(PlatformAccount).where(
                PlatformAccount.organization_id == self.context.organization_id,
                PlatformAccount.store_id == store_id,
            )
        ).scalars().all()
        revoked = 0
        for account in accounts:
            revoked += self.cred.revoke_account_credentials(account.id)

        if _value(store.status) != StoreStatus.UNAUTHORIZED.value:
            try:
                self.store_auth.unbind(store_id)
            except InvalidAuthorizationTransition:
                store.status = StoreStatus.UNAUTHORIZED
                self.session.flush()

        self.audit.record(
            "store.unbind",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="store",
            object_id=store_id,
            detail={"credentials_revoked": revoked, "platform_revoke": "NOT_VERIFIED"},
        )
        return {
            "store_id": store_id,
            "status": StoreStatus.UNAUTHORIZED.value,
            "credentials_revoked": revoked,
            "platform_revoke": "NOT_VERIFIED",
        }

    def reauthorize(self, store_id: int) -> dict:
        self._store(store_id)
        dto = self.store_auth.begin_authorization(store_id)
        self.audit.record(
            "store.reauth",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="store",
            object_id=store_id,
            detail={"status": dto.status},
        )
        return {
            "store_id": store_id,
            "status": dto.status,
            "authorize_endpoint": "/api/v1/oauth/authorize",
            "binding": "existing_store",
            "platform": "shopee",
            "platform_oauth": "NOT_VERIFIED",
        }
