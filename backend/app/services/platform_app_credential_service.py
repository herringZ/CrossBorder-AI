"""P2.13 平台应用凭证服务（凭证产品化）。

- 应用凭证（Partner/App ID + App Secret）加密入库，按 (organization_id, platform) 唯一。
- 与店铺授权凭证（PlatformCredential: access/refresh token）分离，不重复。
- 复用现有 ``app.core.crypto``（EncryptedString，主密钥来自 env/KMS）。
- API 只暴露掩码；resolve 供 OAuth authorize/callback 使用。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.models.enums import AppCredentialMode, Platform
from app.models.platform import PlatformApplicationCredential
from app.security.tenant import TenantContext

_MASK = "***"


class AppCredentialConfigError(Exception):
    """应用凭证配置非法（fail-closed）。"""


def _mask(value: str | None) -> str:
    if not value:
        return _MASK
    return _MASK + value[-4:] if len(value) > 4 else _MASK


class PlatformApplicationCredentialService:
    """平台应用凭证的读取/写入/掩码/解析。"""

    def __init__(self, session: Session, context: TenantContext) -> None:
        self.db = session
        self.ctx = context

    def _get(self, platform: Platform = Platform.SHOPEE) -> PlatformApplicationCredential | None:
        return self.db.execute(
            select(PlatformApplicationCredential).where(
                PlatformApplicationCredential.organization_id == self.ctx.organization_id,
                PlatformApplicationCredential.platform == platform,
            )
        ).scalar_one_or_none()

    def resolve(self, platform: Platform = Platform.SHOPEE) -> tuple[int, str] | None:
        """返回 (partner_id, partner_key 明文) 供 OAuth 使用；未配置返回 None。"""
        row = self._get(platform)
        if row is None:
            return None
        try:
            pid = int(str(row.partner_id))
        except (TypeError, ValueError):
            return None
        return (pid, row.app_secret)  # app_secret 经 EncryptedString 读出为明文

    def masked_view(self, platform: Platform = Platform.SHOPEE) -> dict:
        row = self._get(platform)
        if row is None:
            return {"configured": False, "platform": platform.value}
        return {
            "configured": True,
            "platform": row.platform.value,
            "mode": row.mode.value,
            "partner_id": row.partner_id,
            "app_secret_masked": _mask(row.app_secret),
            "has_secret": bool(row.app_secret),
            "status": row.status,
            "oauth_callback_uri": row.oauth_callback_uri,
            "encryption_key_version": row.encryption_key_version,
        }

    def upsert(
        self,
        *,
        partner_id: str,
        app_secret: str,
        mode: AppCredentialMode = AppCredentialMode.PLATFORM_MANAGED,
        oauth_callback_uri: str | None = None,
        platform: Platform = Platform.SHOPEE,
    ) -> dict:
        if not str(partner_id).strip().isdigit():
            raise AppCredentialConfigError("partner_id 必须为数字")
        if not app_secret or not str(app_secret).strip():
            raise AppCredentialConfigError("app_secret 不能为空")
        row = self._get(platform)
        if row is None:
            row = PlatformApplicationCredential(
                organization_id=self.ctx.organization_id,
                platform=platform,
                mode=mode,
                partner_id=str(partner_id),
                app_secret=app_secret,
                encryption_key_version=crypto.current_key_version(),
                oauth_callback_uri=oauth_callback_uri,
            )
            self.db.add(row)
        else:
            row.partner_id = str(partner_id)
            row.app_secret = app_secret
            row.mode = mode
            row.encryption_key_version = crypto.current_key_version()
            row.oauth_callback_uri = oauth_callback_uri
        self.db.flush()
        return self.masked_view(platform)

    def delete(self, platform: Platform = Platform.SHOPEE) -> bool:
        row = self._get(platform)
        if row is None:
            return False
        self.db.delete(row)
        self.db.flush()
        return True


__all__ = ["PlatformApplicationCredentialService", "AppCredentialConfigError"]
