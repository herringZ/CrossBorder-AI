"""Store 租户隔离 Repository。"""
from __future__ import annotations

from app.models.store import Store
from app.security.tenant import TenantScopedRepository


class StoreRepository(TenantScopedRepository):
    model = Store
