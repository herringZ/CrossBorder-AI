"""sync engine hardening + data quality (P2.9-05/06)

P2.9 同步引擎加固与数据质量增量迁移（仅 **加列**，不改既有主键/唯一键，向后兼容）：

- sync_jobs 增列：
  - ``job_ref``      对外不透明引用（`sj_<32hex>`，唯一索引；最小暴露口径配套）。
  - ``request_id``   请求追踪 id（日志/响应关联）。
  - ``heartbeat_at`` 执行心跳（长任务存活观测，配合锁 TTL / 超时回收）。
  - ``last_error_code`` 结构化错误码（可统计，与人读 error_message 分离）。
  - ``checkpoint``   断点续传检查点（JSON：offset/cursor/pages_done/windows_done）。
  - ``reconciliation`` 任务级对账快照（JSON：平台返回/新增/更新/未变/失败/本地）。

Revision ID: 0013_sync_engine_hardening
Revises: 0012_sync_reliability
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0013_sync_engine_hardening"
down_revision: str | None = "0012_sync_reliability"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("sync_jobs") as batch:
        batch.add_column(sa.Column("job_ref", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("request_id", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("heartbeat_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("last_error_code", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("checkpoint", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("reconciliation", sa.JSON(), nullable=True))
    op.create_index(
        op.f("ix_sync_jobs_job_ref"), "sync_jobs", ["job_ref"], unique=True
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_sync_jobs_job_ref"), table_name="sync_jobs")
    with op.batch_alter_table("sync_jobs") as batch:
        batch.drop_column("reconciliation")
        batch.drop_column("checkpoint")
        batch.drop_column("last_error_code")
        batch.drop_column("heartbeat_at")
        batch.drop_column("request_id")
        batch.drop_column("job_ref")
