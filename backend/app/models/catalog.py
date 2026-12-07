"""P2.8-03 只读同步落库模型：商品 / SKU / 订单 / 订单明细 / 库存。

设计要点：
- **不重复造同步表**：任务/游标/配置复用既有 ``sync_jobs`` / ``sync_cursors`` / ``sync_configs``；
  本模块只新增「平台数据本地镜像」表，供只读同步落库与后续查询。
- **租户隔离**：全部经 ``TenantMixin`` 注入 ``organization_id``，服务端强制过滤；
  唯一键均含租户维度（``organization_id`` + ``store_id`` + 平台外部 ID），避免跨租户碰撞。
- **外部 ID 唯一**：同一店铺内平台 ID 唯一（``uq_*_org_store_*``），保证幂等 upsert 不产生重复。
- **数据关系正确**：``CatalogProduct 1—N CatalogProductSku``；``CatalogOrder 1—N CatalogOrderItem``；
  ``CatalogInventory`` 通过 ``store_id + external_item_id + external_model_id`` 关联 SKU（库存-SKU）。
- **PII 脱敏**：订单表**不存明文买家 PII**；仅保留脱敏占位（``***MASKED***``）。明文 PII 若需存储，
  走独立加密表 ``order_buyer_pii``（见 P2-002），不在此镜像表。
- **幂等**：写入方（``CatalogWriter``）按唯一键先查后写，重复执行只更新、不新增。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import Platform, sa_enum
from app.models.mixins import AuditMixin, TenantMixin

if TYPE_CHECKING:  # pragma: no cover
    pass


class CatalogProduct(TenantMixin, AuditMixin, Base):
    """商品主表（平台 item 级）。"""

    __tablename__ = "shopee_products"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "external_item_id",
            name="uq_shopee_products_org_store_item",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform), nullable=False, default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    external_item_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    item_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    item_sku: Mapped[str | None] = mapped_column(String(200), nullable=True)
    category_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    item_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    has_model: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    price_info: Mapped[list | None] = mapped_column(JSON, nullable=True)
    image: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    weight: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dimension: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    logistic_info: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_updated_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # --- P2.9-02 安全对账（下架/删除不因单次缺失批量删）---
    # 最近一次在平台列表中「看到」该商品的时间（每次被拉取到即刷新）。
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 连续全量同步「缺失」次数（被看到即归零）；达到阈值才软删除，绝不物理删除。
    missing_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # 软删除标记（True=平台已删除/长期缺失；行数据仍保留，可被重新看到时复活）。
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )

    skus: Mapped[list["CatalogProductSku"]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class CatalogProductSku(TenantMixin, AuditMixin, Base):
    """SKU / 型号（商品- SKU 关系）。"""

    __tablename__ = "shopee_product_skus"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "sku_key",
            name="uq_shopee_product_skus_org_store_key",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shopee_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform), nullable=False, default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    # 幂等键：{item_id}:{model_id 或 model_sku 或 'default'}（非空，跨库唯一语义稳定）
    sku_key: Mapped[str] = mapped_column(String(160), nullable=False)
    external_item_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    external_model_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    model_sku: Mapped[str | None] = mapped_column(String(200), nullable=True)
    model_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    price_info: Mapped[list | None] = mapped_column(JSON, nullable=True)
    stock_info_v2: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    product: Mapped["CatalogProduct"] = relationship(back_populates="skus")


class CatalogOrder(TenantMixin, AuditMixin, Base):
    """订单主表（平台订单号级）。买家 PII 仅存脱敏占位。"""

    __tablename__ = "shopee_orders"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "external_order_sn",
            name="uq_shopee_orders_org_store_order",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform), nullable=False, default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    external_order_sn: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # 归一化状态（已知值原样；未知值 -> "UNKNOWN"，绝不以 NULL/猜测掩盖）。
    order_status: Mapped[str | None] = mapped_column(String(48), nullable=True)
    # 平台原始状态字符串（「保留原值」，便于排查/对齐官方新增状态）。
    order_status_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    create_time: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    update_time: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # PII 仅脱敏占位（绝不明文落库；明文走独立加密表 order_buyer_pii）
    buyer_name_masked: Mapped[str | None] = mapped_column(String(64), nullable=True)
    buyer_phone_masked: Mapped[str | None] = mapped_column(String(64), nullable=True)
    buyer_address_masked: Mapped[str | None] = mapped_column(String(200), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    items: Mapped[list["CatalogOrderItem"]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class CatalogOrderItem(TenantMixin, AuditMixin, Base):
    """订单明细（订单-明细关系）。"""

    __tablename__ = "shopee_order_items"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "order_id",
            "line_key",
            name="uq_shopee_order_items_org_store_order_line",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shopee_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform), nullable=False, default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    # 幂等键：{item_id}:{model_id}（非空）
    line_key: Mapped[str] = mapped_column(String(160), nullable=False)
    external_item_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    external_model_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    model_sku: Mapped[str | None] = mapped_column(String(200), nullable=True)
    item_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    quantity_purchased: Mapped[int | None] = mapped_column(Integer, nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    order: Mapped["CatalogOrder"] = relationship(back_populates="items")


class CatalogInventory(TenantMixin, AuditMixin, Base):
    """库存快照（库存-SKU 关系，按 item+model 维度）。"""

    __tablename__ = "shopee_inventory"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "stock_key",
            name="uq_shopee_inventory_org_store_key",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform), nullable=False, default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    # 幂等键：{item_id}:{model_id 或 ''}（非空）
    stock_key: Mapped[str] = mapped_column(String(160), nullable=False)
    external_item_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    external_model_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    item_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    available: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reserved: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stock_info_v2: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # --- P2.9-04 库存唯一快照的安全对账（SKU 删除不因单次缺失误删）---
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    missing_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )


__all__ = [
    "CatalogProduct",
    "CatalogProductSku",
    "CatalogOrder",
    "CatalogOrderItem",
    "CatalogInventory",
]
