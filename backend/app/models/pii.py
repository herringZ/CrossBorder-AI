"""台湾站买家 PII（个人资料）独立存储。

合规要点（P2-002）：
- 买家姓名/电话/地址等 PII **独立成表**，使用 `EncryptedString` 应用层加密落库（库内密文）。
- 每行带 `retention_expire_at`（采集时间 + PII_RETENTION_DAYS，默认 90 天）；到期由清理任务
  删除或永久去标识化（`PIIStatus.DEIDENTIFIED/PURGED`）。
- **不持久化含 PII 的物流标签**：本表及任何模型均不存储面单/标签文本/PDF。
- 租户隔离（TenantMixin）+ 审计字段（AuditMixin）；访问须经 PiiService 记录 audit_logs。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK, EncryptedString
from app.models.enums import PIIStatus, sa_enum
from app.models.mixins import AuditMixin, TenantMixin


class OrderBuyerPII(TenantMixin, AuditMixin, Base):
    __tablename__ = "order_buyer_pii"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "external_order_id",
            name="uq_order_buyer_pii_org_store_order",
        ),
        Index("ix_order_buyer_pii_retention", "status", "retention_expire_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 平台订单号（非 PII，可用于关联订单业务数据；不随 PII 一起删除）
    external_order_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    region: Mapped[str] = mapped_column(
        String(8), nullable=False, default="TW", server_default="TW"
    )

    # --- 以下为加密 PII（库内密文；到期置空/去标识）---
    buyer_name: Mapped[str | None] = mapped_column(EncryptedString(), nullable=True)
    buyer_phone: Mapped[str | None] = mapped_column(EncryptedString(), nullable=True)
    buyer_address: Mapped[str | None] = mapped_column(EncryptedString(), nullable=True)

    status: Mapped[PIIStatus] = mapped_column(
        sa_enum(PIIStatus),
        nullable=False,
        default=PIIStatus.ACTIVE,
        server_default=PIIStatus.ACTIVE.value,
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    # 保留到期时间（= collected_at + pii_retention_days）
    retention_expire_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    deidentified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    encryption_key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
