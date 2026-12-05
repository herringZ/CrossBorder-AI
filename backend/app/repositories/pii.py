"""OrderBuyerPII 租户隔离 Repository。"""
from __future__ import annotations

from app.models.pii import OrderBuyerPII
from app.security.tenant import TenantScopedRepository


class PiiRepository(TenantScopedRepository):
    model = OrderBuyerPII

    def get_by_order(self, store_id: int, external_order_id: str) -> OrderBuyerPII | None:
        stmt = self._base_stmt().where(
            self.model.store_id == store_id,
            self.model.external_order_id == external_order_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()
