"""PiiDsrRequest 租户隔离 Repository（P2.6-003）。"""
from __future__ import annotations

from app.models.pii_dsr import PiiDsrRequest
from app.security.tenant import TenantScopedRepository


class PiiDsrRepository(TenantScopedRepository):
    model = PiiDsrRequest

    def get_by_idempotency_key(self, idempotency_key: str) -> PiiDsrRequest | None:
        """按 (org, idempotency_key) 查重复提交（租户内唯一）。"""
        stmt = self._base_stmt().where(
            self.model.idempotency_key == idempotency_key
        )
        return self.session.execute(stmt).scalar_one_or_none()
