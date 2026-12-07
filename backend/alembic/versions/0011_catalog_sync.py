"""catalog sync (P2.8-03)

新增商品/订单/库存只读同步的本地镜像表，并给 sync_jobs 增加 platform/scope 列。

- 复用既有 sync_jobs / sync_cursors / sync_configs（不重建）；仅新增镜像数据表：
  - shopee_products       商品主表（外部 item_id 唯一 / 店铺）
  - shopee_product_skus   SKU/型号（商品-SKU 关系；sku_key 唯一 / 店铺）
  - shopee_orders         订单主表（外部 order_sn 唯一 / 店铺；买家 PII 仅脱敏占位）
  - shopee_order_items    订单明细（订单-明细关系；line_key 唯一 / 订单）
  - shopee_inventory      库存快照（库存-SKU；stock_key 唯一 / 店铺）
- sync_jobs 增加：platform（服务端绑定的平台，默认 shopee）、scope（抓取范围快照 JSON）。

Revision ID: 0011_catalog_sync
Revises: 0010_web_identity
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0011_catalog_sync"
down_revision: str | None = "0010_web_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _platform_enum() -> sa.Enum:
    return sa.Enum("shopee", name="platform", native_enum=False, length=32)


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
    # 1) sync_jobs 增加 platform / scope
    with op.batch_alter_table("sync_jobs") as batch:
        batch.add_column(sa.Column("platform", _platform_enum(), server_default="shopee", nullable=False))
        batch.add_column(sa.Column("scope", sa.JSON(), nullable=True))

    # 2) shopee_products
    op.create_table(
        "shopee_products",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", _platform_enum(), server_default="shopee", nullable=False),
        sa.Column("external_item_id", sa.BigInteger(), nullable=False),
        sa.Column("item_name", sa.String(length=500), nullable=True),
        sa.Column("item_sku", sa.String(length=200), nullable=True),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column("item_status", sa.String(length=32), nullable=True),
        sa.Column("has_model", sa.Boolean(), nullable=True),
        sa.Column("price_info", sa.JSON(), nullable=True),
        sa.Column("image", sa.JSON(), nullable=True),
        sa.Column("weight", sa.String(length=64), nullable=True),
        sa.Column("dimension", sa.JSON(), nullable=True),
        sa.Column("logistic_info", sa.JSON(), nullable=True),
        sa.Column("source_updated_at", sa.BigInteger(), nullable=True),
        sa.Column("synced_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_shopee_products_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_shopee_products_store_id_stores"), ondelete="CASCADE"),
        *_audit_fks("shopee_products"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopee_products")),
        sa.UniqueConstraint("organization_id", "store_id", "external_item_id", name="uq_shopee_products_org_store_item"),
    )
    op.create_index(op.f("ix_shopee_products_organization_id"), "shopee_products", ["organization_id"], unique=False)
    op.create_index(op.f("ix_shopee_products_store_id"), "shopee_products", ["store_id"], unique=False)
    op.create_index(op.f("ix_shopee_products_external_item_id"), "shopee_products", ["external_item_id"], unique=False)

    # 3) shopee_product_skus
    op.create_table(
        "shopee_product_skus",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", _platform_enum(), server_default="shopee", nullable=False),
        sa.Column("sku_key", sa.String(length=160), nullable=False),
        sa.Column("external_item_id", sa.BigInteger(), nullable=True),
        sa.Column("external_model_id", sa.BigInteger(), nullable=True),
        sa.Column("model_sku", sa.String(length=200), nullable=True),
        sa.Column("model_status", sa.String(length=32), nullable=True),
        sa.Column("price_info", sa.JSON(), nullable=True),
        sa.Column("stock_info_v2", sa.JSON(), nullable=True),
        sa.Column("synced_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_shopee_product_skus_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_shopee_product_skus_store_id_stores"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["shopee_products.id"], name=op.f("fk_shopee_product_skus_product_id_shopee_products"), ondelete="CASCADE"),
        *_audit_fks("shopee_product_skus"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopee_product_skus")),
        sa.UniqueConstraint("organization_id", "store_id", "sku_key", name="uq_shopee_product_skus_org_store_key"),
    )
    op.create_index(op.f("ix_shopee_product_skus_organization_id"), "shopee_product_skus", ["organization_id"], unique=False)
    op.create_index(op.f("ix_shopee_product_skus_store_id"), "shopee_product_skus", ["store_id"], unique=False)
    op.create_index(op.f("ix_shopee_product_skus_product_id"), "shopee_product_skus", ["product_id"], unique=False)
    op.create_index(op.f("ix_shopee_product_skus_external_model_id"), "shopee_product_skus", ["external_model_id"], unique=False)

    # 4) shopee_orders
    op.create_table(
        "shopee_orders",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", _platform_enum(), server_default="shopee", nullable=False),
        sa.Column("external_order_sn", sa.String(length=64), nullable=False),
        sa.Column("order_status", sa.String(length=48), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=True),
        sa.Column("total_amount", sa.Numeric(18, 4), nullable=True),
        sa.Column("create_time", sa.BigInteger(), nullable=True),
        sa.Column("update_time", sa.BigInteger(), nullable=True),
        sa.Column("buyer_name_masked", sa.String(length=64), nullable=True),
        sa.Column("buyer_phone_masked", sa.String(length=64), nullable=True),
        sa.Column("buyer_address_masked", sa.String(length=200), nullable=True),
        sa.Column("synced_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_shopee_orders_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_shopee_orders_store_id_stores"), ondelete="CASCADE"),
        *_audit_fks("shopee_orders"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopee_orders")),
        sa.UniqueConstraint("organization_id", "store_id", "external_order_sn", name="uq_shopee_orders_org_store_order"),
    )
    op.create_index(op.f("ix_shopee_orders_organization_id"), "shopee_orders", ["organization_id"], unique=False)
    op.create_index(op.f("ix_shopee_orders_store_id"), "shopee_orders", ["store_id"], unique=False)
    op.create_index(op.f("ix_shopee_orders_external_order_sn"), "shopee_orders", ["external_order_sn"], unique=False)

    # 5) shopee_order_items
    op.create_table(
        "shopee_order_items",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", _platform_enum(), server_default="shopee", nullable=False),
        sa.Column("line_key", sa.String(length=160), nullable=False),
        sa.Column("external_item_id", sa.BigInteger(), nullable=True),
        sa.Column("external_model_id", sa.BigInteger(), nullable=True),
        sa.Column("model_sku", sa.String(length=200), nullable=True),
        sa.Column("item_name", sa.String(length=500), nullable=True),
        sa.Column("quantity_purchased", sa.Integer(), nullable=True),
        sa.Column("synced_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_shopee_order_items_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_shopee_order_items_store_id_stores"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["order_id"], ["shopee_orders.id"], name=op.f("fk_shopee_order_items_order_id_shopee_orders"), ondelete="CASCADE"),
        *_audit_fks("shopee_order_items"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopee_order_items")),
        sa.UniqueConstraint("organization_id", "store_id", "order_id", "line_key", name="uq_shopee_order_items_org_store_order_line"),
    )
    op.create_index(op.f("ix_shopee_order_items_organization_id"), "shopee_order_items", ["organization_id"], unique=False)
    op.create_index(op.f("ix_shopee_order_items_store_id"), "shopee_order_items", ["store_id"], unique=False)
    op.create_index(op.f("ix_shopee_order_items_order_id"), "shopee_order_items", ["order_id"], unique=False)

    # 6) shopee_inventory
    op.create_table(
        "shopee_inventory",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", _platform_enum(), server_default="shopee", nullable=False),
        sa.Column("stock_key", sa.String(length=160), nullable=False),
        sa.Column("external_item_id", sa.BigInteger(), nullable=False),
        sa.Column("external_model_id", sa.BigInteger(), nullable=True),
        sa.Column("item_status", sa.String(length=32), nullable=True),
        sa.Column("model_status", sa.String(length=32), nullable=True),
        sa.Column("available", sa.Integer(), nullable=True),
        sa.Column("reserved", sa.Integer(), nullable=True),
        sa.Column("stock_info_v2", sa.JSON(), nullable=True),
        sa.Column("synced_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name=op.f("fk_shopee_inventory_organization_id_organizations"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_shopee_inventory_store_id_stores"), ondelete="CASCADE"),
        *_audit_fks("shopee_inventory"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopee_inventory")),
        sa.UniqueConstraint("organization_id", "store_id", "stock_key", name="uq_shopee_inventory_org_store_key"),
    )
    op.create_index(op.f("ix_shopee_inventory_organization_id"), "shopee_inventory", ["organization_id"], unique=False)
    op.create_index(op.f("ix_shopee_inventory_store_id"), "shopee_inventory", ["store_id"], unique=False)
    op.create_index(op.f("ix_shopee_inventory_external_item_id"), "shopee_inventory", ["external_item_id"], unique=False)
    op.create_index(op.f("ix_shopee_inventory_external_model_id"), "shopee_inventory", ["external_model_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_shopee_inventory_external_model_id"), table_name="shopee_inventory")
    op.drop_index(op.f("ix_shopee_inventory_external_item_id"), table_name="shopee_inventory")
    op.drop_index(op.f("ix_shopee_inventory_store_id"), table_name="shopee_inventory")
    op.drop_index(op.f("ix_shopee_inventory_organization_id"), table_name="shopee_inventory")
    op.drop_table("shopee_inventory")

    op.drop_index(op.f("ix_shopee_order_items_order_id"), table_name="shopee_order_items")
    op.drop_index(op.f("ix_shopee_order_items_store_id"), table_name="shopee_order_items")
    op.drop_index(op.f("ix_shopee_order_items_organization_id"), table_name="shopee_order_items")
    op.drop_table("shopee_order_items")

    op.drop_index(op.f("ix_shopee_orders_external_order_sn"), table_name="shopee_orders")
    op.drop_index(op.f("ix_shopee_orders_store_id"), table_name="shopee_orders")
    op.drop_index(op.f("ix_shopee_orders_organization_id"), table_name="shopee_orders")
    op.drop_table("shopee_orders")

    op.drop_index(op.f("ix_shopee_product_skus_external_model_id"), table_name="shopee_product_skus")
    op.drop_index(op.f("ix_shopee_product_skus_product_id"), table_name="shopee_product_skus")
    op.drop_index(op.f("ix_shopee_product_skus_store_id"), table_name="shopee_product_skus")
    op.drop_index(op.f("ix_shopee_product_skus_organization_id"), table_name="shopee_product_skus")
    op.drop_table("shopee_product_skus")

    op.drop_index(op.f("ix_shopee_products_external_item_id"), table_name="shopee_products")
    op.drop_index(op.f("ix_shopee_products_store_id"), table_name="shopee_products")
    op.drop_index(op.f("ix_shopee_products_organization_id"), table_name="shopee_products")
    op.drop_table("shopee_products")

    with op.batch_alter_table("sync_jobs") as batch:
        batch.drop_column("scope")
        batch.drop_column("platform")
