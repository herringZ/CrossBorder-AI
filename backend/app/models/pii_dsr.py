"""PiiDsrRequest：PII 数据主体请求（导出/删除）载体（P2.6-003 SEC-P2）。

设计约束：
- 独立表 `pii_dsr_requests`（契约 §1.2），租户隔离（TenantMixin）+ 审计字段。
- maker-checker：`approval_id` 关联 `approval_requests`（复用 ApprovalService/ApprovalGuard），
  申请人 != 审批人；approval 通过后 confirm 二次确认执行前经 ApprovalGuard.ensure_approved。
- **仅存一次性 token 的 hash**（confirm_token_hash / download_token_hash），不存明文。
- 导出文件短时有效（download_expires_at ≤15min）；下载重新鉴权 + 一次性消费。
- `result` 仅存脱敏结果摘要（条数/状态/时间），**不含 PII 明文**。终态不可变。
- `(organization_id, idempotency_key)` 唯一，保证重复提交返回同一请求。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import DsrAction, DsrStatus, sa_enum
from app.models.mixins import TenantMixin, TimestampMixin


class PiiDsrRequest(TenantMixin, TimestampMixin, Base):
    __tablename__ = "pii_dsr_requests"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "idempotency_key",
            name="uq_pii_dsr_requests_org_idempotency",
        ),
        Index("ix_pii_dsr_requests_org_status", "organization_id", "status"),
        Index("ix_pii_dsr_requests_org_action", "organization_id", "action"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 目标对象（导出/删除对象）；非 PII，可用于关联订单
    external_order_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    action: Mapped[DsrAction] = mapped_column(sa_enum(DsrAction), nullable=False)
    status: Mapped[DsrStatus] = mapped_column(
        sa_enum(DsrStatus),
        nullable=False,
        default=DsrStatus.PENDING,
        server_default=DsrStatus.PENDING.value,
        index=True,
    )
    # maker-checker 审批单（复用 approval_requests）
    approval_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("approval_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    requested_by_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 明确的导出目的 / 删除原因（必填，契约 §1.2）
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # 明确的导出/删除数据范围（字段列表/时间范围等），脱敏摘要
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 一次性 token 的 hash（不存明文）
    confirm_token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    download_token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    download_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 结果摘要（无明文：条数/状态/时间）
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
