"""OAuthState：OAuth 授权流程的一次性 state（防 CSRF / 重放）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import EncryptedString
from app.models.enums import OAuthStateStatus, Platform, sa_enum
from app.models.mixins import AuditMixin, TenantMixin


class OAuthState(TenantMixin, AuditMixin, Base):
    __tablename__ = "oauth_states"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform),
        nullable=False,
        default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    # 只存 state 的 Hash，防止泄漏后被重放
    state_token_hash: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    redirect_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # PKCE code_verifier（加密保存）
    code_verifier: Mapped[str | None] = mapped_column(EncryptedString(), nullable=True)
    # 加密所用主密钥版本（轮换时递增）
    encryption_key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    status: Mapped[OAuthStateStatus] = mapped_column(
        sa_enum(OAuthStateStatus),
        nullable=False,
        default=OAuthStateStatus.PENDING,
        server_default=OAuthStateStatus.PENDING.value,
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
