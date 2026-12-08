"""P2.10-07 运营建议 / 待办模型。

**只记录决策，绝不执行任何业务写操作**：建议状态（PENDING/ACCEPTED/DISMISSED/COMPLETED）
仅表达运营人员对建议的处理意向，不触发任何平台/数据写、不进入 Phase 3。

- 租户隔离：``TenantMixin`` 注入 ``organization_id``，服务端强制过滤。
- 幂等生成：``source`` + ``source_ref`` 唯一（同一次分析结论重复生成只保留一条），
  避免每次分析都新增重复待办。
- 无 PII/secret：仅保存聚合指标引用与结论文本。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import (
    OperationSuggestionStatus,
    SuggestionPriority,
    sa_enum,
)
from app.models.mixins import AuditMixin, TenantMixin


class OperationSuggestion(TenantMixin, AuditMixin, Base):
    """运营建议 / 待办（只读业务，仅记录决策，不执行写）。"""

    __tablename__ = "operation_suggestions"
    __table_args__ = (
        # 幂等：同一来源下同一来源引用只保留一条（source_ref 为空时允许多条，不参与去重语义）。
        UniqueConstraint(
            "organization_id", "source", "source_ref",
            name="uq_operation_suggestions_org_source_ref",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stores.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[OperationSuggestionStatus] = mapped_column(
        sa_enum(OperationSuggestionStatus),
        nullable=False,
        default=OperationSuggestionStatus.PENDING,
        server_default=OperationSuggestionStatus.PENDING.value,
        index=True,
    )
    priority: Mapped[SuggestionPriority] = mapped_column(
        sa_enum(SuggestionPriority),
        nullable=False,
        default=SuggestionPriority.MEDIUM,
        server_default=SuggestionPriority.MEDIUM.value,
    )
    # 来源：analysis（来自某类分析结论）| agent（Agent 建议）| manual（人工录入）
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual", server_default="manual")
    # 幂等去重引用（如 finding 签名 analysis_type:code:store）。
    source_ref: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    analysis_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 可追溯指标引用（metric_id 列表，来自后端统计口径）。
    metric_refs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # 生成时的证据快照（聚合指标/口径），供复核；不含明文 PII。
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 决策记录（仅记录意向，不执行写）。
    decided_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)


__all__ = ["OperationSuggestion"]
