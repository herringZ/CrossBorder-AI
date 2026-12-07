"""pii dsr requests (P2.6-003 SEC-P2)

创建 PII 数据主体请求（导出/删除）表 pii_dsr_requests：
- 租户隔离（organization_id），关联 stores 与 approval_requests（maker-checker）。
- 仅存一次性 token 的 hash（confirm/download），不存明文。
- 导出文件短时有效（download_expires_at），结果摘要无 PII 明文。
- 唯一 (organization_id, idempotency_key) 保证幂等。

迁移账号与运行账号分离（AUD-1）：本迁移应由「迁移账号（DDL 权限）」执行；
应用运行账号仅有 DML 权限（对 audit_logs 仅 SELECT/INSERT，见 scripts/db/ 说明）。

Revision ID: 0007_pii_dsr_requests
Revises: 0006_store_shop_type
Create Date: 2026-12-07 20:10:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007_pii_dsr_requests'
down_revision: str | None = '0006_store_shop_type'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'pii_dsr_requests',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
        sa.Column('organization_id', sa.BigInteger(), nullable=False),
        sa.Column('store_id', sa.BigInteger(), nullable=False),
        sa.Column('external_order_id', sa.String(length=128), nullable=False),
        sa.Column('action', sa.Enum('export', 'delete', name='dsraction', native_enum=False, length=32), nullable=False),
        sa.Column('status', sa.Enum('pending', 'approved', 'executing', 'completed', 'failed', 'expired', 'cancelled', name='dsrstatus', native_enum=False, length=32), server_default='pending', nullable=False),
        sa.Column('approval_id', sa.BigInteger(), nullable=True),
        sa.Column('requested_by_user_id', sa.BigInteger(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('scope', sa.JSON(), nullable=True),
        sa.Column('idempotency_key', sa.String(length=128), nullable=True),
        sa.Column('confirm_token_hash', sa.String(length=128), nullable=True),
        sa.Column('download_token_hash', sa.String(length=128), nullable=True),
        sa.Column('download_expires_at', sa.DateTime(), nullable=True),
        sa.Column('result', sa.JSON(), nullable=True),
        sa.Column('requested_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_pii_dsr_requests_organization_id_organizations'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name=op.f('fk_pii_dsr_requests_store_id_stores'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['approval_id'], ['approval_requests.id'], name=op.f('fk_pii_dsr_requests_approval_id_approval_requests'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_pii_dsr_requests')),
        sa.UniqueConstraint('organization_id', 'idempotency_key', name='uq_pii_dsr_requests_org_idempotency'),
    )
    op.create_index(op.f('ix_pii_dsr_requests_organization_id'), 'pii_dsr_requests', ['organization_id'], unique=False)
    op.create_index(op.f('ix_pii_dsr_requests_store_id'), 'pii_dsr_requests', ['store_id'], unique=False)
    op.create_index(op.f('ix_pii_dsr_requests_external_order_id'), 'pii_dsr_requests', ['external_order_id'], unique=False)
    op.create_index(op.f('ix_pii_dsr_requests_status'), 'pii_dsr_requests', ['status'], unique=False)
    op.create_index(op.f('ix_pii_dsr_requests_approval_id'), 'pii_dsr_requests', ['approval_id'], unique=False)
    op.create_index('ix_pii_dsr_requests_org_status', 'pii_dsr_requests', ['organization_id', 'status'], unique=False)
    op.create_index('ix_pii_dsr_requests_org_action', 'pii_dsr_requests', ['organization_id', 'action'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_pii_dsr_requests_org_action', table_name='pii_dsr_requests')
    op.drop_index('ix_pii_dsr_requests_org_status', table_name='pii_dsr_requests')
    op.drop_index(op.f('ix_pii_dsr_requests_approval_id'), table_name='pii_dsr_requests')
    op.drop_index(op.f('ix_pii_dsr_requests_status'), table_name='pii_dsr_requests')
    op.drop_index(op.f('ix_pii_dsr_requests_external_order_id'), table_name='pii_dsr_requests')
    op.drop_index(op.f('ix_pii_dsr_requests_store_id'), table_name='pii_dsr_requests')
    op.drop_index(op.f('ix_pii_dsr_requests_organization_id'), table_name='pii_dsr_requests')
    op.drop_table('pii_dsr_requests')
