"""Store 业务服务（Web 与 MCP 共用 Service 层）。

所有查询经 TenantScopedRepository，强制按 organization_id 过滤/校验。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.store import Store
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext


class StoreService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.repo = StoreRepository(session, context)

    def list_stores(self) -> list[Store]:
        """仅返回当前租户的店铺。"""
        return self.repo.list()

    def get_store(self, store_id: int) -> Store | None:
        """按 ID 取店铺：不存在 -> None(404)；跨租户 -> TenantAccessError(403)。"""
        return self.repo.get(store_id)
