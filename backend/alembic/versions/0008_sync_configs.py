"""sync configs (P2.6-SYNC)

创建定时同步配置表 sync_configs：
- 每个 (organization_id, store_id, resource) 唯一；resource ∈ shop/products/orders/inventory。
- 可配置 enabled / interval_minutes / job_type(full|incremental) / scope(JSON 抓取范围)。
- 记录 last_run_at / last_status / last_count / next_run_at 供调度与展示。

Revision ID: 0008_sync_configs
Revises: 0007_pii_dsr_requests
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0008_sync_configs"
down_revision: str | None = "0007_pii_dsr_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sync_configs",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "resource",
            sa.Enum("shop", "products", "orders", "inventory", name="syncresource", native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column(
            "job_type",
            sa.Enum("full", "incremental", name="syncjobtype", native_enum=False, length=32),
            server_default="incremental",
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), server_default="60", nullable=False),
        sa.Column("scope", sa.JSON(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_count", sa.Integer(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_sync_configs_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_sync_configs_store_id_stores"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_configs")),
        sa.UniqueConstraint("organization_id", "store_id", "resource", name="uq_sync_configs_org_store_resource"),
    )
    op.create_index(op.f("ix_sync_configs_organization_id"), "sync_configs", ["organization_id"], unique=False)
    op.create_index(op.f("ix_sync_configs_store_id"), "sync_configs", ["store_id"], unique=False)
    op.create_index(op.f("ix_sync_configs_next_run_at"), "sync_configs", ["next_run_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_sync_configs_next_run_at"), table_name="sync_configs")
    op.drop_index(op.f("ix_sync_configs_store_id"), table_name="sync_configs")
    op.drop_index(op.f("ix_sync_configs_organization_id"), table_name="sync_configs")
    op.drop_table("sync_configs")
