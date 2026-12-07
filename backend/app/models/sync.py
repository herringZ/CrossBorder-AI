"""SyncJob 与 SyncCursor：同步任务与增量游标。"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import (
    Platform,
    SyncJobStatus,
    SyncJobType,
    SyncResource,
    sa_enum,
)
from app.models.mixins import AuditMixin, TenantMixin

if TYPE_CHECKING:
    from app.models.store import Store


class SyncJob(TenantMixin, AuditMixin, Base):
    __tablename__ = "sync_jobs"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_sync_jobs_org_idempotency"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 租户绑定：platform 由服务端从 store 派生（不信任消息/客户端），与 org/store/sync_type 一起构成任务归属。
    platform: Mapped[Platform] = mapped_column(
        sa_enum(Platform),
        nullable=False,
        default=Platform.SHOPEE,
        server_default=Platform.SHOPEE.value,
    )
    resource: Mapped[SyncResource] = mapped_column(sa_enum(SyncResource), nullable=False)
    job_type: Mapped[SyncJobType] = mapped_column(
        sa_enum(SyncJobType),
        nullable=False,
        default=SyncJobType.INCREMENTAL,
        server_default=SyncJobType.INCREMENTAL.value,
    )
    status: Mapped[SyncJobStatus] = mapped_column(
        sa_enum(SyncJobStatus),
        nullable=False,
        default=SyncJobStatus.PENDING,
        server_default=SyncJobStatus.PENDING.value,
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    # 抓取范围快照（page_size / max_pages / max_items / time_range_days 等），供重试/复现。
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    requested_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    stats: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    store: Mapped["Store"] = relationship()


class SyncCursor(TenantMixin, AuditMixin, Base):
    __tablename__ = "sync_cursors"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "store_id",
            "resource",
            name="uq_sync_cursors_org_store_resource",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resource: Mapped[SyncResource] = mapped_column(sa_enum(SyncResource), nullable=False)
    # 增量拉取位点（如 update_time / pagination token）
    cursor_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    store: Mapped["Store"] = relationship()
