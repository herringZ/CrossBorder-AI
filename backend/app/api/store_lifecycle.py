"""店铺生命周期 API（P2.6-002-06）。

- POST /api/v1/stores/{store_id}/unbind          解绑（撤销/清空凭证、店铺 UNAUTHORIZED、审计）
- POST /api/v1/stores/{store_id}/reauth          重授权（进入 AUTHORIZING，返回授权发起）
- GET  /api/v1/stores/{store_id}/authorization   授权状态查询
POST 支持 Idempotency-Key。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.idempotency import IdempotencyStore, get_idempotency_store
from app.services.store_authorization_service import (
    InvalidAuthorizationTransition,
    StoreNotFoundError,
)
from app.services.store_lifecycle_service import StoreLifecycleService

router = APIRouter(prefix="/api/v1/stores", tags=["store-lifecycle"])

_IDEM_TTL = 86400


def _idem_key(prefix: str, org_id: int, key: str | None) -> str | None:
    return f"idem:{org_id}:{prefix}:{key}" if key else None


@router.post("/{store_id}/unbind")
def unbind_store(
    store_id: int,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    idem: IdempotencyStore = Depends(get_idempotency_store),
) -> dict:
    key = _idem_key("unbind", ctx.organization_id, idempotency_key)
    if key:
        cached = idem.get(key)
        if cached is not None:
            return cached
    try:
        result = StoreLifecycleService(db, ctx).unbind(store_id)
        db.commit()
    except StoreNotFoundError:
        raise HTTPException(status_code=404, detail="店铺不存在")
    except InvalidAuthorizationTransition:
        raise HTTPException(status_code=409, detail="店铺状态不允许解绑")
    if key:
        idem.set(key, result, _IDEM_TTL)
    return result


@router.post("/{store_id}/reauth")
def reauth_store(
    store_id: int,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    idem: IdempotencyStore = Depends(get_idempotency_store),
) -> dict:
    key = _idem_key("reauth", ctx.organization_id, idempotency_key)
    if key:
        cached = idem.get(key)
        if cached is not None:
            return cached
    try:
        result = StoreLifecycleService(db, ctx).reauthorize(store_id)
        db.commit()
    except StoreNotFoundError:
        raise HTTPException(status_code=404, detail="店铺不存在")
    except InvalidAuthorizationTransition:
        raise HTTPException(status_code=409, detail="店铺状态不允许重授权")
    if key:
        idem.set(key, result, _IDEM_TTL)
    return result


@router.get("/{store_id}/authorization")
def get_store_authorization(
    store_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = StoreLifecycleService(db, ctx).get_authorization(store_id)
    except StoreNotFoundError:
        raise HTTPException(status_code=404, detail="店铺不存在")
    # P2.13：附加"店铺授权全貌"（应用凭证掩码 + 本店凭证掩码 + 可用性），保持既有字段不变。
    try:
        from app.services.store_access_service import StoreAccessService

        extra = StoreAccessService(db, ctx).resolve(store_id)
        if extra:
            result = {
                **result,
                "auth_method": extra["store"]["auth_method"],
                "token_status": extra["store"]["token_status"],
                "token_expires_at": extra["store"]["token_expires_at"],
                "app_credential": extra["app_credential"],
                "accounts": extra["accounts"],
                "credentials": extra["credentials"],
                "usable": extra["usable"],
            }
    except Exception:  # noqa: BLE001 - 增强信息失败不影响既有授权状态查询
        pass
    return result
