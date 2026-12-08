"""P2.13 store authorization summary columns (auth_method/auth_status/token_status/token_expires_at).

Revision ID: 0017_store_auth_summary
Revises: 0016_platform_app_credentials
Create Date: 2026-12-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0017_store_auth_summary"
down_revision = "0016_platform_app_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "stores",
        sa.Column("auth_method", sa.String(length=16), nullable=False, server_default="oauth"),
    )
    op.add_column(
        "stores",
        sa.Column("auth_status", sa.String(length=16), nullable=False, server_default="unauthorized"),
    )
    op.add_column(
        "stores",
        sa.Column("token_status", sa.String(length=16), nullable=False, server_default="missing"),
    )
    op.add_column("stores", sa.Column("token_expires_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("stores", "token_expires_at")
    op.drop_column("stores", "token_status")
    op.drop_column("stores", "auth_status")
    op.drop_column("stores", "auth_method")
