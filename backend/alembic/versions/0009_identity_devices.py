"""P2.7-001 identity: devices & device_pairing_codes

新增两张用户级（跨租户）身份表：
- device_pairing_codes：一次性、短时、仅存 Hash 的配对码（绑定签发用户）。
- devices：已配对设备，绑定用户，持有仅存 Hash 的高熵设备凭证；organization_id 为活动组织（可空）。

安全相关列（不得减少）：*_hash、status、expires_at、attempts/max_attempts、revoked_*。
配对码/设备凭证明文绝不落库，仅存 HMAC-SHA256(value, pepper)。

跨表关联列（devices.pairing_code_id / device_pairing_codes.consumed_device_id）以 BIGINT
逻辑关联保存（不建 DB 级 FK），避免两表循环外键导致的 DDL 顺序问题。

Revision ID: 0009_identity_devices
Revises: 0008_sync_configs
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0009_identity_devices"
down_revision: str | None = "0008_sync_configs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "device_pairing_codes",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=True),
        sa.Column("code_hash", sa.String(length=128), nullable=False),
        sa.Column("code_prefix", sa.String(length=16), nullable=True),
        sa.Column(
            "status",
            sa.Enum("pending", "consumed", "expired", "revoked", name="pairingcodestatus", native_enum=False, length=32),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="5", nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.Column("consumed_device_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_device_pairing_codes_user_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_device_pairing_codes_organization_id_organizations"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_pairing_codes")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_device_pairing_codes_code_hash")),
    )
    op.create_index(op.f("ix_device_pairing_codes_user_id"), "device_pairing_codes", ["user_id"], unique=False)
    op.create_index(op.f("ix_device_pairing_codes_code_hash"), "device_pairing_codes", ["code_hash"], unique=True)
    op.create_index(op.f("ix_device_pairing_codes_status"), "device_pairing_codes", ["status"], unique=False)
    op.create_index("ix_device_pairing_codes_user_status", "device_pairing_codes", ["user_id", "status"], unique=False)
    op.create_index("ix_device_pairing_codes_expires_at", "device_pairing_codes", ["expires_at"], unique=False)

    op.create_table(
        "devices",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=True),
        sa.Column("device_ref", sa.String(length=64), nullable=False),
        sa.Column("device_name", sa.String(length=120), nullable=True),
        sa.Column(
            "platform",
            sa.Enum("dsh", "cli", "web", "other", name="deviceplatform", native_enum=False, length=32),
            server_default="dsh",
            nullable=False,
        ),
        sa.Column("device_fingerprint_hash", sa.String(length=128), nullable=True),
        sa.Column("credential_hash", sa.String(length=128), nullable=False),
        sa.Column("credential_prefix", sa.String(length=16), nullable=True),
        sa.Column("credential_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "status",
            sa.Enum("active", "revoked", "expired", name="devicestatus", native_enum=False, length=32),
            server_default="active",
            nullable=False,
        ),
        sa.Column("failed_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("revoked_reason", sa.String(length=255), nullable=True),
        sa.Column("pairing_code_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_devices_user_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_devices_organization_id_organizations"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revoked_by_user_id"], ["users.id"], name=op.f("fk_devices_revoked_by_user_id_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
        sa.UniqueConstraint("device_ref", name=op.f("uq_devices_device_ref")),
        sa.UniqueConstraint("credential_hash", name=op.f("uq_devices_credential_hash")),
    )
    op.create_index(op.f("ix_devices_user_id"), "devices", ["user_id"], unique=False)
    op.create_index(op.f("ix_devices_organization_id"), "devices", ["organization_id"], unique=False)
    op.create_index(op.f("ix_devices_device_ref"), "devices", ["device_ref"], unique=True)
    op.create_index(op.f("ix_devices_credential_hash"), "devices", ["credential_hash"], unique=True)
    op.create_index(op.f("ix_devices_status"), "devices", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_devices_status"), table_name="devices")
    op.drop_index(op.f("ix_devices_credential_hash"), table_name="devices")
    op.drop_index(op.f("ix_devices_device_ref"), table_name="devices")
    op.drop_index(op.f("ix_devices_organization_id"), table_name="devices")
    op.drop_index(op.f("ix_devices_user_id"), table_name="devices")
    op.drop_table("devices")

    op.drop_index("ix_device_pairing_codes_expires_at", table_name="device_pairing_codes")
    op.drop_index("ix_device_pairing_codes_user_status", table_name="device_pairing_codes")
    op.drop_index(op.f("ix_device_pairing_codes_status"), table_name="device_pairing_codes")
    op.drop_index(op.f("ix_device_pairing_codes_code_hash"), table_name="device_pairing_codes")
    op.drop_index(op.f("ix_device_pairing_codes_user_id"), table_name="device_pairing_codes")
    op.drop_table("device_pairing_codes")
