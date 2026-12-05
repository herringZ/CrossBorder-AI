"""阶段 0 基线迁移（空迁移）。

目的：验证 Alembic 迁移链可执行（`alembic upgrade head` / `downgrade base`）。
业务表结构在 T006 核心领域模型任务中新增独立 revision，不在此处引入。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op  # noqa: F401
import sqlalchemy as sa  # noqa: F401

# revision identifiers, used by Alembic.
revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 基线迁移：无 schema 变更，仅落地 alembic_version 表。
    pass


def downgrade() -> None:
    pass
