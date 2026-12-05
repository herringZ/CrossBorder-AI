"""平台 Token 服务端加密保存 + 防泄漏视图。

- 存储：复用 P1-004 的 ``EncryptedString`` 列（底层 ``app.core.crypto`` Fernet/MultiFernet），
  写入明文、库内即密文；本模块不自己实现加密算法，而是**调用**后端加密接口。
- 防泄漏：对外只暴露 ``TokenView``（无 secret）；``mask_secret`` 恒返回掩码；
  Token 明文绝不经日志/返回值/MCP 响应传出。
- 租户：读写前用 ``assert_tenant_access`` 校验账号归属当前租户（复用 P1-003）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.models.enums import AccountStatus, CredentialType
from app.models.platform import PlatformAccount, PlatformCredential
from app.security.tenant import TenantContext, assert_tenant_access

from .common import utcnow

MASK = "***"


def mask_secret(value: str | None) -> str:
    """恒返回掩码（不泄露长度/内容）。"""
    return MASK if value else MASK


def secure_encrypt(plaintext: str) -> str:
    """显式调用 P1-004 加密接口（供单测/需要脱离 ORM 的场景）。"""
    return crypto.encrypt(plaintext)


def secure_decrypt(ciphertext: str) -> str:
    """显式调用 P1-004 解密接口。"""
    return crypto.decrypt(ciphertext)


@dataclass(frozen=True)
class TokenView:
    """对外安全视图：只含元数据，绝不含 secret。"""

    credential_type: str
    present: bool
    expires_at: datetime | None
    rotated_at: datetime | None
    status: str
    encryption_key_version: int

    def as_dict(self) -> dict:
        return {
            "credential_type": self.credential_type,
            "present": self.present,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "rotated_at": self.rotated_at.isoformat() if self.rotated_at else None,
            "status": self.status,
            "encryption_key_version": self.encryption_key_version,
        }


def _value(enum_or_scalar) -> str:
    return enum_or_scalar.value if hasattr(enum_or_scalar, "value") else str(enum_or_scalar)


class TokenVault:
    """平台凭证保险库（服务端加密 + 租户隔离）。"""

    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context

    # --- 内部 ---
    def _account(self, account_id: int) -> PlatformAccount:
        acct = self.session.get(PlatformAccount, account_id)
        if acct is None:
            raise ValueError(f"平台账号不存在: {account_id}")
        assert_tenant_access(self.context, acct)  # 跨租户 -> TenantAccessError
        return acct

    def _get_cred(self, account_id: int, ctype: CredentialType) -> PlatformCredential | None:
        return self.session.execute(
            select(PlatformCredential).where(
                PlatformCredential.organization_id == self.context.organization_id,
                PlatformCredential.platform_account_id == account_id,
                PlatformCredential.credential_type == ctype,
            )
        ).scalar_one_or_none()

    def _upsert(self, account_id: int, ctype: CredentialType, value: str,
                expires_at: datetime | None) -> None:
        now = utcnow()
        cred = self._get_cred(account_id, ctype)
        if cred is None:
            cred = PlatformCredential(
                organization_id=self.context.organization_id,
                platform_account_id=account_id,
                credential_type=ctype,
                secret_value=value,
                expires_at=expires_at,
                encryption_key_version=crypto.current_key_version(),
                rotated_at=now,
                status=AccountStatus.CONNECTED,
            )
            self.session.add(cred)
        else:
            cred.secret_value = value  # EncryptedString 写库自动加密
            cred.expires_at = expires_at
            cred.encryption_key_version = crypto.current_key_version()
            cred.rotated_at = now
            cred.status = AccountStatus.CONNECTED

    # --- 对外 ---
    def save_tokens(
        self,
        account_id: int,
        *,
        access_token: str,
        refresh_token: str | None = None,
        access_expires_in: int = 14400,
        refresh_expires_in: int = 2592000,
        scopes: str | None = None,
    ) -> None:
        """保存（或轮换）access/refresh token；库内加密，明文不落日志。"""
        self._account(account_id)
        now = utcnow()
        self._upsert(
            account_id, CredentialType.ACCESS_TOKEN, access_token,
            now + timedelta(seconds=access_expires_in),
        )
        if refresh_token is not None:
            self._upsert(
                account_id, CredentialType.REFRESH_TOKEN, refresh_token,
                now + timedelta(seconds=refresh_expires_in),
            )
        if scopes is not None:
            for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
                cred = self._get_cred(account_id, ctype)
                if cred is not None:
                    cred.scopes = scopes
        self.session.commit()

    def get_token(self, account_id: int, credential_type: CredentialType) -> str | None:
        """读取明文 token（**仅供服务端 Service 内部使用，禁止日志/外传**）。"""
        self._account(account_id)
        cred = self._get_cred(account_id, credential_type)
        return cred.secret_value if cred is not None else None

    def mark_status(self, account_id: int, status: AccountStatus) -> None:
        self._account(account_id)
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            cred = self._get_cred(account_id, ctype)
            if cred is not None:
                cred.status = status
        self.session.commit()

    def safe_view(self, account_id: int) -> list[TokenView]:
        """安全视图（无 secret），用于 API/MCP 响应。"""
        self._account(account_id)
        views: list[TokenView] = []
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            cred = self._get_cred(account_id, ctype)
            if cred is None:
                continue
            views.append(
                TokenView(
                    credential_type=_value(cred.credential_type),
                    present=True,
                    expires_at=cred.expires_at,
                    rotated_at=cred.rotated_at,
                    status=_value(cred.status),
                    encryption_key_version=cred.encryption_key_version,
                )
            )
        return views

    def safe_summary(self, account_id: int) -> dict:
        """MCP/提示安全的摘要：仅布尔与元数据，绝无 token 明文。"""
        views = self.safe_view(account_id)
        return {
            "account_id": account_id,
            "credentials": [v.as_dict() for v in views],
            "has_access_token": any(v.credential_type == "access_token" for v in views),
            "has_refresh_token": any(v.credential_type == "refresh_token" for v in views),
        }
