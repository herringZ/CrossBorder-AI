"""Store：店铺（Shopee 等平台的店铺实体，租户级）。"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import Platform, ShopType, StoreStatus, sa_enum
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

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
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
    # 店铺经营形态（P2.6-002）：默认 unknown，现有数据迁移为 unknown，禁止猜测真实类型
    shop_type: Mapped[ShopType] = mapped_column(
        sa_enum(ShopType),
        nullable=False,
        default=ShopType.UNKNOWN,
        server_default=ShopType.UNKNOWN.value,
        index=True,
    )
    # 跨境店 merchant_id（可空；本地店通常 NULL；由 get_shop_info 回填，本期不强填）
    merchant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[StoreStatus] = mapped_column(
        sa_enum(StoreStatus),
        nullable=False,
        default=StoreStatus.UNAUTHORIZED,
        server_default=StoreStatus.UNAUTHORIZED.value,
    )
    # P2.13 店铺授权全貌（拿到店铺表即可看到授权方式/状态/过期；token 密文在 PlatformCredential）
    auth_method: Mapped[str] = mapped_column(
        String(16), nullable=False, default="oauth", server_default="oauth"
    )
    auth_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unauthorized", server_default="unauthorized"
    )
    token_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="missing", server_default="missing"
    )
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    organization: Mapped["Organization"] = relationship(back_populates="stores")
    platform_accounts: Mapped[list["PlatformAccount"]] = relationship(
        back_populates="store"
    )
