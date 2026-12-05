"""ApprovalRequest 租户隔离 Repository。"""
from __future__ import annotations

from app.models.approval import ApprovalRequest
from app.security.tenant import TenantScopedRepository


class ApprovalRepository(TenantScopedRepository):
    model = ApprovalRequest
