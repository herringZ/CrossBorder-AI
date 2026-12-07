"""P2.6-SYNC：定时同步配置 + 同步记录的只读/配置 API。

- GET   /api/v1/sync/configs            列出本租户同步配置
- POST  /api/v1/sync/configs            新增/更新（按 store+resource 幂等 upsert）
- PATCH /api/v1/sync/configs/{id}       启停 / 间隔 / 范围
- POST  /api/v1/sync/configs/{id}/run   立即执行一次（Mock）
- GET   /api/v1/sync/jobs               同步执行记录

所有数据经服务端租户上下文（org 仅服务端解析）与能力门控；真实 Shopee = NOT VERIFIED。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.api.biz_deps import get_capability_registry, get_shopee_client
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.sync_service import (
    SyncConfigNotFound,
    SyncError,
    SyncInvalidResource,
    SyncService,
    serialize_config,
    serialize_job,
)

router = APIRouter(prefix="/api/v1/sync", tags=["sync"])


class ConfigIn(BaseModel):
    store_id: int
    resource: str
    enabled: bool = True
    interval_minutes: int = Field(default=60, ge=1, le=1440)
    scope: dict | None = None
    job_type: str = "incremental"


class ConfigPatch(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    scope: dict | None = None


def _map(exc: Exception) -> None:
    if isinstance(exc, SyncConfigNotFound):
        raise HTTPException(status_code=404, detail="同步配置或店铺不存在")
    if isinstance(exc, SyncInvalidResource):
        raise HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, SyncError):
        raise HTTPException(status_code=500, detail=str(exc))
    raise exc


def _svc(ctx: TenantContext, db: Session, client: ShopeeClient, registry: CapabilityRegistry) -> SyncService:
    return SyncService(db, ctx, client=client, registry=registry)


@router.get("/configs")
def list_configs(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    return {"items": [serialize_config(c) for c in svc.list_configs()]}


@router.post("/configs", status_code=201)
def upsert_config(
    body: ConfigIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    try:
        cfg = svc.upsert_config(
            body.store_id, body.resource, enabled=body.enabled,
            interval_minutes=body.interval_minutes, scope=body.scope, job_type=body.job_type,
        )
    except Exception as exc:  # noqa: BLE001
        _map(exc)
    return serialize_config(cfg)


@router.patch("/configs/{config_id}")
def update_config(
    config_id: int,
    body: ConfigPatch,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    try:
        cfg = svc.update_config(
            config_id, enabled=body.enabled,
            interval_minutes=body.interval_minutes, scope=body.scope,
        )
    except Exception as exc:  # noqa: BLE001
        _map(exc)
    return serialize_config(cfg)


@router.post("/configs/{config_id}/run")
def run_now(
    config_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    try:
        return svc.run_now(config_id)
    except Exception as exc:  # noqa: BLE001
        _map(exc)


@router.get("/jobs")
def list_jobs(
    limit: int = 50,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    return {"items": [serialize_job(j) for j in svc.list_jobs(limit)]}
