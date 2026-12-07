"""P2.7-001 多租户身份服务：设备配对 / 设备凭证换用户 JWT / 组织切换 / 设备撤销轮换。

不变量（docs/P2.7_IDENTITY.md / ADR-0005/0006）：
- 身份=设备凭证→用户；org=服务端 SEC-1 权威解析（本服务签发的 ``org`` 仅为**提示** claim，
  仍由 SEC-1 每请求复核；绝不把内部 ``organization_id`` 返回给 Agent）。
- **只存 Hash**：配对码/设备凭证仅存 HMAC-SHA256(value, pepper)，明文仅创建时返回一次。
- **一次性/短时/限次**：配对码原子消费（``UPDATE ... WHERE status='pending'`` 且 ``rowcount==1``），
  重放 409；TTL + per-client 失败限次（超限 429）。
- **审计 fail-closed**：授予性副作用（创建码/配对/签发 token/切换/轮换/撤销）审计失败→回滚→503。
- **最小暴露**：响应只给 ``org_ref``(slug)/``user_ref``/``device_ref``，绝不返回内部主键。
- **无固定单组织兜底**：多组织且无活动组织时 ``active_org=None``，必须显式切换（I6）。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.device import Device, DevicePairingCode
from app.models.enums import (
    AuditResult,
    DevicePlatform,
    DeviceStatus,
    MemberStatus,
    OrganizationStatus,
    PairingCodeStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.errors import AuditFailedError, AuthenticationError
from app.security.identity_errors import (
    DeviceExpired,
    DeviceLocked,
    DeviceNotFound,
    DeviceRevoked,
    IdentityConfigError,
    InvalidDeviceCredential,
    InvalidPairingCode,
    InvalidRequestError,
    NotAMember,
    PairingCodeReplayed,
    TooManyAttempts,
)
from app.security.identity_tokens import (
    code_display_prefix,
    credential_display_prefix,
    generate_code_ref,
    generate_device_ref,
    generate_device_secret,
    generate_pairing_code,
    hmac_sha256_hex,
    new_jti,
    user_ref_from_id,
)
from app.security.jwt import encode_hs256
from app.security.membership import OrganizationNotFoundError
from app.services.audit_service import AuditService
from app.services.rate_limit import (
    RateLimitedError,
    get_auth_rate_limit_store,
    get_rate_limit_store,
)

_ACTIVE = MemberStatus.ACTIVE
_ORG_ACTIVE = OrganizationStatus.ACTIVE


# --------------------------------------------------------------------------- #
# 模块级工具
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    return datetime.utcnow()


def _value(v):  # noqa: ANN001
    return v.value if hasattr(v, "value") else v


def _require_pepper(field_name: str) -> str:
    value = getattr(get_settings(), field_name, None)
    if not value:
        # 正常启动期已被 security_checks 拦截；此处兜底 fail-closed。
        raise IdentityConfigError(f"身份密钥未配置: {field_name}")
    return str(value)


def hash_pairing_code(code: str) -> str:
    return hmac_sha256_hex(code, _require_pepper("pairing_code_pepper"))


def hash_device_credential(secret: str) -> str:
    return hmac_sha256_hex(secret, _require_pepper("device_credential_pepper"))


def check_device_usable(device: Device, *, now: datetime | None = None) -> None:
    """校验设备可继续使用（状态/过期/锁定）；否则抛对应 IdentityError。"""
    moment = now or _now()
    if device.status == DeviceStatus.REVOKED:
        raise DeviceRevoked("设备已撤销")
    if device.status == DeviceStatus.EXPIRED:
        raise DeviceExpired("设备凭证已过期")
    if device.expires_at is not None and device.expires_at <= moment:
        raise DeviceExpired("设备凭证已过期")
    if device.locked_until is not None and device.locked_until > moment:
        raise DeviceLocked("设备已被锁定")


def resolve_device_by_credential(session: Session, secret: str) -> Device:
    """用设备凭证（明文）解析设备并校验可用性；不提交事务。"""
    if not secret:
        raise InvalidDeviceCredential("设备凭证无效")
    credential_hash = hash_device_credential(secret)
    device = session.execute(
        select(Device).where(Device.credential_hash == credential_hash)
    ).scalar_one_or_none()
    if device is None:
        raise InvalidDeviceCredential("设备凭证无效")
    check_device_usable(device)
    device.last_seen_at = _now()
    return device


def validate_device_for_token(
    session: Session,
    device_id: int,
    user_id: int,
    credential_version: int | None = None,
) -> Device:
    """对携带 ``dev`` claim 的 token 逐请求校验设备 active/未过期/未锁定/版本（即时撤销）。

    ``credential_version``（token 的 ``dev_ver`` claim）与设备当前 ``credential_version`` 比对：
    设备轮换后旧的 ``credential_version`` 立即失配 → 在途 JWT 即时失效（读 DB，多实例一致），
    不依赖 900s TTL。
    """
    device = session.get(Device, int(device_id))
    if device is None or int(device.user_id) != int(user_id):
        raise DeviceRevoked("设备凭证已撤销或不存在")
    check_device_usable(device)
    if credential_version is not None and int(credential_version) != int(
        device.credential_version or 1
    ):
        raise DeviceRevoked("设备凭证已轮换，token 已失效")
    return device


# --------------------------------------------------------------------------- #
# per-client 配对失败限次（进程内，独立于通用限流）
# --------------------------------------------------------------------------- #
class _AttemptTracker:
    def __init__(self) -> None:
        self._data: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def is_blocked(self, key: str, limit: int) -> bool:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return False
            count, reset_at = entry
            if now >= reset_at:
                self._data.pop(key, None)
                return False
            return count >= limit

    def register_failure(self, key: str, window: int) -> int:
        now = time.monotonic()
        with self._lock:
            count, reset_at = self._data.get(key, (0, now + window))
            if now >= reset_at:
                count, reset_at = 0, now + window
            count += 1
            self._data[key] = (count, reset_at)
            return count

    def reset(self) -> None:
        with self._lock:
            self._data.clear()


_pairing_attempts = _AttemptTracker()


def reset_pairing_attempts_for_tests() -> None:
    _pairing_attempts.reset()


# --------------------------------------------------------------------------- #
# 序列化（最小暴露）
# --------------------------------------------------------------------------- #
def org_brief(org: Organization, role: str) -> dict:
    return {"org_ref": org.slug, "name": org.name, "role": role}


def org_item(org: Organization, role: str, *, is_active: bool | None = None) -> dict:
    item = {"org_ref": org.slug, "name": org.name, "role": role, "status": _value(org.status)}
    if is_active is not None:
        item["is_active"] = bool(is_active)
    return item


def user_brief(user: User) -> dict:
    return {"user_ref": user_ref_from_id(user.id), "email": user.email}


@dataclass
class IdentitySubject:
    """身份端点请求主体（用户 JWT 或 设备凭证）。"""

    user_id: int
    auth_mode: str  # "user" | "device"
    device: Device | None = None
    org_id: int | None = None  # 用户 JWT 的 org 提示（非权威）


# --------------------------------------------------------------------------- #
# 服务
# --------------------------------------------------------------------------- #
class IdentityService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()
        self.audit = AuditService(session)

    # ---- 审计（fail-closed / 拒绝） ----
    def _audit_or_fail(
        self,
        action: str,
        *,
        organization_id: int | None = None,
        actor_user_id: int | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        detail: dict | None = None,
    ) -> None:
        try:
            self.audit.record(
                action,
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                object_type=object_type,
                object_id=object_id,
                result=AuditResult.SUCCESS,
                detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 审计失败一律 fail-closed
            self._safe_rollback()
            raise AuditFailedError("审计写入失败") from exc

    def _audit_access_denied(
        self,
        *,
        user_id: int | None,
        reason: str,
        org_ref: str | None = None,
        device_ref: str | None = None,
    ) -> None:
        try:
            self.audit.record(
                "identity.access_denied",
                actor_user_id=user_id,
                object_type="identity",
                object_id=org_ref or device_ref,
                result=AuditResult.DENIED,
                detail={"reason": reason, "org_ref": org_ref, "device_ref": device_ref},
            )
            self.session.commit()
        except Exception:  # noqa: BLE001 - 拒绝本身已发生，失败审计不阻断
            self._safe_rollback()

    def _record_pairing_failed(
        self,
        code_row: DevicePairingCode | None,
        *,
        reason: str,
        client_ip: str | None = None,
    ) -> None:
        if code_row is not None:
            code_row.attempts = int(code_row.attempts or 0) + 1
            if (
                code_row.attempts >= int(code_row.max_attempts or 5)
                and code_row.status == PairingCodeStatus.PENDING
            ):
                code_row.status = PairingCodeStatus.REVOKED
        try:
            self.audit.record(
                "identity.pairing_failed",
                organization_id=(code_row.organization_id if code_row else None),
                actor_user_id=(code_row.user_id if code_row else None),
                object_type="device_pairing_code",
                object_id=(code_row.id if code_row else None),
                result=AuditResult.FAILURE,
                detail={"reason": reason, "client_ip": client_ip},
            )
            self.session.commit()
        except Exception:  # noqa: BLE001 - 失败本身即拒绝，失败审计不 fail-closed
            self._safe_rollback()

    def _safe_rollback(self) -> None:
        try:
            self.session.rollback()
        except Exception:  # noqa: BLE001
            pass

    # ---- 限流（fail-closed：限流器故障即拒绝，见 P2.8/P2.9-L2）----
    def _rate_limit(self, scope: str, identifier) -> None:  # noqa: ANN001
        limit = int(self.settings.identity_rate_limit_per_window)
        window = int(self.settings.identity_rate_limit_window_seconds)
        if limit <= 0:
            return
        # L2（P2.9-05）：尊重 AUTH_RATE_LIMIT_BACKEND —— redis 时多实例共享（fail-closed 由下方 try 保证）。
        store = get_auth_rate_limit_store()
        key = f"ratelimit:identity:{scope}:{identifier}"
        try:
            count = store.incr(key, max(1, window))
        except Exception as exc:  # noqa: BLE001 - fail-closed：限流器不可用即拒绝
            raise IdentityConfigError("限流服务不可用，已拒绝请求") from exc
        if count > limit:
            raise RateLimitedError("请求过于频繁，请稍后重试")

    # ---- 成员查询 ----
    def _active_memberships(self, user_id: int) -> list[tuple[OrganizationMember, Organization]]:
        return list(
            self.session.execute(
                select(OrganizationMember, Organization)
                .join(Organization, OrganizationMember.organization_id == Organization.id)
                .where(
                    OrganizationMember.user_id == int(user_id),
                    OrganizationMember.status == _ACTIVE,
                    Organization.status == _ORG_ACTIVE,
                )
                .order_by(Organization.id)
            ).all()
        )

    def _get_org_by_slug(self, org_ref: str) -> Organization | None:
        return self.session.execute(
            select(Organization).where(Organization.slug == org_ref)
        ).scalar_one_or_none()

    def _resolve_active_org(
        self,
        user_id: int,
        *,
        preferred_org_id: int | None = None,
        device: Device | None = None,
    ) -> tuple[Organization | None, OrganizationMember | None]:
        rows = self._active_memberships(user_id)
        if preferred_org_id is not None:
            for member, org in rows:
                if int(org.id) == int(preferred_org_id):
                    return org, member
            raise NotAMember("非该组织有效成员")
        if device is not None and device.organization_id is not None:
            for member, org in rows:
                if int(org.id) == int(device.organization_id):
                    return org, member
            # 设备活动组织已非有效成员 → 忽略，回到无活动组织
        if len(rows) == 1:
            member, org = rows[0]
            return org, member
        return None, None

    def _active_org_brief(self, user_id: int, org_id: int | None) -> dict | None:
        if org_id is None:
            return None
        for member, org in self._active_memberships(user_id):
            if int(org.id) == int(org_id):
                return org_brief(org, _value(member.role))
        return None

    # ---- JWT 签发 ----
    def _sign_user_token(
        self,
        *,
        user_id: int,
        org_id: int | None,
        role: str | None,
        device_id: int | None,
        aud: str,
        auth_epoch: int | None = None,
        device_version: int | None = None,
    ) -> str:
        secret = self.settings.auth_jwt_secret
        if not secret:
            raise AuthenticationError("服务端未配置 AUTH_JWT_SECRET，拒绝签发 token")
        now = int(time.time())
        ttl = int(self.settings.mcp_user_token_ttl_seconds)
        claims: dict = {
            "sub": str(int(user_id)),
            "typ": "user",
            "aud": aud,
            "jti": new_jti(),
            "iat": now,
            "nbf": now,
            "exp": now + ttl,
        }
        if self.settings.auth_jwt_issuer:
            claims["iss"] = self.settings.auth_jwt_issuer
        if auth_epoch is not None:
            claims["epo"] = int(auth_epoch)
        if org_id is not None:
            claims["org"] = int(org_id)
        if role:
            claims["role"] = role
        if device_id is not None:
            claims["dev"] = int(device_id)
        if device_version is not None:
            claims["dev_ver"] = int(device_version)
        return encode_hs256(claims, secret)

    # ---- E1 生成配对码 ----
    def create_pairing_code(
        self,
        *,
        user_id: int,
        device_name_hint: str | None = None,
        ttl_seconds: int | None = None,
        client_ip: str | None = None,
    ) -> tuple[str, DevicePairingCode, str]:
        self._rate_limit("pairing_code", user_id)
        ttl = int(self.settings.pairing_code_ttl_seconds) if ttl_seconds is None else int(ttl_seconds)
        ttl = max(60, min(600, ttl))
        code = generate_pairing_code()
        code_hash = hash_pairing_code(code)  # 缺 pepper 时 fail-closed
        code_ref = generate_code_ref()
        row = DevicePairingCode(
            user_id=int(user_id),
            code_hash=code_hash,
            code_prefix=code_display_prefix(code),
            status=PairingCodeStatus.PENDING,
            attempts=0,
            max_attempts=int(self.settings.pairing_code_max_attempts),
            expires_at=_now() + timedelta(seconds=ttl),
        )
        self.session.add(row)
        self.session.flush()
        self._audit_or_fail(
            "identity.pairing_code_created",
            actor_user_id=int(user_id),
            object_type="device_pairing_code",
            object_id=str(row.id),
            detail={
                "code_ref": code_ref,
                "expires_at": row.expires_at.isoformat(),
                "max_attempts": row.max_attempts,
                "device_name_hint": device_name_hint,
            },
        )
        self.session.commit()
        self.session.refresh(row)
        return code, row, code_ref

    # ---- E2 兑换设备凭证 ----
    def pair_device(
        self,
        *,
        pairing_code: str,
        device_name: str | None = None,
        platform: str = "dsh",
        device_fingerprint: str | None = None,
        client_ip: str | None = None,
    ) -> tuple[Device, str, User]:
        if not pairing_code or not str(pairing_code).strip():
            raise InvalidRequestError("缺少 pairing_code")
        try:
            platform_enum = DevicePlatform(platform)
        except ValueError as exc:
            raise InvalidRequestError(f"非法的 platform: {platform}") from exc

        attempt_key = f"pair:{client_ip or 'unknown'}"
        max_attempts = int(self.settings.pairing_code_max_attempts)
        window = int(self.settings.pairing_code_ttl_seconds)
        if _pairing_attempts.is_blocked(attempt_key, max_attempts):
            raise TooManyAttempts("配对尝试次数超限")

        normalized = str(pairing_code).strip().upper()
        presented_hash = hash_pairing_code(normalized)
        code_row = self.session.execute(
            select(DevicePairingCode).where(DevicePairingCode.code_hash == presented_hash)
        ).scalar_one_or_none()
        if code_row is None:
            _pairing_attempts.register_failure(attempt_key, window)
            self._record_pairing_failed(None, reason="invalid", client_ip=client_ip)
            raise InvalidPairingCode("配对码无效或已过期")

        now = _now()
        if code_row.status == PairingCodeStatus.CONSUMED:
            self._record_pairing_failed(code_row, reason="replayed", client_ip=client_ip)
            raise PairingCodeReplayed("配对码已被使用")
        if code_row.status == PairingCodeStatus.REVOKED:
            _pairing_attempts.register_failure(attempt_key, window)
            self._record_pairing_failed(code_row, reason="revoked", client_ip=client_ip)
            raise InvalidPairingCode("配对码无效或已过期")
        if code_row.expires_at <= now:
            code_row.status = PairingCodeStatus.EXPIRED
            _pairing_attempts.register_failure(attempt_key, window)
            self._record_pairing_failed(code_row, reason="expired", client_ip=client_ip)
            raise InvalidPairingCode("配对码无效或已过期")
        if int(code_row.attempts or 0) >= int(code_row.max_attempts or max_attempts):
            code_row.status = PairingCodeStatus.REVOKED
            self._record_pairing_failed(code_row, reason="too_many_attempts", client_ip=client_ip)
            raise TooManyAttempts("配对尝试次数超限")

        # 原子消费：仅当仍为 pending 才成功
        result = self.session.execute(
            update(DevicePairingCode)
            .where(
                DevicePairingCode.id == code_row.id,
                DevicePairingCode.status == PairingCodeStatus.PENDING,
            )
            .values(status=PairingCodeStatus.CONSUMED, consumed_at=now)
        )
        if result.rowcount != 1:
            self.session.rollback()
            self._record_pairing_failed(code_row, reason="replayed", client_ip=client_ip)
            raise PairingCodeReplayed("配对码已被使用")

        # 生成设备凭证（只存 Hash）
        secret = generate_device_secret()
        credential_hash = hash_device_credential(secret)
        active_org, _member = self._resolve_active_org(code_row.user_id)
        fingerprint_hash = None
        if device_fingerprint:
            fingerprint_hash = hmac_sha256_hex(
                device_fingerprint, _require_pepper("device_credential_pepper")
            )
        device = Device(
            user_id=int(code_row.user_id),
            organization_id=(int(active_org.id) if active_org is not None else None),
            device_ref=generate_device_ref(),
            device_name=(device_name or None),
            platform=platform_enum,
            device_fingerprint_hash=fingerprint_hash,
            credential_hash=credential_hash,
            credential_prefix=credential_display_prefix(secret),
            credential_version=1,
            status=DeviceStatus.ACTIVE,
            expires_at=now + timedelta(days=int(self.settings.device_credential_ttl_days)),
            pairing_code_id=code_row.id,
        )
        self.session.add(device)
        self.session.flush()
        code_row.consumed_device_id = device.id
        user = self.session.get(User, int(code_row.user_id))
        self._audit_or_fail(
            "identity.device_paired",
            organization_id=device.organization_id,
            actor_user_id=int(code_row.user_id),
            object_type="device",
            object_id=device.device_ref,
            detail={"device_ref": device.device_ref, "platform": platform_enum.value},
        )
        self.session.commit()
        self.session.refresh(device)
        return device, secret, user

    # ---- E3 设备凭证换用户 JWT ----
    def issue_mcp_token(
        self,
        *,
        device: Device,
        org_ref: str | None = None,
        client_ip: str | None = None,
    ) -> tuple[str, User, dict | None, list[dict], Device]:
        self._rate_limit("mcp_token", device.device_ref)
        preferred_org_id = None
        if org_ref:
            org = self._get_org_by_slug(org_ref)
            if org is None:
                raise OrganizationNotFoundError("组织不存在")
            preferred_org_id = int(org.id)

        org, member = self._resolve_active_org(
            device.user_id, preferred_org_id=preferred_org_id, device=device
        )
        active_org = org_brief(org, _value(member.role)) if (org is not None and member is not None) else None
        if org is not None and int(device.organization_id or 0) != int(org.id):
            device.organization_id = int(org.id)
        user = self.session.get(User, int(device.user_id))
        token = self._sign_user_token(
            user_id=device.user_id,
            org_id=(int(org.id) if org is not None else None),
            role=(_value(member.role) if member is not None else None),
            device_id=device.id,
            aud=self.settings.mcp_user_token_aud,
            auth_epoch=(int(getattr(user, "auth_epoch", 0) or 0) if user is not None else None),
            device_version=int(device.credential_version or 1),
        )
        now = _now()
        device.last_used_at = now
        device.last_seen_at = now
        orgs = [
            org_item(o, _value(m.role)) for m, o in self._active_memberships(device.user_id)
        ]
        self._audit_or_fail(
            "identity.token_issued",
            organization_id=(int(org.id) if org is not None else None),
            actor_user_id=int(device.user_id),
            object_type="device",
            object_id=device.device_ref,
            detail={
                "device_ref": device.device_ref,
                "org_ref": (org.slug if org is not None else None),
                "aud": self.settings.mcp_user_token_aud,
            },
        )
        self.session.commit()
        self.session.refresh(device)
        return token, user, active_org, orgs, device

    # ---- E4 列出组织 ----
    def list_orgs(self, *, user_id: int, current_org_id: int | None = None) -> list[dict]:
        items = []
        for member, org in self._active_memberships(user_id):
            is_active = current_org_id is not None and int(org.id) == int(current_org_id)
            items.append(org_item(org, _value(member.role), is_active=is_active))
        return items

    # ---- E5 切换组织 ----
    def switch_org(self, *, subject: IdentitySubject, org_ref: str) -> tuple[str, dict]:
        self._rate_limit("org_switch", subject.user_id)
        org = self._get_org_by_slug(org_ref)
        if org is None:
            raise OrganizationNotFoundError("组织不存在")
        member = self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == int(subject.user_id),
                OrganizationMember.organization_id == int(org.id),
            )
        ).scalar_one_or_none()
        if (
            org.status != _ORG_ACTIVE
            or member is None
            or member.status != _ACTIVE
        ):
            self._audit_access_denied(
                user_id=subject.user_id, reason="not_a_member", org_ref=org.slug
            )
            raise NotAMember("非该组织有效成员")
        role = _value(member.role)
        device = subject.device
        if device is not None:
            device.organization_id = int(org.id)
            device.last_used_at = _now()
        aud = (
            self.settings.mcp_user_token_aud
            if subject.auth_mode == "device"
            else self.settings.web_token_aud
        )
        user = self.session.get(User, int(subject.user_id))
        token = self._sign_user_token(
            user_id=subject.user_id,
            org_id=int(org.id),
            role=role,
            device_id=(device.id if device is not None else None),
            aud=aud,
            auth_epoch=(int(getattr(user, "auth_epoch", 0) or 0) if user is not None else None),
            device_version=(
                int(device.credential_version or 1) if device is not None else None
            ),
        )
        self._audit_or_fail(
            "identity.org_switched",
            organization_id=int(org.id),
            actor_user_id=int(subject.user_id),
            object_type="organization",
            object_id=org.slug,
            detail={"to_org_ref": org.slug},
        )
        self.session.commit()
        return token, org_brief(org, role)

    # ---- E6 列出设备 ----
    def list_devices(self, *, user_id: int) -> list[dict]:
        devices = list(
            self.session.execute(
                select(Device).where(Device.user_id == int(user_id)).order_by(Device.id)
            ).scalars().all()
        )
        items = []
        for d in devices:
            active_org = None
            if d.organization_id is not None:
                org = self.session.get(Organization, int(d.organization_id))
                if org is not None:
                    active_org = {"org_ref": org.slug, "name": org.name}
            items.append(
                {
                    "device_ref": d.device_ref,
                    "device_name": d.device_name,
                    "platform": _value(d.platform),
                    "status": _value(d.status),
                    "credential_version": d.credential_version,
                    "active_org": active_org,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                    "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
                    "last_used_at": d.last_used_at.isoformat() if d.last_used_at else None,
                    "expires_at": d.expires_at.isoformat() if d.expires_at else None,
                }
            )
        return items

    def _get_owned_device(self, user_id: int, device_ref: str) -> Device:
        device = self.session.execute(
            select(Device).where(Device.device_ref == device_ref)
        ).scalar_one_or_none()
        if device is None or int(device.user_id) != int(user_id):
            raise DeviceNotFound("设备不存在")
        return device

    # ---- E7 轮换 ----
    def rotate_device(self, *, user_id: int, device_ref: str) -> tuple[Device, str]:
        device = self._get_owned_device(user_id, device_ref)
        if device.status == DeviceStatus.REVOKED:
            raise DeviceRevoked("设备已撤销，无法轮换")
        new_secret = generate_device_secret()
        device.credential_hash = hash_device_credential(new_secret)
        device.credential_prefix = credential_display_prefix(new_secret)
        device.credential_version = int(device.credential_version or 1) + 1
        device.status = DeviceStatus.ACTIVE
        device.expires_at = _now() + timedelta(days=int(self.settings.device_credential_ttl_days))
        self._audit_or_fail(
            "identity.device_credential_rotated",
            organization_id=device.organization_id,
            actor_user_id=int(user_id),
            object_type="device",
            object_id=device.device_ref,
            detail={
                "device_ref": device.device_ref,
                "credential_version": device.credential_version,
            },
        )
        self.session.commit()
        self.session.refresh(device)
        return device, new_secret

    # ---- E8 撤销（即时生效） ----
    def revoke_device(
        self, *, user_id: int, device_ref: str, reason: str | None = None
    ) -> tuple[Device, bool]:
        device = self._get_owned_device(user_id, device_ref)
        if device.status == DeviceStatus.REVOKED:
            return device, False  # 幂等
        device.status = DeviceStatus.REVOKED
        device.revoked_at = _now()
        device.revoked_by_user_id = int(user_id)
        device.revoked_reason = reason
        # 清空凭证：置为不可复原的唯一占位，旧 secret 立即失效
        device.credential_hash = f"revoked:{device.id}:{new_jti()}"
        device.credential_prefix = None
        self._audit_or_fail(
            "identity.device_revoked",
            organization_id=device.organization_id,
            actor_user_id=int(user_id),
            object_type="device",
            object_id=device.device_ref,
            detail={"device_ref": device.device_ref, "reason": reason},
        )
        self.session.commit()
        self.session.refresh(device)
        return device, True

    # ---- E9 当前主体 ----
    def get_me(self, *, subject: IdentitySubject) -> dict:
        user = self.session.get(User, int(subject.user_id))
        if user is None:
            raise AuthenticationError("用户无效")
        if subject.auth_mode == "device" and subject.device is not None:
            device = subject.device
            active_org = self._active_org_brief(subject.user_id, device.organization_id)
            orgs = self.list_orgs(user_id=subject.user_id, current_org_id=device.organization_id)
            return {
                "user": user_brief(user),
                "active_org": active_org,
                "orgs": orgs,
                "device_ref": device.device_ref,
            }
        active_org = self._active_org_brief(subject.user_id, subject.org_id)
        orgs = self.list_orgs(user_id=subject.user_id, current_org_id=subject.org_id)
        return {
            "user": user_brief(user),
            "active_org": active_org,
            "orgs": orgs,
            "device_ref": None,
        }
