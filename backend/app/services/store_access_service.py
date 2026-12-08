"""P2.13 店铺授权解析（拿到店铺表 → 拿到全部授权）。独立模块，避免与既有
`store_authorization_service`（店铺授权状态机）冲突。

一条 ``store_id`` 返回：店铺授权概要 + 平台应用凭证(掩码) + 各平台账号 + 本店凭证(掩码) + usable。
Agent/MCP/同步只需 store_id；明文仅服务端内部使用，接口只回掩码。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import CredentialType
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.security.tenant import TenantContext
from app.services.platform_app_credential_service import (
    PlatformApplicationCredentialService,
)
from app.services.platform_credential_service import mask_secret


def _val(x):
    return x.value if hasattr(x, "value") else (str(x) if x is not None else None)


class StoreAccessService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.db = session
        self.ctx = context

    def resolve(self, store_id: int) -> dict | None:
        store = self.db.execute(
            select(Store).where(
                Store.organization_id == self.ctx.organization_id,
                Store.id == store_id,
            )
        ).scalar_one_or_none()
        if store is None:
            return None

        accounts = list(
            self.db.execute(
                select(PlatformAccount).where(
                    PlatformAccount.organization_id == self.ctx.organization_id,
                    PlatformAccount.store_id == store.id,
                )
            ).scalars()
        )
        credentials: list[dict] = []
        for acc in accounts:
            rows = list(
                self.db.execute(
                    select(PlatformCredential).where(
                        PlatformCredential.organization_id == self.ctx.organization_id,
                        PlatformCredential.platform_account_id == acc.id,
                    )
                ).scalars()
            )
            for c in rows:
                credentials.append(
                    {
                        "account_id": acc.id,
                        "credential_type": _val(c.credential_type),
                        "status": _val(c.status),
                        "expires_at": c.expires_at.isoformat() if c.expires_at else None,
                        "scopes": c.scopes,
                        "rotated_at": c.rotated_at.isoformat() if c.rotated_at else None,
                        "masked_value": mask_secret(c.secret_value),
                    }
                )

        app_cred = PlatformApplicationCredentialService(self.db, self.ctx).masked_view(
            store.platform
        )
        has_direct_cred = any(
            x["credential_type"] in (CredentialType.ACCESS_TOKEN.value, CredentialType.API_KEY.value)
            and x["status"] == "connected"
            for x in credentials
        )
        if store.auth_method == "oauth":
            # OAuth 方式需要平台应用凭证(签名) + 有效 access_token
            usable = bool(app_cred.get("configured")) and store.auth_status == "authorized" and has_direct_cred
        else:
            # access_token / api_key 直填方式只需本店有效凭证
            usable = store.auth_status == "authorized" and has_direct_cred

        return {
            "store": {
                "id": store.id,
                "platform": _val(store.platform),
                "name": store.name,
                "external_store_id": store.external_store_id,
                "region": store.region,
                "shop_type": _val(store.shop_type),
                "merchant_id": store.merchant_id,
                "status": _val(store.status),
                "auth_method": store.auth_method,
                "auth_status": store.auth_status,
                "token_status": store.token_status,
                "token_expires_at": store.token_expires_at.isoformat()
                if store.token_expires_at
                else None,
            },
            "app_credential": app_cred,
            "accounts": [
                {
                    "id": a.id,
                    "account_type": _val(a.account_type),
                    "external_account_id": a.external_account_id,
                    "status": _val(a.status),
                }
                for a in accounts
            ],
            "credentials": credentials,
            "usable": usable,
        }


__all__ = ["StoreAccessService"]
