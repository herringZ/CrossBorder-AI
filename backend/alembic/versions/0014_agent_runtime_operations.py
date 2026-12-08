"""agent runtime + operation suggestions + scheduled reports (P2.10-06/07/08)

新增表（全部租户级，含 organization_id；只读业务，仅存审计/建议/报告）：

- ``agent_sessions``         NL 查询会话（多轮；当前店铺/时间范围/状态）。
- ``agent_messages``         会话消息（user/assistant/tool 引用；无明文 PII）。
- ``agent_executions``       每次工具执行记录（intent/tool/params/status/摘要；审计）。
- ``operation_suggestions``  运营建议/待办（PENDING/ACCEPTED/DISMISSED/COMPLETED；只记录决策）。
- ``report_schedules``       日报/周报调度（开关/时区/时刻，每 org/scope/类型一条）。
- ``operation_reports``      日报/周报（周期/数据截止/幂等/版本/状态；无同步标 STALE）。

Revision ID: 0014_agent_runtime_operations
Revises: 0013_sync_engine_hardening
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0014_agent_runtime_operations"
down_revision: str | None = "0013_sync_engine_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _audit_cols() -> list[sa.Column]:
    return [
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    ]


def _audit_fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f(f"fk_{table}_created_by_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"], ["users.id"], name=op.f(f"fk_{table}_updated_by_user_id_users"), ondelete="SET NULL"
        ),
    ]


def _org_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["organization_id"], ["organizations.id"],
        name=op.f(f"fk_{table}_organization_id_organizations"), ondelete="CASCADE",
    )


def upgrade() -> None:
    # 1) agent_sessions
    op.create_table(
        "agent_sessions",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("current_store_id", sa.BigInteger(), nullable=True),
        sa.Column("time_range", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("message_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_activity_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        _org_fk("agent_sessions"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_agent_sessions_user_id_users"), ondelete="SET NULL"),
        *_audit_fks("agent_sessions"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_sessions")),
    )
    op.create_index(op.f("ix_agent_sessions_organization_id"), "agent_sessions", ["organization_id"], unique=False)
    op.create_index(op.f("ix_agent_sessions_user_id"), "agent_sessions", ["user_id"], unique=False)
    op.create_index(op.f("ix_agent_sessions_current_store_id"), "agent_sessions", ["current_store_id"], unique=False)

    # 2) agent_messages
    op.create_table(
        "agent_messages",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("session_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        *_audit_cols(),
        _org_fk("agent_messages"),
        sa.ForeignKeyConstraint(["session_id"], ["agent_sessions.id"], name=op.f("fk_agent_messages_session_id_agent_sessions"), ondelete="CASCADE"),
        *_audit_fks("agent_messages"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_messages")),
    )
    op.create_index(op.f("ix_agent_messages_organization_id"), "agent_messages", ["organization_id"], unique=False)
    op.create_index(op.f("ix_agent_messages_session_id"), "agent_messages", ["session_id"], unique=False)

    # 3) agent_executions
    op.create_table(
        "agent_executions",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("session_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("store_id", sa.BigInteger(), nullable=True),
        sa.Column("intent", sa.String(length=64), nullable=True),
        sa.Column("tool_name", sa.String(length=64), nullable=True),
        sa.Column("params", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("is_mock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("data_as_of", sa.DateTime(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=True),
        sa.Column("limitations", sa.JSON(), nullable=True),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        *_audit_cols(),
        _org_fk("agent_executions"),
        sa.ForeignKeyConstraint(["session_id"], ["agent_sessions.id"], name=op.f("fk_agent_executions_session_id_agent_sessions"), ondelete="CASCADE"),
        *_audit_fks("agent_executions"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_executions")),
    )
    op.create_index(op.f("ix_agent_executions_organization_id"), "agent_executions", ["organization_id"], unique=False)
    op.create_index(op.f("ix_agent_executions_session_id"), "agent_executions", ["session_id"], unique=False)
    op.create_index(op.f("ix_agent_executions_user_id"), "agent_executions", ["user_id"], unique=False)
    op.create_index(op.f("ix_agent_executions_store_id"), "agent_executions", ["store_id"], unique=False)
    op.create_index(op.f("ix_agent_executions_tool_name"), "agent_executions", ["tool_name"], unique=False)

    # 4) operation_suggestions
    op.create_table(
        "operation_suggestions",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default="medium"),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("source_ref", sa.String(length=160), nullable=True),
        sa.Column("analysis_type", sa.String(length=32), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("recommended_action", sa.Text(), nullable=True),
        sa.Column("metric_refs", sa.JSON(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("decided_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        *_audit_cols(),
        _org_fk("operation_suggestions"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_operation_suggestions_store_id_stores"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decided_by_user_id"], ["users.id"], name=op.f("fk_operation_suggestions_decided_by_user_id_users"), ondelete="SET NULL"),
        *_audit_fks("operation_suggestions"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_operation_suggestions")),
        sa.UniqueConstraint("organization_id", "source", "source_ref", name="uq_operation_suggestions_org_source_ref"),
    )
    op.create_index(op.f("ix_operation_suggestions_organization_id"), "operation_suggestions", ["organization_id"], unique=False)
    op.create_index(op.f("ix_operation_suggestions_store_id"), "operation_suggestions", ["store_id"], unique=False)
    op.create_index(op.f("ix_operation_suggestions_status"), "operation_suggestions", ["status"], unique=False)
    op.create_index(op.f("ix_operation_suggestions_source_ref"), "operation_suggestions", ["source_ref"], unique=False)
    op.create_index(op.f("ix_operation_suggestions_code"), "operation_suggestions", ["code"], unique=False)

    # 5) report_schedules
    op.create_table(
        "report_schedules",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=True),
        sa.Column("scope_key", sa.String(length=32), nullable=False, server_default="all"),
        sa.Column("report_type", sa.String(length=16), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("schedule_hour", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("schedule_minute", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("schedule_weekday", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_period_key", sa.String(length=64), nullable=True),
        *_audit_cols(),
        _org_fk("report_schedules"),
        *_audit_fks("report_schedules"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_schedules")),
        sa.UniqueConstraint("organization_id", "scope_key", "report_type", name="uq_report_schedules_org_scope_type"),
    )
    op.create_index(op.f("ix_report_schedules_organization_id"), "report_schedules", ["organization_id"], unique=False)
    op.create_index(op.f("ix_report_schedules_store_id"), "report_schedules", ["store_id"], unique=False)

    # 6) operation_reports
    op.create_table(
        "operation_reports",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("store_id", sa.BigInteger(), nullable=True),
        sa.Column("report_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("trigger", sa.String(length=16), nullable=False, server_default="scheduled"),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("period_start", sa.DateTime(), nullable=True),
        sa.Column("period_end", sa.DateTime(), nullable=True),
        sa.Column("period_label", sa.String(length=64), nullable=True),
        sa.Column("period_key", sa.String(length=64), nullable=True),
        sa.Column("data_cutoff", sa.DateTime(), nullable=True),
        sa.Column("data_source", sa.String(length=32), nullable=False, server_default="stats_api"),
        sa.Column("is_mock", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("content", sa.JSON(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=True),
        sa.Column("limitations", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("generated_at", sa.DateTime(), nullable=True),
        *_audit_cols(),
        _org_fk("operation_reports"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_operation_reports_store_id_stores"), ondelete="SET NULL"),
        *_audit_fks("operation_reports"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_operation_reports")),
        sa.UniqueConstraint("organization_id", "idempotency_key", name="uq_operation_reports_org_idem"),
    )
    op.create_index(op.f("ix_operation_reports_organization_id"), "operation_reports", ["organization_id"], unique=False)
    op.create_index(op.f("ix_operation_reports_store_id"), "operation_reports", ["store_id"], unique=False)
    op.create_index(op.f("ix_operation_reports_report_type"), "operation_reports", ["report_type"], unique=False)
    op.create_index(op.f("ix_operation_reports_status"), "operation_reports", ["status"], unique=False)
    op.create_index(op.f("ix_operation_reports_period_key"), "operation_reports", ["period_key"], unique=False)
    op.create_index(op.f("ix_operation_reports_idempotency_key"), "operation_reports", ["idempotency_key"], unique=False)


def downgrade() -> None:
    op.drop_table("operation_reports")
    op.drop_table("report_schedules")
    op.drop_table("operation_suggestions")
    op.drop_table("agent_executions")
    op.drop_table("agent_messages")
    op.drop_table("agent_sessions")


__all__ = ["upgrade", "downgrade"]
