"""店铺 API（租户隔离演示）。

- GET /api/v1/stores        仅返回当前租户店铺（repository 强制按 organization_id 过滤）
- GET /api/v1/stores/{id}   不存在 -> 404；跨租户 -> 403（TenantAccessError）
统一认证：org 来自 Bearer JWT，不接受客户端传入的租户标识。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.store import Store
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.store_service import StoreService

router = APIRouter(prefix="/api/v1/stores", tags=["stores"])


def _value(enum_or_scalar):
    return enum_or_scalar.value if hasattr(enum_or_scalar, "value") else enum_or_scalar


def _serialize(store: Store) -> dict:
    # L2（P2.7-003）：MCP/前端默认**不返回内部租户主键 organization_id**（最小暴露）。
    # 租户已由服务端会话/JWT 确定，客户端无需也不应看到内部 organization_id；
    # 店铺 `id` 为该租户内的业务资源标识（后续工具以 store_id 幂等引用），保留。
    return {
        "id": store.id,
        "platform": _value(store.platform),
        "name": store.name,
        "external_store_id": store.external_store_id,
        "region": store.region,
        "status": _value(store.status),
    }


@router.get("")
def list_stores(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    stores = StoreService(db, ctx).list_stores()
    return {"items": [_serialize(s) for s in stores], "total": len(stores)}


@router.get("/{store_id}")
def get_store(
    store_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    store = StoreService(db, ctx).get_store(store_id)
    if store is None:
        raise HTTPException(status_code=404, detail="店铺不存在")
    return _serialize(store)
