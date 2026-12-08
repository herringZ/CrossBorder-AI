"""店铺 API（租户隔离演示）。

- GET /api/v1/stores        仅返回当前租户店铺（repository 强制按 organization_id 过滤）
- GET /api/v1/stores/{id}   不存在 -> 404；跨租户 -> 403（TenantAccessError）
统一认证：org 来自 Bearer JWT，不接受客户端传入的租户标识。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.enums import ShopType
from app.models.store import Store
from app.security.deps import get_tenant_context, require_role
from app.security.tenant import TenantContext
from app.services.store_onboarding_service import (
    StoreOnboardingError,
    StoreOnboardingService,
)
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


class StoreCreateIn(BaseModel):
    """新增店铺：平台下拉 + 授权方式(access_token/api_key) + 授权凭证（加密入库）。"""

    model_config = ConfigDict(extra="forbid")

    platform: str = "shopee"
    name: str
    external_store_id: str
    region: str | None = None
    shop_type: str = "unknown"
    credential_type: str = "access_token"  # access_token | api_key
    credential: str
    refresh_token: str | None = None
    scopes: str | None = None


@router.post("", status_code=201)
def create_store(
    body: StoreCreateIn,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    """新增真实店铺：按平台适配校验/封装，建店铺+账号+加密凭证（按店铺隔离）。"""
    try:
        shop_type = ShopType(str(body.shop_type).strip().lower())
    except ValueError:
        shop_type = ShopType.UNKNOWN
    try:
        return StoreOnboardingService(db, ctx).onboard(
            platform=body.platform,
            name=body.name,
            external_store_id=body.external_store_id,
            region=body.region,
            shop_type=shop_type,
            credential_type=body.credential_type,
            credential=body.credential,
            refresh_token=body.refresh_token,
            scopes=body.scopes,
        )
    except StoreOnboardingError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
