"""P2.8-01 Web 身份生产化：Organization / Membership / Invite 服务。

职责：
- Organization 真实 CRUD（创建者成为 owner；owner/admin 可改名；owner 可停用）。
- Membership 管理：列出成员、邀请（高熵/仅存 Hash/短过期/一次性/限次/审计）、
  接受、改角色、禁用、移除；角色 owner/admin/operator/viewer；权限不可越级。
- 所有租户操作以 **服务端实时成员校验** 为准，不接受客户端传 org/role 授权。

说明：创建 / 邀请 / 接受 / 改角色 / 移除等授予性动作审计 **fail-closed**
（审计失败→回滚→503），与既有 identity 服务一致。
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth_credentials import MembershipInvite
from app.models.enums import (
    AuditResult,
    MemberRole,
    MemberStatus,
    MembershipInviteStatus,
    OrganizationStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.errors import AuditFailedError
from app.security.identity_errors import IdentityError
from app.security.identity_tokens import (
    generate_invite_ref,
    generate_member_ref,
    generate_opaque_token,
    hash_auth_token,
    token_display_prefix,
    user_ref_from_id,
)
from app.services.audit_service import AuditService

_VALID_ROLES = {r.value for r in MemberRole}
_ROLE_RANK = {
    MemberRole.VIEWER.value: 1,
    MemberRole.OPERATOR.value: 2,
    MemberRole.ADMIN.value: 3,
    MemberRole.OWNER.value: 4,
}


def _now() -> datetime:
    return datetime.utcnow()


def _value(v):  # noqa: ANN001
    return v.value if hasattr(v, "value") else v


def role_rank(role) -> int:  # noqa: ANN001
    return _ROLE_RANK.get(_value(role), 0)


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return base or "org"


@dataclass
class MemberContext:
    org: Organization
    member: OrganizationMember
    role: str


class OrganizationService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()
        self.audit = AuditService(session)

    # ------------------------------------------------------------------ #
    # 审计（fail-closed）
    # ------------------------------------------------------------------ #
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
        except Exception as exc:  # noqa: BLE001
            self.session.rollback()
            raise AuditFailedError("审计写入失败") from exc

    def _audit_event(
        self,
        action: str,
        *,
        organization_id: int | None = None,
        actor_user_id: int | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        result: AuditResult = AuditResult.SUCCESS,
        detail: dict | None = None,
    ) -> None:
        try:
            self.audit.record(
                action,
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                object_type=object_type,
                object_id=object_id,
                result=result,
                detail=detail,
            )
            self.session.commit()
        except Exception:  # noqa: BLE001 - 失败本身即拒绝，审计失败不阻塞
            self.session.rollback()

    # ------------------------------------------------------------------ #
    # 成员上下文解析
    # ------------------------------------------------------------------ #
    def get_org_by_slug(self, org_ref: str) -> Organization | None:
        return self.session.execute(
            select(Organization).where(Organization.slug == org_ref)
        ).scalar_one_or_none()

    def require_member(self, org_ref: str, user_id: int) -> MemberContext:
        org = self.get_org_by_slug(org_ref)
        if org is None:
            raise IdentityError("组织不存在", code="organization_not_found", status_code=404)
        member = self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == int(org.id),
                OrganizationMember.user_id == int(user_id),
            )
        ).scalar_one_or_none()
        if member is None or member.status != MemberStatus.ACTIVE:
            raise IdentityError("非该组织有效成员", code="not_a_member", status_code=403)
        if org.status != OrganizationStatus.ACTIVE:
            raise IdentityError("组织非激活状态", code="organization_inactive", status_code=403)
        return MemberContext(org=org, member=member, role=_value(member.role))

    def require_role(self, org_ref: str, user_id: int, min_role: str) -> MemberContext:
        ctx = self.require_member(org_ref, user_id)
        if role_rank(ctx.role) < role_rank(min_role):
            raise IdentityError("角色权限不足", code="forbidden", status_code=403)
        return ctx

    # ------------------------------------------------------------------ #
    # Organization CRUD
    # ------------------------------------------------------------------ #
    def _unique_slug(self, name: str) -> str:
        base = _slugify(name)
        slug = base
        for _ in range(6):
            exists = self.session.execute(
                select(Organization.id).where(Organization.slug == slug)
            ).first()
            if exists is None:
                return slug
            slug = f"{base}-{secrets.token_hex(3)}"
        return f"{base}-{secrets.token_hex(6)}"

    def create_org(self, *, user_id: int, name: str, slug: str | None = None) -> Organization:
        name = (name or "").strip()
        if not name:
            raise IdentityError("组织名称不能为空", code="invalid_request", status_code=400)
        final_slug = (slug or "").strip().lower() if slug else self._unique_slug(name)
        if slug:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,118}[a-z0-9]", final_slug):
                raise IdentityError("slug 非法（小写字母/数字/连字符，3-120）", code="invalid_request", status_code=400)
            exists = self.session.execute(
                select(Organization.id).where(Organization.slug == final_slug)
            ).first()
            if exists is not None:
                raise IdentityError("slug 已被占用", code="slug_taken", status_code=409)
        org = Organization(
            name=name,
            slug=final_slug,
            status=OrganizationStatus.ACTIVE,
            created_by_user_id=int(user_id),
            updated_by_user_id=int(user_id),
        )
        self.session.add(org)
        self.session.flush()
        member = OrganizationMember(
            organization_id=int(org.id),
            user_id=int(user_id),
            member_ref=generate_member_ref(),
            role=MemberRole.OWNER,
            status=MemberStatus.ACTIVE,
            joined_at=_now(),
        )
        self.session.add(member)
        self._audit_or_fail(
            "organization.created",
            organization_id=int(org.id),
            actor_user_id=int(user_id),
            object_type="organization",
            object_id=org.slug,
            detail={"org_ref": org.slug},
        )
        self.session.commit()
        self.session.refresh(org)
        return org

    def list_orgs(self, user_id: int) -> list[dict]:
        rows = self.session.execute(
            select(OrganizationMember, Organization)
            .join(Organization, OrganizationMember.organization_id == Organization.id)
            .where(
                OrganizationMember.user_id == int(user_id),
                OrganizationMember.status == MemberStatus.ACTIVE,
            )
            .order_by(Organization.id)
        ).all()
        items = []
        for member, org in rows:
            items.append(
                {
                    "org_ref": org.slug,
                    "name": org.name,
                    "role": _value(member.role),
                    "status": _value(org.status),
                    "member_ref": self._ensure_member_ref(member),
                }
            )
        return items

    def get_org(self, *, org_ref: str, user_id: int) -> dict:
        ctx = self.require_member(org_ref, user_id)
        return {
            "org_ref": ctx.org.slug,
            "name": ctx.org.name,
            "status": _value(ctx.org.status),
            "role": ctx.role,
            "member_ref": self._ensure_member_ref(ctx.member),
        }

    def update_org(self, *, org_ref: str, user_id: int, name: str) -> dict:
        ctx = self.require_role(org_ref, user_id, MemberRole.ADMIN.value)
        name = (name or "").strip()
        if not name:
            raise IdentityError("组织名称不能为空", code="invalid_request", status_code=400)
        ctx.org.name = name
        ctx.org.updated_by_user_id = int(user_id)
        self._audit_or_fail(
            "organization.updated",
            organization_id=int(ctx.org.id),
            actor_user_id=int(user_id),
            object_type="organization",
            object_id=ctx.org.slug,
            detail={"org_ref": ctx.org.slug},
        )
        self.session.commit()
        return self.get_org(org_ref=org_ref, user_id=user_id)

    def suspend_org(self, *, org_ref: str, user_id: int) -> dict:
        ctx = self.require_role(org_ref, user_id, MemberRole.OWNER.value)
        ctx.org.status = OrganizationStatus.SUSPENDED
        ctx.org.updated_by_user_id = int(user_id)
        self._audit_or_fail(
            "organization.suspended",
            organization_id=int(ctx.org.id),
            actor_user_id=int(user_id),
            object_type="organization",
            object_id=ctx.org.slug,
            detail={"org_ref": ctx.org.slug},
        )
        self.session.commit()
        return {"org_ref": ctx.org.slug, "status": _value(ctx.org.status)}

    # ------------------------------------------------------------------ #
    # Members
    # ------------------------------------------------------------------ #
    def _ensure_member_ref(self, member: OrganizationMember) -> str:
        if not member.member_ref:
            member.member_ref = generate_member_ref()
            self.session.add(member)
            try:
                self.session.flush()
            except Exception:  # noqa: BLE001 - 唯一冲突时回退（不阻断只读）
                self.session.rollback()
        return member.member_ref or ""

    def list_members(self, *, org_ref: str, user_id: int) -> list[dict]:
        ctx = self.require_member(org_ref, user_id)
        show_email = role_rank(ctx.role) >= role_rank(MemberRole.ADMIN.value)
        rows = self.session.execute(
            select(OrganizationMember, User)
            .join(User, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == int(ctx.org.id))
            .order_by(OrganizationMember.id)
        ).all()
        items = []
        for member, user in rows:
            item = {
                "member_ref": self._ensure_member_ref(member),
                "user_ref": user_ref_from_id(int(user.id)),
                "role": _value(member.role),
                "status": _value(member.status),
                "joined_at": member.joined_at.isoformat() if member.joined_at else None,
            }
            if show_email:
                item["email"] = user.email
            items.append(item)
        self.session.commit()
        return items

    def _get_member_by_ref(self, org_id: int, member_ref: str) -> OrganizationMember:
        member = self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == int(org_id),
                OrganizationMember.member_ref == member_ref,
            )
        ).scalar_one_or_none()
        if member is None:
            raise IdentityError("成员不存在", code="member_not_found", status_code=404)
        return member

    def _count_active_owners(self, org_id: int) -> int:
        rows = self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == int(org_id),
                OrganizationMember.role == MemberRole.OWNER,
                OrganizationMember.status == MemberStatus.ACTIVE,
            )
        ).scalars().all()
        return len(rows)

    def update_member(
        self,
        *,
        org_ref: str,
        actor_user_id: int,
        member_ref: str,
        role: str | None = None,
        status: str | None = None,
    ) -> dict:
        ctx = self.require_role(org_ref, actor_user_id, MemberRole.ADMIN.value)
        target = self._get_member_by_ref(int(ctx.org.id), member_ref)
        target_role = _value(target.role)
        actor_rank = role_rank(ctx.role)

        if role is not None:
            role_v = _value(role)
            if role_v not in _VALID_ROLES:
                raise IdentityError("非法角色", code="invalid_request", status_code=400)
            # 不能分配 >= 自己等级的角色；仅 owner 能任命 admin（admin 不能造 peer）
            if role_rank(role_v) >= actor_rank:
                raise IdentityError("不能分配同级或更高角色", code="role_not_allowed", status_code=403)
            # 不能修改 role 等级 >= 自己等级的成员（owner 可改 admin）
            if role_rank(target_role) >= actor_rank and not (
                actor_rank == role_rank(MemberRole.OWNER.value)
                and role_rank(target_role) < actor_rank
            ):
                raise IdentityError("不能修改同级或更高角色成员", code="role_not_allowed", status_code=403)
            if target_role == MemberRole.OWNER.value and role_v != MemberRole.OWNER.value:
                if self._count_active_owners(int(ctx.org.id)) <= 1:
                    raise IdentityError(
                        "不能移除最后一名 owner", code="cannot_remove_last_owner", status_code=409
                    )
            target.role = MemberRole(role_v)

        if status is not None:
            status_v = _value(status)
            if status_v not in {s.value for s in MemberStatus}:
                raise IdentityError("非法成员状态", code="invalid_request", status_code=400)
            if status_v == MemberStatus.DISABLED.value:
                if target_role == MemberRole.OWNER.value and self._count_active_owners(int(ctx.org.id)) <= 1:
                    raise IdentityError(
                        "不能禁用最后一名 owner", code="cannot_remove_last_owner", status_code=409
                    )
                if role_rank(target_role) >= actor_rank:
                    raise IdentityError("不能禁用同级或更高角色成员", code="forbidden", status_code=403)
            target.status = MemberStatus(status_v)

        self._audit_or_fail(
            "organization.member_updated",
            organization_id=int(ctx.org.id),
            actor_user_id=int(actor_user_id),
            object_type="organization_member",
            object_id=member_ref,
            detail={"member_ref": member_ref, "role": role, "status": status},
        )
        self.session.commit()
        return {
            "member_ref": member_ref,
            "role": _value(target.role),
            "status": _value(target.status),
        }

    def remove_member(self, *, org_ref: str, actor_user_id: int, member_ref: str) -> dict:
        ctx = self.require_role(org_ref, actor_user_id, MemberRole.ADMIN.value)
        target = self._get_member_by_ref(int(ctx.org.id), member_ref)
        target_role = _value(target.role)
        actor_rank = role_rank(ctx.role)
        if target_role == MemberRole.OWNER.value:
            if self._count_active_owners(int(ctx.org.id)) <= 1:
                raise IdentityError(
                    "不能移除最后一名 owner", code="cannot_remove_last_owner", status_code=409
                )
            if actor_rank < role_rank(MemberRole.OWNER.value):
                raise IdentityError("仅 owner 可移除 owner", code="forbidden", status_code=403)
        elif role_rank(target_role) >= actor_rank:
            raise IdentityError("不能移除同级或更高角色成员", code="forbidden", status_code=403)
        self.session.delete(target)
        self._audit_or_fail(
            "organization.member_removed",
            organization_id=int(ctx.org.id),
            actor_user_id=int(actor_user_id),
            object_type="organization_member",
            object_id=member_ref,
            detail={"member_ref": member_ref},
        )
        self.session.commit()
        return {"member_ref": member_ref, "status": "removed"}

    # ------------------------------------------------------------------ #
    # Invites
    # ------------------------------------------------------------------ #
    def create_invite(
        self,
        *,
        org_ref: str,
        actor_user_id: int,
        email: str,
        role: str,
    ) -> tuple[MembershipInvite, str]:
        ctx = self.require_role(org_ref, actor_user_id, MemberRole.ADMIN.value)
        email_n = (email or "").strip().lower()
        if not email_n or "@" not in email_n:
            raise IdentityError("邮箱非法", code="invalid_request", status_code=400)
        role_v = _value(role)
        if role_v not in _VALID_ROLES:
            raise IdentityError("非法角色", code="invalid_request", status_code=400)
        if role_rank(role_v) >= role_rank(ctx.role):
            raise IdentityError("不能邀请同级或更高角色", code="role_not_allowed", status_code=403)
        # 若该邮箱已是 active 成员则拒绝
        existing_user = self.session.execute(
            select(User).where(User.email == email_n)
        ).scalar_one_or_none()
        if existing_user is not None:
            existing_member = self.session.execute(
                select(OrganizationMember).where(
                    OrganizationMember.organization_id == int(ctx.org.id),
                    OrganizationMember.user_id == int(existing_user.id),
                    OrganizationMember.status == MemberStatus.ACTIVE,
                )
            ).scalar_one_or_none()
            if existing_member is not None:
                raise IdentityError("该用户已是组织成员", code="already_member", status_code=409)

        token = generate_opaque_token(32)
        invite = MembershipInvite(
            organization_id=int(ctx.org.id),
            email=email_n,
            role=role_v,
            token_hash=hash_auth_token(token),
            token_prefix=token_display_prefix(token),
            status=MembershipInviteStatus.PENDING,
            attempts=0,
            max_attempts=int(self.settings.invite_max_attempts),
            invited_by_user_id=int(actor_user_id),
            expires_at=_now() + timedelta(seconds=int(self.settings.invite_ttl_seconds)),
        )
        self.session.add(invite)
        self.session.flush()
        self._audit_or_fail(
            "identity.invite_created",
            organization_id=int(ctx.org.id),
            actor_user_id=int(actor_user_id),
            object_type="membership_invite",
            object_id=generate_invite_ref(),
            detail={"org_ref": ctx.org.slug, "role": role_v, "email": email_n},
        )
        self.session.commit()
        self.session.refresh(invite)
        return invite, token

    def list_invites(self, *, org_ref: str, user_id: int) -> list[dict]:
        ctx = self.require_role(org_ref, user_id, MemberRole.ADMIN.value)
        rows = self.session.execute(
            select(MembershipInvite)
            .where(
                MembershipInvite.organization_id == int(ctx.org.id),
                MembershipInvite.status == MembershipInviteStatus.PENDING,
            )
            .order_by(MembershipInvite.id)
        ).scalars().all()
        return [
            {
                "invite_ref": f"inv_{inv.id}",  # 仅内部引用，不含 token
                "email": inv.email,
                "role": inv.role,
                "expires_at": inv.expires_at.isoformat(),
                "created_at": inv.created_at.isoformat() if inv.created_at else None,
            }
            for inv in rows
        ]

    def revoke_invite(self, *, org_ref: str, user_id: int, invite_ref: str) -> dict:
        ctx = self.require_role(org_ref, user_id, MemberRole.ADMIN.value)
        invite_id = self._parse_invite_ref(invite_ref)
        invite = self.session.get(MembershipInvite, invite_id)
        if invite is None or int(invite.organization_id) != int(ctx.org.id):
            raise IdentityError("邀请不存在", code="invite_not_found", status_code=404)
        if invite.status == MembershipInviteStatus.PENDING:
            invite.status = MembershipInviteStatus.REVOKED
            self._audit_or_fail(
                "identity.invite_revoked",
                organization_id=int(ctx.org.id),
                actor_user_id=int(user_id),
                object_type="membership_invite",
                object_id=invite_ref,
                detail={"invite_ref": invite_ref},
            )
            self.session.commit()
        return {"invite_ref": invite_ref, "status": _value(invite.status)}

    @staticmethod
    def _parse_invite_ref(invite_ref: str) -> int:
        ref = (invite_ref or "").strip()
        if ref.startswith("inv_"):
            ref = ref[4:]
        if not ref.isdigit():
            raise IdentityError("邀请不存在", code="invite_not_found", status_code=404)
        return int(ref)

    # ------------------------------------------------------------------ #
    # Invite 校验 / 接受（供注册与已登录用户复用）
    # ------------------------------------------------------------------ #
    def find_valid_invite(self, token: str) -> MembershipInvite:
        if not token or not str(token).strip():
            raise IdentityError("邀请令牌缺失", code="invalid_invite", status_code=400)
        invite = self.session.execute(
            select(MembershipInvite).where(
                MembershipInvite.token_hash == hash_auth_token(str(token).strip())
            )
        ).scalar_one_or_none()
        if invite is None:
            raise IdentityError("邀请无效或已过期", code="invalid_invite", status_code=400)
        if invite.status == MembershipInviteStatus.ACCEPTED:
            raise IdentityError("邀请已被使用", code="invite_replayed", status_code=409)
        if invite.status in (MembershipInviteStatus.REVOKED, MembershipInviteStatus.EXPIRED):
            raise IdentityError("邀请无效或已过期", code="invalid_invite", status_code=400)
        now = _now()
        if invite.expires_at <= now:
            invite.status = MembershipInviteStatus.EXPIRED
            self._audit_event(
                "identity.invite_expired",
                organization_id=int(invite.organization_id),
                object_type="membership_invite",
                object_id=f"inv_{invite.id}",
                result=AuditResult.FAILURE,
                detail={"reason": "expired"},
            )
            raise IdentityError("邀请无效或已过期", code="invalid_invite", status_code=400)
        if int(invite.attempts or 0) >= int(invite.max_attempts or 10):
            invite.status = MembershipInviteStatus.REVOKED
            self.session.commit()
            raise IdentityError("邀请尝试次数超限", code="too_many_attempts", status_code=429)
        # 校验组织仍 active
        org = self.session.get(Organization, int(invite.organization_id))
        if org is None or org.status != OrganizationStatus.ACTIVE:
            raise IdentityError("组织不可用", code="organization_inactive", status_code=403)
        return invite

    def activate_membership_from_invite(
        self, invite: MembershipInvite, user: User, *, actor_user_id: int | None = None
    ) -> OrganizationMember:
        """把 invite 标记为已接受，并对 user 建立/激活 membership（不 commit）。"""
        member = self.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == int(invite.organization_id),
                OrganizationMember.user_id == int(user.id),
            )
        ).scalar_one_or_none()
        if member is None:
            member = OrganizationMember(
                organization_id=int(invite.organization_id),
                user_id=int(user.id),
                member_ref=generate_member_ref(),
                role=MemberRole(_value(invite.role)),
                status=MemberStatus.ACTIVE,
                invited_by_user_id=invite.invited_by_user_id,
                joined_at=_now(),
            )
            self.session.add(member)
        else:
            member.role = MemberRole(_value(invite.role))
            member.status = MemberStatus.ACTIVE
            member.joined_at = member.joined_at or _now()
            if not member.member_ref:
                member.member_ref = generate_member_ref()
        invite.status = MembershipInviteStatus.ACCEPTED
        invite.accepted_at = _now()
        invite.accepted_user_id = int(user.id)
        self.session.flush()
        return member

    def accept_invite(self, *, user_id: int, token: str) -> dict:
        user = self.session.get(User, int(user_id))
        if user is None or not user.is_active:
            raise IdentityError("用户无效", code="unauthorized", status_code=401)
        invite = self.find_valid_invite(token)
        if str(invite.email).strip().lower() != str(user.email).strip().lower():
            invite.attempts = int(invite.attempts or 0) + 1
            self.session.commit()
            raise IdentityError("邀请邮箱与当前用户不匹配", code="invite_email_mismatch", status_code=403)
        self.activate_membership_from_invite(invite, user, actor_user_id=int(user_id))
        self._audit_or_fail(
            "identity.invite_accepted",
            organization_id=int(invite.organization_id),
            actor_user_id=int(user_id),
            object_type="membership_invite",
            object_id=f"inv_{invite.id}",
            detail={"org_id": int(invite.organization_id), "role": _value(invite.role)},
        )
        self.session.commit()
        org = self.session.get(Organization, int(invite.organization_id))
        return {
            "org_ref": org.slug if org is not None else None,
            "role": _value(invite.role),
            "status": "active",
        }
