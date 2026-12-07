"""SyncConfig：按店铺 + 资源（商品/订单/库存）的定时同步配置。

- 每 (organization, store, resource) 一条；可配置：是否启用、间隔分钟、抓取范围(scope)、full/incremental。
- `last_run_at/last_status/last_count/next_run_at` 记录最近一次执行与下次计划。
- 真实定时由 Celery Beat 扫描（next_run_at <= now 的启用的配置）触发；Mock 环境可"立即执行"。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import SyncJobType, SyncResource, sa_enum
from app.models.mixins import AuditMixin, TenantMixin


class SyncConfig(TenantMixin, AuditMixin, Base):
    __tablename__ = "sync_configs"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "store_id", "resource", name="uq_sync_configs_org_store_resource"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resource: Mapped[SyncResource] = mapped_column(sa_enum(SyncResource), nullable=False)
    job_type: Mapped[SyncJobType] = mapped_column(
        sa_enum(SyncJobType),
        nullable=False,
        default=SyncJobType.INCREMENTAL,
        server_default=SyncJobType.INCREMENTAL.value,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1"
    )
    interval_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default="60"
    )
    # 抓取范围（JSON）：如 {"page_size":50} / {"time_range_days":15} / {"item_ids":[111]}
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)

    store = relationship("Store")
