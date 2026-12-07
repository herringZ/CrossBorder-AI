"""低库存阈值配置（P2.9-04）。

按「店铺默认 + SKU 覆盖」两级配置低库存阈值：
- ``scope_key == ""``          —— 店铺级默认阈值（该店所有 SKU 生效）；
- ``scope_key == <stock_key>`` —— 某个 SKU 的覆盖阈值（``stock_key`` 见
  ``CatalogInventory.stock_key``：``"{item_id}:{model_id|''}"``）。

**未设置不误判**：某 SKU 既无 SKU 覆盖、也无店铺默认 -> 阈值为 ``None``，
低库存评估返回「非低库存」（``reason="no_threshold"``），不会把「没配」误当「0 阈值」。
"""
from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.mixins import AuditMixin, TenantMixin


class InventoryThreshold(TenantMixin, AuditMixin, Base):
    __tablename__ = "inventory_thresholds"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "scope_key",
            name="uq_inventory_thresholds_org_store_scope",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # "" = 店铺默认；否则为 SKU 级 stock_key（item_id:model_id）
    scope_key: Mapped[str] = mapped_column(String(160), nullable=False)
    low_stock_threshold: Mapped[int] = mapped_column(Integer, nullable=False)


__all__ = ["InventoryThreshold"]
