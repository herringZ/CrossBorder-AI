"""License 与 LicenseActivation：许可证与激活记录。

安全：License 只保存激活码的 HMAC-SHA256 Hash（code_hash），明文绝不落库。
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import ActivationStatus, LicenseStatus, sa_enum
from app.models.mixins import AuditMixin, TenantMixin

if TYPE_CHECKING:
    from app.models.organization import Organization


class License(TenantMixin, AuditMixin, Base):
    __tablename__ = "licenses"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 只存激活码 Hash，不存明文
    code_hash: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    # 仅用于 UI 展示的码前缀（如 "CBAI-XXXX"），不足以还原明文
    code_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    plan: Mapped[str] = mapped_column(
        String(32), nullable=False, default="standard", server_default="standard"
    )
    status: Mapped[LicenseStatus] = mapped_column(
        sa_enum(LicenseStatus),
        nullable=False,
        default=LicenseStatus.ACTIVE,
        server_default=LicenseStatus.ACTIVE.value,
    )
    max_stores: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    max_activations: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    organization: Mapped["Organization"] = relationship(back_populates="licenses")
    activations: Mapped[list["LicenseActivation"]] = relationship(
        back_populates="license", cascade="all, delete-orphan"
    )


class LicenseActivation(TenantMixin, AuditMixin, Base):
    __tablename__ = "license_activations"
    __table_args__ = (
        UniqueConstraint(
            "license_id",
            "machine_fingerprint_hash",
            name="uq_license_activations_license_machine",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    license_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("licenses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 机器指纹只存 Hash
    machine_fingerprint_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    machine_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[ActivationStatus] = mapped_column(
        sa_enum(ActivationStatus),
        nullable=False,
        default=ActivationStatus.ACTIVE,
        server_default=ActivationStatus.ACTIVE.value,
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    license: Mapped["License"] = relationship(back_populates="activations")
