"""P2.8-01 组织与成员管理 API（真实 CRUD + 成员/邀请/角色/禁用）。

前缀 ``/api/v1/orgs``，需用户 JWT（``get_current_user``）。所有租户操作以服务端实时成员校验为准，
客户端不得通过 body/header 传 org/role 影响授权。响应最小暴露：只给 ``org_ref`` / ``member_ref`` /
``user_ref``，不回内部主键。组织切换见 ``/api/v1/identity/orgs/{org_ref}/switch``。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.security.deps import get_current_user
from app.services.organization_service import OrganizationService

router = APIRouter(prefix="/api/v1/orgs", tags=["organizations"])


class OrgCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=120)


class OrgUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class InviteCreateIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    role: str = Field(default="viewer", max_length=32)


class MemberUpdateIn(BaseModel):
    role: str | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, max_length=32)


@router.post("", status_code=201)
def create_org(
    body: OrgCreateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    org = OrganizationService(db).create_org(user_id=int(user.id), name=body.name, slug=body.slug)
    return {"org_ref": org.slug, "name": org.name, "role": "owner", "status": org.status.value}


@router.get("")
def list_orgs(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"items": OrganizationService(db).list_orgs(int(user.id))}


@router.get("/{org_ref}")
def get_org(
    org_ref: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return OrganizationService(db).get_org(org_ref=org_ref, user_id=int(user.id))


@router.patch("/{org_ref}")
def update_org(
    org_ref: str,
    body: OrgUpdateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return OrganizationService(db).update_org(org_ref=org_ref, user_id=int(user.id), name=body.name)


@router.delete("/{org_ref}")
def suspend_org(
    org_ref: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return OrganizationService(db).suspend_org(org_ref=org_ref, user_id=int(user.id))


@router.get("/{org_ref}/members")
def list_members(
    org_ref: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return {"items": OrganizationService(db).list_members(org_ref=org_ref, user_id=int(user.id))}


@router.patch("/{org_ref}/members/{member_ref}")
def update_member(
    org_ref: str,
    member_ref: str,
    body: MemberUpdateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return OrganizationService(db).update_member(
        org_ref=org_ref,
        actor_user_id=int(user.id),
        member_ref=member_ref,
        role=body.role,
        status=body.status,
    )


@router.delete("/{org_ref}/members/{member_ref}")
def remove_member(
    org_ref: str,
    member_ref: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return OrganizationService(db).remove_member(
        org_ref=org_ref, actor_user_id=int(user.id), member_ref=member_ref
    )


@router.post("/{org_ref}/invites", status_code=201)
def create_invite(
    org_ref: str,
    body: InviteCreateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    invite, token = OrganizationService(db).create_invite(
        org_ref=org_ref, actor_user_id=int(user.id), email=body.email, role=body.role
    )
    return {
        "invite_token": token,
        "email": invite.email,
        "role": invite.role,
        "expires_at": invite.expires_at.isoformat(),
    }


@router.get("/{org_ref}/invites")
def list_invites(
    org_ref: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return {"items": OrganizationService(db).list_invites(org_ref=org_ref, user_id=int(user.id))}


@router.delete("/{org_ref}/invites/{invite_ref}")
def revoke_invite(
    org_ref: str,
    invite_ref: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return OrganizationService(db).revoke_invite(
        org_ref=org_ref, user_id=int(user.id), invite_ref=invite_ref
    )
