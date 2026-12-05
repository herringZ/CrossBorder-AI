"""Store：店铺（Shopee 等平台的店铺实体，租户级）。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import Platform, StoreStatus, sa_enum
from app.models.mixins import AuditMixin, TenantMixin

if TYPE_CHECKING:
    from app.models.organization import Organization
    from app.models.platform import PlatformAccount


class Store(TenantMixin, AuditMixin, Base):
    __tablename__ = "stores"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "platform",
            "external_store_id",
            name="uq_stores_org_platform_external",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform),
        nullable=False,
        default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # 平台侧店铺 ID（如 Shopee shop_id）
    external_store_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    region: Mapped[str | None] = mapped_column(String(8), nullable=True)
    status: Mapped[StoreStatus] = mapped_column(
        sa_enum(StoreStatus),
        nullable=False,
        default=StoreStatus.UNAUTHORIZED,
        server_default=StoreStatus.UNAUTHORIZED.value,
    )

    organization: Mapped["Organization"] = relationship(back_populates="stores")
    platform_accounts: Mapped[list["PlatformAccount"]] = relationship(
        back_populates="store"
    )
