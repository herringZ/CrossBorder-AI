"""PlatformAccount 与 PlatformCredential：平台账号与加密凭证。

安全：``PlatformCredential.secret_value`` 使用 EncryptedString，
库内只保存 Fernet 密文（对称密钥来自 CREDENTIAL_ENCRYPTION_KEY）。
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import BigIntPK, EncryptedString
from app.models.enums import (
    AccountStatus,
    AccountType,
    AppCredentialMode,
    CredentialType,
    Platform,
    sa_enum,
)
from app.models.mixins import AuditMixin, TenantMixin

if TYPE_CHECKING:
    from app.models.store import Store


class PlatformAccount(TenantMixin, AuditMixin, Base):
    """平台侧账号/授权主体（如 Shopee shop / merchant）。"""

    __tablename__ = "platform_accounts"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "platform",
            "external_account_id",
            name="uq_platform_accounts_org_platform_external",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    store_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="SET NULL"), nullable=True, index=True
    )
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform),
        nullable=False,
        default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    account_type: Mapped[AccountType] = mapped_column(
        sa_enum(AccountType),
        nullable=False,
        default=AccountType.MERCHANT,
        server_default=AccountType.MERCHANT.value,
    )
    # 平台侧主体 ID（如 merchant_id / shop_id）
    external_account_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[AccountStatus] = mapped_column(
        sa_enum(AccountStatus),
        nullable=False,
        default=AccountStatus.CONNECTED,
        server_default=AccountStatus.CONNECTED.value,
    )

    store: Mapped["Store | None"] = relationship(back_populates="platform_accounts")
    credentials: Mapped[list["PlatformCredential"]] = relationship(
        back_populates="platform_account", cascade="all, delete-orphan"
    )


class PlatformCredential(TenantMixin, AuditMixin, Base):
    """平台凭证（access/refresh token 等），值加密保存。"""

    __tablename__ = "platform_credentials"
    __table_args__ = (
        UniqueConstraint(
            "platform_account_id",
            "credential_type",
            name="uq_platform_credentials_account_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("platform_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credential_type: Mapped[CredentialType] = mapped_column(
        sa_enum(CredentialType), nullable=False
    )
    # 加密列：库内是密文，业务代码读写明文
    secret_value: Mapped[str] = mapped_column(EncryptedString(), nullable=False)
    # 加密所用主密钥版本（轮换时递增；解密可按版本选择对应密钥）
    encryption_key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scopes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[AccountStatus] = mapped_column(
        sa_enum(AccountStatus),
        nullable=False,
        default=AccountStatus.CONNECTED,
        server_default=AccountStatus.CONNECTED.value,
    )

    platform_account: Mapped["PlatformAccount"] = relationship(
        back_populates="credentials"
    )


class PlatformApplicationCredential(TenantMixin, AuditMixin, Base):
    """平台应用凭证（Partner/App ID + 加密 App Secret），P2.13 凭证产品化。

    与 ``PlatformCredential``（店铺授权 access/refresh token）语义不同：本表为**应用级**凭证，
    按 ``(organization_id, platform)`` 唯一；``mode`` 区分 PLATFORM_MANAGED / ORGANIZATION_MANAGED。
    ``app_secret`` 使用 EncryptedString 加密入库；API 仅返回掩码，绝不返回明文。
    """

    __tablename__ = "platform_application_credentials"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "platform", name="uq_platform_app_cred_org_platform"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform),
        nullable=False,
        default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    mode: Mapped[AppCredentialMode] = mapped_column(
        sa_enum(AppCredentialMode),
        nullable=False,
        default=AppCredentialMode.PLATFORM_MANAGED,
        server_default=AppCredentialMode.PLATFORM_MANAGED.value,
    )
    partner_id: Mapped[str] = mapped_column(String(64), nullable=False)
    app_secret: Mapped[str] = mapped_column(EncryptedString(), nullable=False)
    encryption_key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )
    oauth_callback_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
