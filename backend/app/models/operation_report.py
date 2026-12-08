"""P2.10-08 定时日报 / 周报模型：报告 + 调度配置。

设计要点（团队强制）：

- **只读**：报告内容来自后端 stats/analytics（服务层聚合 + 规则结论 + LLM 叙述），
  不写任何业务表、不进入 Phase 3。
- **数据截止 / 无同步标过期**：``data_cutoff`` = 最近一次成功同步时间；**无成功同步时状态置
  ``STALE`` 并显式标注数据过期，绝不伪造数据/时间**。
- **幂等**：``(organization_id, idempotency_key)`` 唯一；同一周期+数据截止重复生成返回既有报告。
- **重新生成**：``trigger=REGENERATE`` 且 ``version`` 递增，保留历史版本（append-only 语义）。
- **时区**：``timezone``（IANA，如 Asia/Shanghai）用于计算报告周期边界（本地日/ISO 周），
  存储时间统一 UTC。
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
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import ReportStatus, ReportTrigger, ReportType, sa_enum
from app.models.mixins import AuditMixin, TenantMixin


class ReportSchedule(TenantMixin, AuditMixin, Base):
    """报告调度配置（每 org / store / report_type 一条；含时区与开关）。"""

    __tablename__ = "report_schedules"
    __table_args__ = (
        # scope_key = str(store_id) 或 "all"，避免 NULL 在唯一键下重复。
        UniqueConstraint(
            "organization_id", "scope_key", "report_type",
            name="uq_report_schedules_org_scope_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    scope_key: Mapped[str] = mapped_column(String(32), nullable=False, default="all", server_default="all")
    report_type: Mapped[ReportType] = mapped_column(sa_enum(ReportType), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Shanghai", server_default="Asia/Shanghai")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    schedule_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=8, server_default="8")
    schedule_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 周报：0=周一 ... 6=周日（ISO 语义）；日报忽略。
    schedule_weekday: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_period_key: Mapped[str | None] = mapped_column(String(64), nullable=True)


class OperationReport(TenantMixin, AuditMixin, Base):
    """运营日报 / 周报（快照式；无同步标 STALE）。"""

    __tablename__ = "operation_reports"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "idempotency_key",
            name="uq_operation_reports_org_idem",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="SET NULL"), nullable=True, index=True
    )
    report_type: Mapped[ReportType] = mapped_column(sa_enum(ReportType), nullable=False, index=True)
    status: Mapped[ReportStatus] = mapped_column(
        sa_enum(ReportStatus),
        nullable=False,
        default=ReportStatus.PENDING,
        server_default=ReportStatus.PENDING.value,
        index=True,
    )
    trigger: Mapped[ReportTrigger] = mapped_column(
        sa_enum(ReportTrigger),
        nullable=False,
        default=ReportTrigger.SCHEDULED,
        server_default=ReportTrigger.SCHEDULED.value,
    )
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Shanghai", server_default="Asia/Shanghai")
    # 周期（UTC 边界）与本地标签（如 2026-12-08 / 2026-W49）。
    period_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    period_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    period_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # 数据截止（最近成功同步时间，UTC）；None=无成功同步（过期）。
    data_cutoff: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    data_source: Mapped[str] = mapped_column(String(32), nullable=False, default="stats_api", server_default="stats_api")
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 结构化内容：总览 + 商品/订单/库存分析信封 + 派生结论；不含明文 PII。
    content: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    limitations: Mapped[list | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


__all__ = ["ReportSchedule", "OperationReport"]
