"""P2.7-001 多租户身份：设备（Device）与设备配对码（DevicePairingCode）。

设计约束（见 docs/P2.7_IDENTITY.md §8 / ADR-0006）：
- **设备是用户级跨租户实体**：`devices.user_id` 归属用户；`organization_id` 仅表示
  「当前活动组织」（服务端维护、可空），因此**不套 TenantMixin**，访问控制以 user_id 归属为准。
- **只存 Hash**：配对码（code_hash）与设备凭证（credential_hash）均存
  HMAC-SHA256(value, pepper)，**明文仅在创建时返回一次**，绝不落库。
- **一次性 / 短时 / 限次**：配对码 status 状态机 + expires_at + attempts/max_attempts。
- 两个跨表关联列（devices.pairing_code_id / device_pairing_codes.consumed_device_id）
  为避免 devices ↔ device_pairing_codes 的循环外键（SQLite create_all / MySQL DDL 顺序问题），
  以 BIGINT 逻辑关联列保存（不建 DB 级 FK），不影响安全语义与审计追溯。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import (
    DevicePlatform,
    DeviceStatus,
    PairingCodeStatus,
    sa_enum,
)
from app.models.mixins import TimestampMixin


class DevicePairingCode(TimestampMixin, Base):
    """一次性、短时、仅存 Hash 的设备配对码（绑定签发用户）。"""

    __tablename__ = "device_pairing_codes"
    __table_args__ = (
        Index("ix_device_pairing_codes_user_status", "user_id", "status"),
        Index("ix_device_pairing_codes_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 可选预作用域；通常为 NULL（配对成功后再由用户显式切换组织）
    organization_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
    )
    # HMAC-SHA256(code, PAIRING_CODE_PEPPER) —— 仅 Hash，唯一
    code_hash: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    # 展示用（末 4 位），不足以重建明文
    code_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[PairingCodeStatus] = mapped_column(
        sa_enum(PairingCodeStatus),
        nullable=False,
        default=PairingCodeStatus.PENDING,
        server_default=PairingCodeStatus.PENDING.value,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 逻辑关联：消费生成的设备（避免循环 FK）
    consumed_device_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Device(TimestampMixin, Base):
    """已配对设备：绑定用户，持有仅存 Hash 的高熵设备凭证。"""

    __tablename__ = "devices"
    __table_args__ = (
        Index("ix_devices_user_id", "user_id"),
        Index("ix_devices_organization_id", "organization_id"),
        Index("ix_devices_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # 活动组织（服务端维护）；可为空（多组织且尚未显式选择）
    organization_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
    )
    device_ref: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    device_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    platform: Mapped[DevicePlatform] = mapped_column(
        sa_enum(DevicePlatform),
        nullable=False,
        default=DevicePlatform.DSH,
        server_default=DevicePlatform.DSH.value,
    )
    device_fingerprint_hash: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    # HMAC-SHA256(secret, DEVICE_CREDENTIAL_PEPPER) —— 仅 Hash，唯一
    credential_hash: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    credential_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    credential_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    status: Mapped[DeviceStatus] = mapped_column(
        sa_enum(DeviceStatus),
        nullable=False,
        default=DeviceStatus.ACTIVE,
        server_default=DeviceStatus.ACTIVE.value,
    )
    failed_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 逻辑关联：签发该设备的配对码（避免循环 FK）
    pairing_code_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
