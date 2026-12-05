"""add encryption_key_version columns for key rotation (P1-004)

给加密列所属表增加主密钥版本号，支持密钥轮换（新密文写新版本，旧密文按版本解密后重加密）。
- platform_credentials.encryption_key_version
- oauth_states.encryption_key_version

Revision ID: 0003_encryption_key_version
Revises: 0002_core_domain_models
Create Date: 2026-12-05
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0003_encryption_key_version"
down_revision: str | None = "0002_core_domain_models"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("platform_credentials") as batch:
        batch.add_column(
            sa.Column(
                "encryption_key_version",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )
    with op.batch_alter_table("oauth_states") as batch:
        batch.add_column(
            sa.Column(
                "encryption_key_version",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("oauth_states") as batch:
        batch.drop_column("encryption_key_version")
    with op.batch_alter_table("platform_credentials") as batch:
        batch.drop_column("encryption_key_version")
