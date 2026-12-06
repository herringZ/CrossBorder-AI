"""PlatformCredential 租户隔离 Repository。"""
from __future__ import annotations

from app.models.enums import CredentialType
from app.models.platform import PlatformCredential
from app.security.tenant import TenantScopedRepository


class PlatformCredentialRepository(TenantScopedRepository):
    model = PlatformCredential

    def get_by_account_type(
        self, account_id: int, credential_type: CredentialType
    ) -> PlatformCredential | None:
        stmt = self._base_stmt().where(
            self.model.platform_account_id == account_id,
            self.model.credential_type == credential_type,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_for_account(self, account_id: int) -> list[PlatformCredential]:
        stmt = self._base_stmt().where(self.model.platform_account_id == account_id)
        return list(self.session.execute(stmt).scalars().all())
