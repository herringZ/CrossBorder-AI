"""平台凭证服务（P2.6-002-03）。

- 加解密复用现有 `EncryptedString` 列（底层 `app.core.crypto`），不自行实现算法。
- 状态：connected / expired / invalid / revoked；`expires_at` 判定；刷新前置检查。
- **DTO 只返回状态/到期时间/掩码/版本，绝不返回明文 Token/Secret**。
- 异常信息不泄露内部细节（不含 id/token）。
- 租户隔离：账号归属经 `assert_tenant_access` 校验。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core import crypto
from app.models.enums import AccountStatus, CredentialType
from app.models.platform import PlatformAccount, PlatformCredential
from app.repositories.platform_credential import PlatformCredentialRepository
from app.security.tenant import TenantAccessError, TenantContext, assert_tenant_access

_MASK = "***"


class CredentialError(Exception):
    """凭证错误基类（消息不得含明文/内部细节）。"""


class CredentialNotFoundError(CredentialError):
    pass


class PlatformAccountNotFoundError(CredentialError):
    pass


class InvalidCredentialStatusTransition(CredentialError):
    pass


class CredentialUnusableError(CredentialError):
    """凭证不可用（已 revoke/invalid），拒绝使用。"""


def _value(v) -> str:
    return v.value if hasattr(v, "value") else str(v)


def mask_secret(value: str | None) -> str:
    """掩码：仅显示末 4 位（不泄露长度以外的信息）。"""
    if not value:
        return _MASK
    return _MASK + value[-4:] if len(value) > 4 else _MASK


@dataclass(frozen=True)
class CredentialDTO:
    credential_type: str
    status: str
    expires_at: datetime | None
    rotated_at: datetime | None
    encryption_key_version: int
    masked_value: str
    present: bool = True

    def as_dict(self) -> dict:
        return {
            "credential_type": self.credential_type,
            "status": self.status,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "rotated_at": self.rotated_at.isoformat() if self.rotated_at else None,
            "encryption_key_version": self.encryption_key_version,
            "masked_value": self.masked_value,
            "present": self.present,
        }


_ALLOWED_TRANSITIONS: dict[AccountStatus, set[AccountStatus]] = {
    AccountStatus.CONNECTED: {AccountStatus.EXPIRED, AccountStatus.INVALID, AccountStatus.REVOKED},
    AccountStatus.EXPIRED: {AccountStatus.CONNECTED, AccountStatus.INVALID, AccountStatus.REVOKED},
    AccountStatus.INVALID: {AccountStatus.REVOKED},
    AccountStatus.REVOKED: set(),
}


class PlatformCredentialService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.repo = PlatformCredentialRepository(session, context)

    # --- internal ---
    def _account(self, account_id: int) -> PlatformAccount:
        account = self.session.get(PlatformAccount, account_id)
        if account is None:
            raise PlatformAccountNotFoundError("平台账号不存在")
        assert_tenant_access(self.context, account)  # 跨租户 -> TenantAccessError
        return account

    def _get_or_none(self, account_id: int, ctype: CredentialType) -> PlatformCredential | None:
        self._account(account_id)
        return self.repo.get_by_account_type(account_id, ctype)

    def _upsert(self, account_id: int, ctype: CredentialType, value: str, expires_at: datetime | None) -> None:
        now = datetime.utcnow()
        cred = self.repo.get_by_account_type(account_id, ctype)
        if cred is None:
            cred = PlatformCredential(
                organization_id=self.context.organization_id,
                platform_account_id=account_id,
                credential_type=ctype,
                secret_value=value,  # EncryptedString 写库自动加密
                expires_at=expires_at,
                encryption_key_version=crypto.current_key_version(),
                rotated_at=now,
                status=AccountStatus.CONNECTED,
            )
            self.session.add(cred)
        else:
            cred.secret_value = value
            cred.expires_at = expires_at
            cred.encryption_key_version = crypto.current_key_version()
            cred.rotated_at = now
            cred.status = AccountStatus.CONNECTED

    def _effective_status(self, cred: PlatformCredential, now: datetime | None = None) -> str:
        now = now or datetime.utcnow()
        status = _value(cred.status)
        if status == AccountStatus.CONNECTED.value and cred.expires_at and cred.expires_at <= now:
            return AccountStatus.EXPIRED.value
        return status

    def _to_dto(self, cred: PlatformCredential, now: datetime | None = None) -> CredentialDTO:
        return CredentialDTO(
            credential_type=_value(cred.credential_type),
            status=self._effective_status(cred, now),
            expires_at=cred.expires_at,
            rotated_at=cred.rotated_at,
            encryption_key_version=cred.encryption_key_version,
            masked_value=mask_secret(cred.secret_value),
            present=True,
        )

    # --- public ---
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
        """保存/轮换 token；库内加密。不负责 commit（由调用方事务提交）。"""
        self._account(account_id)
        now = datetime.utcnow()
        self._upsert(account_id, CredentialType.ACCESS_TOKEN, access_token,
                     now + timedelta(seconds=access_expires_in))
        if refresh_token is not None:
            self._upsert(account_id, CredentialType.REFRESH_TOKEN, refresh_token,
                         now + timedelta(seconds=refresh_expires_in))
        # P2.12.2 TASK-01：先 flush 让新建（尚未入库）的凭证可被查询到，
        # 保证授权 scope 快照能可靠写入 access/refresh 两行（此前依赖 autoflush 的隐式行为）。
        if scopes is not None:
            self.session.flush()
            for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
                cred = self.repo.get_by_account_type(account_id, ctype)
                if cred is not None:
                    cred.scopes = scopes
        self.session.flush()

    def save_credential(
        self,
        account_id: int,
        credential_type: CredentialType,
        value: str,
        *,
        expires_at: datetime | None = None,
        scopes: str | None = None,
    ) -> None:
        """通用凭证写入（access_token / refresh_token / api_key），加密入库；可带 scopes。"""
        self._upsert(account_id, credential_type, value, expires_at)
        if scopes is not None:
            cred = self.repo.get_by_account_type(account_id, credential_type)
            if cred is not None:
                cred.scopes = scopes

    def get_plaintext_internal(self, account_id: int, credential_type: CredentialType) -> str | None:
        """读取明文 token：**仅供服务端内部使用（如刷新），禁止日志/响应/DTO 外传**。

        已 revoke/invalid 的凭证 **不可用**，抛 CredentialUnusableError（解绑后立即拒绝使用）。
        """
        cred = self._get_or_none(account_id, credential_type)
        if cred is None:
            return None
        if _value(cred.status) in (AccountStatus.REVOKED.value, AccountStatus.INVALID.value):
            raise CredentialUnusableError("凭证不可用")
        return cred.secret_value

    def revoke_account_credentials(self, account_id: int, *, purge_secret: bool = True) -> int:
        """解绑：将账号所有凭证置 REVOKED，并可清除敏感值（secret 置空，库内加密空串）。

        返回处理的凭证数量。解绑后这些凭证立即不可用（get_plaintext_internal 抛错）。
        """
        self._account(account_id)
        creds = self.repo.list_for_account(account_id)
        now = datetime.utcnow()
        for cred in creds:
            cred.status = AccountStatus.REVOKED
            cred.rotated_at = now
            if purge_secret:
                cred.secret_value = ""  # EncryptedString 存空串；明文值已删除
        self.session.flush()
        return len(creds)

    def get_status(self, account_id: int, *, now: datetime | None = None) -> list[CredentialDTO]:
        """安全视图：仅状态/到期/掩码；绝不含明文。"""
        self._account(account_id)
        return [self._to_dto(c, now) for c in self.repo.list_for_account(account_id)]

    def safe_summary(self, account_id: int, *, now: datetime | None = None) -> dict:
        views = self.get_status(account_id, now=now)
        return {
            "account_id": account_id,
            "credentials": [v.as_dict() for v in views],
            "has_access_token": any(v.credential_type == CredentialType.ACCESS_TOKEN.value for v in views),
            "has_refresh_token": any(v.credential_type == CredentialType.REFRESH_TOKEN.value for v in views),
        }

    def mark_status(self, account_id: int, new_status: AccountStatus) -> None:
        """状态流转（合法才允许）；非法抛 InvalidCredentialStatusTransition。"""
        self._account(account_id)
        creds = self.repo.list_for_account(account_id)
        for cred in creds:
            current = cred.status if isinstance(cred.status, AccountStatus) else AccountStatus(_value(cred.status))
            if new_status not in _ALLOWED_TRANSITIONS.get(current, set()):
                raise InvalidCredentialStatusTransition("凭证状态流转非法")
        for cred in creds:
            cred.status = new_status
        self.session.flush()

    def is_expired(self, account_id: int, credential_type: CredentialType = CredentialType.ACCESS_TOKEN,
                   *, now: datetime | None = None) -> bool:
        cred = self._get_or_none(account_id, credential_type)
        if cred is None:
            raise CredentialNotFoundError("凭证不存在")
        return self._effective_status(cred, now) == AccountStatus.EXPIRED.value

    def refresh_precheck(self, account_id: int, *, now: datetime | None = None,
                         skew_seconds: int = 300) -> dict:
        """刷新前置检查（不返回任何 secret）。

        返回 {"should_refresh": bool, "reason": str}。
        """
        now = now or datetime.utcnow()
        access = self._get_or_none(account_id, CredentialType.ACCESS_TOKEN)
        refresh = self._get_or_none(account_id, CredentialType.REFRESH_TOKEN)
        if refresh is None:
            return {"should_refresh": False, "reason": "missing_refresh_token"}
        if _value(refresh.status) in (AccountStatus.REVOKED.value, AccountStatus.INVALID.value):
            return {"should_refresh": False, "reason": "refresh_token_unusable"}
        if access is None:
            return {"should_refresh": True, "reason": "access_token_missing"}
        a_status = self._effective_status(access, now)
        if a_status in (AccountStatus.REVOKED.value, AccountStatus.INVALID.value):
            return {"should_refresh": True, "reason": "access_token_unusable"}
        if a_status == AccountStatus.EXPIRED.value:
            return {"should_refresh": True, "reason": "access_token_expired"}
        if access.expires_at and access.expires_at <= now + timedelta(seconds=skew_seconds):
            return {"should_refresh": True, "reason": "access_token_expiring_soon"}
        return {"should_refresh": False, "reason": "not_due"}
