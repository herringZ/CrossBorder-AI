"""P2.10-06 Agent Runtime 持久化模型：会话 / 消息 / 执行记录。

设计要点（团队强制）：

- **租户隔离**：全部经 ``TenantMixin`` 注入 ``organization_id``，服务端强制过滤；
  查询/写入一律按 ``organization_id``（会话还按 ``user_id``）约束，**绝不信任客户端 org**。
- **只读业务**：Agent Runtime 只读地调用后端 stats/analytics（服务层），不写任何业务表、
  不进入 Phase 3；这里只记录「谁在什么会话里、用什么工具、得到什么（摘要）」的审计轨迹。
- **无 secret/PII**：消息与执行只保存**聚合后的业务摘要与参数**（store 归属已校验），
  绝不保存 API Key / Token / 买家明文 PII。
- **多轮会话**：``AgentSession`` 保存当前店铺、默认时间范围与状态；``AgentMessage`` 保存问答；
  ``AgentExecution`` 保存每次工具调用的结构化执行记录（供审计与前端回放）。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BigIntPK
from app.models.enums import AgentExecutionStatus, AgentMessageRole, sa_enum
from app.models.mixins import AuditMixin, TenantMixin


class AgentSession(TenantMixin, AuditMixin, Base):
    """NL 查询会话（多轮对话单元，租户 + 用户隔离）。"""

    __tablename__ = "agent_sessions"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 当前店铺（可空=全组织聚合）；**须属本 org**（服务端写入前校验归属）。
    current_store_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    # 默认时间范围口径（本地镜像为快照；仅作展示与参数来源，不做日期过滤）。
    time_range: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # active | archived（删除为物理删除，见 service）。
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AgentMessage(TenantMixin, AuditMixin, Base):
    """会话消息（用户提问 / 助手回答 / 工具引用）。"""

    __tablename__ = "agent_messages"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[AgentMessageRole] = mapped_column(sa_enum(AgentMessageRole), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 助手消息附带的结构化引用（工具名 / 数据截止 / 告警 / 护栏），用于前端展示与审计；不含明文 PII。
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AgentExecution(TenantMixin, AuditMixin, Base):
    """一次 NL 查询的执行记录（工具 + 参数 + 结果摘要 + 状态；只读审计）。"""

    __tablename__ = "agent_executions"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    store_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[AgentExecutionStatus] = mapped_column(
        sa_enum(AgentExecutionStatus),
        nullable=False,
        default=AgentExecutionStatus.SUCCESS,
        server_default=AgentExecutionStatus.SUCCESS.value,
    )
    is_mock: Mapped[bool] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    data_as_of: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    limitations: Mapped[list | None] = mapped_column(JSON, nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


__all__ = ["AgentSession", "AgentMessage", "AgentExecution"]
