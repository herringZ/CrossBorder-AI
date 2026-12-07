"""sync reliability (P2.9-02/03/04)

P2.9 同步可靠性增量迁移：
- shopee_products  增 last_seen_at / missing_count / is_deleted —— 下架/删除**安全对账**
  （缺失只累加计数，达阈值才软删除，绝不物理删除、不因单次缺失批量删）。
- shopee_orders    增 order_status_raw —— 状态映射「未知→UNKNOWN 保留原值」。
- shopee_inventory 增 last_seen_at / missing_count / is_deleted —— SKU 删除安全对账 + 唯一快照。
- 新增 inventory_thresholds —— 低库存阈值（店铺默认 + SKU 覆盖；未设置不误判）。

Revision ID: 0012_sync_reliability
Revises: 0011_catalog_sync
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0012_sync_reliability"
down_revision: str | None = "0011_catalog_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _audit_cols() -> list[sa.Column]:
    return [
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    ]


def _audit_fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f(f"fk_{table}_created_by_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"], ["users.id"], name=op.f(f"fk_{table}_updated_by_user_id_users"), ondelete="SET NULL"
        ),
    ]


def upgrade() -> None:
    # 1) shopee_products：安全对账字段
    with op.batch_alter_table("shopee_products") as batch:
        batch.add_column(sa.Column("last_seen_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("missing_count", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="0"))

    # 2) shopee_orders：保留平台原始状态
    with op.batch_alter_table("shopee_orders") as batch:
        batch.add_column(sa.Column("order_status_raw", sa.String(length=64), nullable=True))

    # 3) shopee_inventory：唯一快照 + SKU 删除安全对账字段
    with op.batch_alter_table("shopee_inventory") as batch:
        batch.add_column(sa.Column("last_seen_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("missing_count", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="0"))

    # 4) inventory_thresholds：低库存阈值（店铺默认 + SKU 覆盖）
    op.create_table(
        "inventory_thresholds",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("scope_key", sa.String(length=160), nullable=False),
        sa.Column("low_stock_threshold", sa.Integer(), nullable=False),
        *_audit_cols(),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_inventory_thresholds_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_inventory_thresholds_store_id_stores"), ondelete="CASCADE"),
        *_audit_fks("inventory_thresholds"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_thresholds")),
        sa.UniqueConstraint("organization_id", "store_id", "scope_key", name="uq_inventory_thresholds_org_store_scope"),
    )
    op.create_index(op.f("ix_inventory_thresholds_organization_id"), "inventory_thresholds", ["organization_id"], unique=False)
    op.create_index(op.f("ix_inventory_thresholds_store_id"), "inventory_thresholds", ["store_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_inventory_thresholds_store_id"), table_name="inventory_thresholds")
    op.drop_index(op.f("ix_inventory_thresholds_organization_id"), table_name="inventory_thresholds")
    op.drop_table("inventory_thresholds")

    with op.batch_alter_table("shopee_inventory") as batch:
        batch.drop_column("is_deleted")
        batch.drop_column("missing_count")
        batch.drop_column("last_seen_at")

    with op.batch_alter_table("shopee_orders") as batch:
        batch.drop_column("order_status_raw")

    with op.batch_alter_table("shopee_products") as batch:
        batch.drop_column("is_deleted")
        batch.drop_column("missing_count")
        batch.drop_column("last_seen_at")
