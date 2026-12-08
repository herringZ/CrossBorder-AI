"""llm cost ledger (P2.11-03)

新增表 ``llm_usage_ledger``：LLM 成本台账（append-only，MySQL 持久化）。

- 每次 LLM 调用一条记录：prompt/completion/total tokens 分列、成本（micro-USD 权威 + usd 展示）、
  usage_source（provider/estimated/none）、status、错误码、延迟、所属配额日/月键。
- ``(organization_id, request_id)`` 唯一 —— request_id 防重复计费（幂等结算）。
- 不建 organization 外键（append-only 审计账本；org 存在性由 API 层保证），仅建索引供按组织/周期聚合。

Revision ID: 0015_llm_cost_ledger
Revises: 0014_agent_runtime_operations
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0015_llm_cost_ledger"
down_revision: str | None = "0014_agent_runtime_operations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "llm_usage_ledger",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_micro_usd", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("usage_source", sa.String(length=16), nullable=False, server_default="provider"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("quota_day", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("quota_month", sa.String(length=7), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_usage_ledger")),
        sa.UniqueConstraint("organization_id", "request_id", name="uq_llm_usage_ledger_org_request"),
    )
    op.create_index(op.f("ix_llm_usage_ledger_organization_id"), "llm_usage_ledger", ["organization_id"], unique=False)
    op.create_index(op.f("ix_llm_usage_ledger_request_id"), "llm_usage_ledger", ["request_id"], unique=False)
    op.create_index(op.f("ix_llm_usage_ledger_quota_day"), "llm_usage_ledger", ["quota_day"], unique=False)
    op.create_index(op.f("ix_llm_usage_ledger_quota_month"), "llm_usage_ledger", ["quota_month"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_llm_usage_ledger_quota_month"), table_name="llm_usage_ledger")
    op.drop_index(op.f("ix_llm_usage_ledger_quota_day"), table_name="llm_usage_ledger")
    op.drop_index(op.f("ix_llm_usage_ledger_request_id"), table_name="llm_usage_ledger")
    op.drop_index(op.f("ix_llm_usage_ledger_organization_id"), table_name="llm_usage_ledger")
    op.drop_table("llm_usage_ledger")


__all__ = ["upgrade", "downgrade"]
