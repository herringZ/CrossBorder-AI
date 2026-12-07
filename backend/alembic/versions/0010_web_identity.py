"""P2.8-01 Web identity: users auth fields, member_ref, invites/refresh/reset tokens

变更：
- users 新增：failed_login_count / locked_until / password_changed_at / auth_epoch（会话撤销）。
- organization_members 新增：member_ref（不透明对外成员标识，唯一）。
- 新表：
  - membership_invites：组织成员邀请（一次性、短时、仅存 Hash）
  - auth_refresh_tokens：刷新令牌（轮换 + 家族重放撤销，仅存 Hash）
  - password_reset_tokens：密码重置令牌（一次性、短时、仅存 Hash）

Revision ID: 0010_web_identity
Revises: 0009_identity_devices
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_web_identity"
down_revision: str | None = "0009_identity_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- users：登录失败限制 / 密码变更 / 会话 epoch ---
    op.add_column(
        "users",
        sa.Column("failed_login_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("users", sa.Column("locked_until", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime(), nullable=True))
    op.add_column(
        "users",
        sa.Column("auth_epoch", sa.Integer(), server_default="0", nullable=False),
    )

    # --- organization_members：不透明 member_ref ---
    op.add_column(
        "organization_members", sa.Column("member_ref", sa.String(length=64), nullable=True)
    )
    op.create_index(
        "ix_organization_members_member_ref",
        "organization_members",
        ["member_ref"],
        unique=True,
    )

    # --- membership_invites ---
    op.create_table(
        "membership_invites",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), server_default="viewer", nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "pending", "accepted", "revoked", "expired",
                name="membershipinvitestatus", native_enum=False, length=32,
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="10", nullable=False),
        sa.Column("invited_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column("accepted_user_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name=op.f("fk_membership_invites_organization_id_organizations"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"], ["users.id"],
            name=op.f("fk_membership_invites_invited_by_user_id_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_membership_invites")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_membership_invites_token_hash")),
    )
    op.create_index(op.f("ix_membership_invites_organization_id"), "membership_invites", ["organization_id"], unique=False)
    op.create_index(op.f("ix_membership_invites_email"), "membership_invites", ["email"], unique=False)
    op.create_index(op.f("ix_membership_invites_token_hash"), "membership_invites", ["token_hash"], unique=True)
    op.create_index(op.f("ix_membership_invites_status"), "membership_invites", ["status"], unique=False)
    op.create_index(op.f("ix_membership_invites_expires_at"), "membership_invites", ["expires_at"], unique=False)

    # --- auth_refresh_tokens ---
    op.create_table(
        "auth_refresh_tokens",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("family_id", sa.String(length=64), nullable=False),
        sa.Column("jti", sa.String(length=64), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("replaced_by_jti", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name=op.f("fk_auth_refresh_tokens_user_id_users"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_refresh_tokens_token_hash")),
    )
    op.create_index(op.f("ix_auth_refresh_tokens_user_id"), "auth_refresh_tokens", ["user_id"], unique=False)
    op.create_index(op.f("ix_auth_refresh_tokens_token_hash"), "auth_refresh_tokens", ["token_hash"], unique=True)
    op.create_index(op.f("ix_auth_refresh_tokens_family_id"), "auth_refresh_tokens", ["family_id"], unique=False)
    op.create_index(op.f("ix_auth_refresh_tokens_expires_at"), "auth_refresh_tokens", ["expires_at"], unique=False)

    # --- password_reset_tokens ---
    op.create_table(
        "password_reset_tokens",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name=op.f("fk_password_reset_tokens_user_id_users"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_reset_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_reset_tokens_token_hash")),
    )
    op.create_index(op.f("ix_password_reset_tokens_user_id"), "password_reset_tokens", ["user_id"], unique=False)
    op.create_index(op.f("ix_password_reset_tokens_token_hash"), "password_reset_tokens", ["token_hash"], unique=True)
    op.create_index(op.f("ix_password_reset_tokens_expires_at"), "password_reset_tokens", ["expires_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_password_reset_tokens_expires_at"), table_name="password_reset_tokens")
    op.drop_index(op.f("ix_password_reset_tokens_token_hash"), table_name="password_reset_tokens")
    op.drop_index(op.f("ix_password_reset_tokens_user_id"), table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")

    op.drop_index(op.f("ix_auth_refresh_tokens_expires_at"), table_name="auth_refresh_tokens")
    op.drop_index(op.f("ix_auth_refresh_tokens_family_id"), table_name="auth_refresh_tokens")
    op.drop_index(op.f("ix_auth_refresh_tokens_token_hash"), table_name="auth_refresh_tokens")
    op.drop_index(op.f("ix_auth_refresh_tokens_user_id"), table_name="auth_refresh_tokens")
    op.drop_table("auth_refresh_tokens")

    op.drop_index(op.f("ix_membership_invites_expires_at"), table_name="membership_invites")
    op.drop_index(op.f("ix_membership_invites_status"), table_name="membership_invites")
    op.drop_index(op.f("ix_membership_invites_token_hash"), table_name="membership_invites")
    op.drop_index(op.f("ix_membership_invites_email"), table_name="membership_invites")
    op.drop_index(op.f("ix_membership_invites_organization_id"), table_name="membership_invites")
    op.drop_table("membership_invites")

    op.drop_index("ix_organization_members_member_ref", table_name="organization_members")
    op.drop_column("organization_members", "member_ref")

    op.drop_column("users", "auth_epoch")
    op.drop_column("users", "password_changed_at")
    op.drop_column("users", "locked_until")
    op.drop_column("users", "failed_login_count")
