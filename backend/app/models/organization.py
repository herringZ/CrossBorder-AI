"""Organization（租户根）与 OrganizationMember（成员关系）。"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import (
    MemberRole,
    MemberStatus,
    OrganizationStatus,
    sa_enum,
)
from app.models.mixins import AuditMixin, TenantMixin

if TYPE_CHECKING:
    from app.models.license import License
    from app.models.store import Store
    from app.models.user import User


class Organization(AuditMixin, Base):
    """租户根实体。所有租户级数据都归属 Organization。"""

    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    status: Mapped[OrganizationStatus] = mapped_column(
        sa_enum(OrganizationStatus),
        nullable=False,
        default=OrganizationStatus.ACTIVE,
        server_default=OrganizationStatus.ACTIVE.value,
    )
    plan: Mapped[str] = mapped_column(
        String(32), nullable=False, default="trial", server_default="trial"
    )

    members: Mapped[list["OrganizationMember"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    stores: Mapped[list["Store"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    licenses: Mapped[list["License"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )


class OrganizationMember(TenantMixin, AuditMixin, Base):
    """用户与组织的成员关系，承载角色（RBAC 基础）。"""

    __tablename__ = "organization_members"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "user_id", name="uq_organization_members_org_user"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # 不透明对外成员标识（不暴露内部主键）；创建时生成，历史行为空。
    member_ref: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True, index=True
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[MemberRole] = mapped_column(
        sa_enum(MemberRole),
        nullable=False,
        default=MemberRole.OPERATOR,
        server_default=MemberRole.OPERATOR.value,
    )
    status: Mapped[MemberStatus] = mapped_column(
        sa_enum(MemberStatus),
        nullable=False,
        default=MemberStatus.INVITED,
        server_default=MemberStatus.INVITED.value,
    )
    invited_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    joined_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    organization: Mapped["Organization"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(
        back_populates="memberships", foreign_keys=[user_id]
    )
