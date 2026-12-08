"""P2.13 platform application credentials (app_id/partner_id + encrypted app_secret).

Revision ID: 0016_platform_app_credentials
Revises: 0015_llm_cost_ledger
Create Date: 2026-12-11

新增表 platform_application_credentials：平台应用凭证（产品化 Web 配置）。
与 platform_credentials（店铺授权 access/refresh token）语义不同，不重复。
app_secret 加密存储（EncryptedString，密文）；API 仅返回掩码。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_platform_app_credentials"
down_revision = "0015_llm_cost_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_application_credentials",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "organization_id",
            sa.BigInteger(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("platform", sa.String(length=32), nullable=False, server_default="shopee"),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="platform_managed"),
        sa.Column("partner_id", sa.String(length=64), nullable=False),
        sa.Column("app_secret", sa.Text(), nullable=False),
        sa.Column("encryption_key_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("oauth_callback_uri", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), nullable=True),
        sa.UniqueConstraint(
            "organization_id", "platform", name="uq_platform_app_cred_org_platform"
        ),
    )


def downgrade() -> None:
    op.drop_table("platform_application_credentials")
