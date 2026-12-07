"""店铺授权状态机服务（P2.6-002-03）。

状态机：UNAUTHORIZED → AUTHORIZING → AUTHORIZED → EXPIRED / REVOKED；
EXPIRED/REVOKED 可重新授权（→ AUTHORIZING）；解绑（unbind）→ UNAUTHORIZED。
- DTO 只返回状态/店铺类型/是否有 merchant_id，不返回敏感值。
- 租户隔离：StoreRepository（TenantScopedRepository）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.enums import ShopType, StoreStatus
from app.models.store import Store
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext


class StoreAuthorizationError(Exception):
    pass


class StoreNotFoundError(StoreAuthorizationError):
    pass


class InvalidAuthorizationTransition(StoreAuthorizationError):
    pass


def _value(v) -> str:
    return v.value if hasattr(v, "value") else str(v)


_ALLOWED: dict[StoreStatus, set[StoreStatus]] = {
    StoreStatus.UNAUTHORIZED: {StoreStatus.AUTHORIZING},
    StoreStatus.INACTIVE: {StoreStatus.AUTHORIZING, StoreStatus.UNAUTHORIZED},
    StoreStatus.ACTIVE: {StoreStatus.AUTHORIZING, StoreStatus.UNAUTHORIZED},  # 兼容旧状态
    StoreStatus.AUTHORIZING: {StoreStatus.AUTHORIZED, StoreStatus.UNAUTHORIZED},
    StoreStatus.AUTHORIZED: {StoreStatus.AUTHORIZING, StoreStatus.EXPIRED, StoreStatus.REVOKED, StoreStatus.UNAUTHORIZED},
    StoreStatus.EXPIRED: {StoreStatus.AUTHORIZING, StoreStatus.UNAUTHORIZED},
    StoreStatus.REVOKED: {StoreStatus.AUTHORIZING, StoreStatus.UNAUTHORIZED},
}


@dataclass(frozen=True)
class StoreAuthorizationDTO:
    store_id: int
    status: str
    shop_type: str
    has_merchant_id: bool
    updated_at: datetime | None

    def as_dict(self) -> dict:
        return {
            "store_id": self.store_id,
            "status": self.status,
            "shop_type": self.shop_type,
            "has_merchant_id": self.has_merchant_id,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class StoreAuthorizationService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.repo = StoreRepository(session, context)

    def _store(self, store_id: int) -> Store:
        store = self.repo.get(store_id)  # 跨租户 -> TenantAccessError
        if store is None:
            raise StoreNotFoundError("店铺不存在")
        return store

    def _to_dto(self, store: Store) -> StoreAuthorizationDTO:
        return StoreAuthorizationDTO(
            store_id=store.id,
            status=_value(store.status),
            shop_type=_value(store.shop_type),
            has_merchant_id=bool(store.merchant_id),
            updated_at=store.updated_at,
        )

    def _transition(self, store: Store, new_status: StoreStatus) -> Store:
        current = store.status if isinstance(store.status, StoreStatus) else StoreStatus(_value(store.status))
        if new_status not in _ALLOWED.get(current, set()):
            raise InvalidAuthorizationTransition(
                f"非法的授权状态流转: {current.value} -> {new_status.value}"
            )
        store.status = new_status
        self.session.flush()
        return store

    # --- public ---
    def get_status(self, store_id: int) -> StoreAuthorizationDTO:
        return self._to_dto(self._store(store_id))

    def begin_authorization(self, store_id: int) -> StoreAuthorizationDTO:
        store = self._store(store_id)
        return self._to_dto(self._transition(store, StoreStatus.AUTHORIZING))

    def mark_authorized(
        self,
        store_id: int,
        *,
        merchant_id: str | None = None,
        shop_type: ShopType | None = None,
    ) -> StoreAuthorizationDTO:
        store = self._store(store_id)
        self._transition(store, StoreStatus.AUTHORIZED)
        if merchant_id is not None:
            store.merchant_id = merchant_id
        if shop_type is not None:
            store.shop_type = shop_type
        self.session.flush()
        return self._to_dto(store)

    def mark_expired(self, store_id: int) -> StoreAuthorizationDTO:
        store = self._store(store_id)
        return self._to_dto(self._transition(store, StoreStatus.EXPIRED))

    def revoke(self, store_id: int) -> StoreAuthorizationDTO:
        store = self._store(store_id)
        return self._to_dto(self._transition(store, StoreStatus.REVOKED))

    def unbind(self, store_id: int) -> StoreAuthorizationDTO:
        """解绑：店铺授权置 UNAUTHORIZED（具体凭证 revoke 由调用方/后续处理）。"""
        store = self._store(store_id)
        return self._to_dto(self._transition(store, StoreStatus.UNAUTHORIZED))

    def reauthorize(self, store_id: int) -> StoreAuthorizationDTO:
        return self.begin_authorization(store_id)
