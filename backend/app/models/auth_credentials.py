"""P2.8-01 Web 身份生产化：组织成员邀请 / 刷新令牌 / 密码重置令牌。

设计约束：
- 所有令牌（邀请 / 刷新 / 重置）**只存 HMAC-SHA256(value, pepper)**，明文仅创建时返回一次。
- **一次性 / 短时**：status 状态机 + expires_at；刷新令牌支持轮换（replaced_by_jti）与家族撤销
  （family_id），检测重放即整族撤销。
- 邀请令牌高熵、限次、审计；组织级表套 ``TenantMixin``（organization_id 服务端强制过滤）。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import MembershipInviteStatus, sa_enum
from app.models.mixins import TenantMixin, TimestampMixin


class MembershipInvite(TenantMixin, TimestampMixin, Base):
    """组织成员邀请（一次性、短时、仅存 Hash、绑定邮箱与角色）。"""

    __tablename__ = "membership_invites"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer", server_default="viewer")
    # HMAC-SHA256(token, pepper) —— 仅 Hash，唯一
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    token_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[MembershipInviteStatus] = mapped_column(
        sa_enum(MembershipInviteStatus),
        nullable=False,
        default=MembershipInviteStatus.PENDING,
        server_default=MembershipInviteStatus.PENDING.value,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=10, server_default="10")
    invited_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    accepted_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AuthRefreshToken(TimestampMixin, Base):
    """刷新令牌（一次性轮换；家族级重放撤销）。仅存 Hash。"""

    __tablename__ = "auth_refresh_tokens"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    family_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    jti: Mapped[str] = mapped_column(String(64), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    replaced_by_jti: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PasswordResetToken(TimestampMixin, Base):
    """密码重置令牌（一次性、短时、仅存 Hash）。"""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
