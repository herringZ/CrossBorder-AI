"""SEC-1：每请求实时校验组织成员关系（Membership）。

唯一可信身份 = JWT `user_id`（sub）。JWT 内的 org/role **仅作为提示/目标 org**，
最终 org 与 role 以服务端实时查询 `organization_members` + `organizations` 为准。
- 成员不存在/禁用/退组/角色无效 → TenantAccessError(403)
- 组织不存在 → OrganizationNotFoundError(404，与越权可区分)
- 组织非 ACTIVE → TenantAccessError(403)
缓存（可选，默认关闭）：短 TTL（默认 30s）且支持精确失效，避免禁用后长期残留。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.enums import MemberRole, MemberStatus, OrganizationStatus
from app.models.organization import Organization, OrganizationMember
from app.security.errors import AuthenticationError
from app.security.tenant import TenantAccessError, TenantContext

_VALID_ROLES = {r.value for r in MemberRole}


@dataclass(frozen=True)
class TokenIdentity:
    """从 JWT 解析出的身份（仅 user_id 可信；org/role 为提示）。

    ``device_id``（``dev`` claim）仅存在于 MCP 换发的用户 JWT；后端对其逐请求校验设备状态。
    ``device_version``（``dev_ver`` claim）与设备当前 ``credential_version`` 比对，实现轮换后
    在途 JWT 即时失效（多实例一致，读 DB）。
    ``jti`` / ``epoch`` 用于访问令牌撤销追踪（``epoch`` 与 user.auth_epoch 比对）。
    """

    user_id: int
    org_id: int | None = None
    role: str | None = None
    device_id: int | None = None
    device_version: int | None = None
    jti: str | None = None
    epoch: int | None = None
    typ: str | None = None


class OrganizationNotFoundError(Exception):
    """组织不存在（映射 404，可与越权 403 区分）。"""


@dataclass
class _CacheEntry:
    context: TenantContext
    expires_at: float


class MembershipCache:
    """进程内短 TTL 缓存（key=(organization_id,user_id)），支持精确失效。"""

    def __init__(self) -> None:
        self._data: dict[tuple[int | None, int], _CacheEntry] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple[int | None, int]) -> TenantContext | None:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._data.pop(key, None)
                return None
            return entry.context

    def set(self, key: tuple[int | None, int], context: TenantContext, ttl_seconds: int) -> None:
        with self._lock:
            self._data[key] = _CacheEntry(context, time.monotonic() + max(1, ttl_seconds))

    def invalidate(self, *, organization_id: int | None = None, user_id: int | None = None) -> int:
        with self._lock:
            keys = [
                k
                for k in self._data
                if (organization_id is None or k[0] == organization_id)
                and (user_id is None or k[1] == user_id)
            ]
            for k in keys:
                self._data.pop(k, None)
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


membership_cache = MembershipCache()


def _role_value(role) -> str:
    return role.value if hasattr(role, "value") else str(role)


def _ensure_valid_role(role: str) -> str:
    if role not in _VALID_ROLES:
        raise TenantAccessError(f"成员角色无效: {role}")
    return role


def _resolve_uncached(session: Session, identity: TokenIdentity) -> TenantContext:
    user_id = identity.user_id

    if identity.org_id is not None:
        target_org = int(identity.org_id)
        org = session.get(Organization, target_org)
        if org is None:
            raise OrganizationNotFoundError(f"组织不存在: {target_org}")
        if org.status != OrganizationStatus.ACTIVE:
            raise TenantAccessError("组织非激活状态")
        member = session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == user_id,
                OrganizationMember.organization_id == target_org,
            )
        ).scalar_one_or_none()
        if member is None:
            raise TenantAccessError("用户不属于该组织")
        if member.status != MemberStatus.ACTIVE:
            raise TenantAccessError(f"成员状态无效: {_role_value(member.status)}")
        role = _ensure_valid_role(_role_value(member.role))
        return TenantContext(organization_id=target_org, user_id=user_id, role=role)

    # 未在 token 指定 org：允许仅当用户恰好有一个 ACTIVE 组织成员关系
    rows = session.execute(
        select(OrganizationMember, Organization)
        .join(Organization, OrganizationMember.organization_id == Organization.id)
        .where(
            OrganizationMember.user_id == user_id,
            OrganizationMember.status == MemberStatus.ACTIVE,
            Organization.status == OrganizationStatus.ACTIVE,
        )
    ).all()
    if not rows:
        raise TenantAccessError("无有效组织成员关系")
    if len(rows) > 1:
        raise TenantAccessError("存在多个组织，需在 token 指定 org")
    member, org = rows[0]
    role = _ensure_valid_role(_role_value(member.role))
    return TenantContext(organization_id=org.id, user_id=user_id, role=role)


def resolve_tenant_context(
    session: Session,
    identity: TokenIdentity,
    *,
    use_cache: bool | None = None,
) -> TenantContext:
    """实时校验成员关系并返回权威 TenantContext。"""
    settings = get_settings()
    if use_cache is None:
        use_cache = bool(settings.membership_cache_enabled)
    key = (identity.org_id, identity.user_id)

    if use_cache:
        cached = membership_cache.get(key)
        if cached is not None:
            return cached

    context = _resolve_uncached(session, identity)

    if use_cache:
        membership_cache.set(key, context, settings.membership_cache_ttl_seconds)
    return context
