"""P2.8-03 同步 REST API：配置 / 任务（手动/定时）/ 读取本地镜像数据。

端点：
- 配置（复用既有 sync_configs）
  - GET   /api/v1/sync/configs                    列出本租户同步配置
  - POST  /api/v1/sync/configs                    新增/更新（store+resource 幂等 upsert）
  - PATCH /api/v1/sync/configs/{id}               调整间隔 / 范围
  - POST  /api/v1/sync/configs/{id}/run           立即执行一次（手动）
  - POST  /api/v1/sync/configs/{id}/pause         暂停定时同步
  - POST  /api/v1/sync/configs/{id}/resume        恢复定时同步
- 任务
  - POST  /api/v1/sync/jobs                       服务端创建同步任务（org/store/platform/sync_type 绑定 + 去重）
  - GET   /api/v1/sync/jobs                       任务列表（可 store_id 过滤）
  - GET   /api/v1/sync/jobs/{id}                  任务详情（进度/结果/错误/时间）
  - POST  /api/v1/sync/jobs/{id}/run              执行（手动，同步执行）
  - POST  /api/v1/sync/jobs/{id}/cancel           取消（终态）
- 读取本地镜像（只读）
  - GET   /api/v1/sync/stores/{store_id}/synced/{resource}   商品/订单/库存本地镜像数据

安全：
- 所有数据经服务端租户上下文（org 仅服务端解析，SEC-1 实时校验）；跨租户 403 / 不存在 404。
- 任务创建由服务端绑定 org/store/platform/sync_type；Worker 侧再次复验（见 SyncService.run_job）。
- 写/触发端点要求角色 owner/admin/operator；读取端点任何有效成员均可。
- 真实 Shopee 联调 = NOT VERIFIED（Mock 可跑通端到端落库/幂等/隔离）。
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
from app.security.tenant import TenantContext, TenantAccessError
from app.services.sync_service import (
    SyncConfigNotFound,
    SyncError,
    SyncInvalidResource,
    SyncJobNotFound,
    SyncService,
    serialize_config,
    serialize_job,
)
from app.services.sync_state import SyncJobStateError

router = APIRouter(prefix="/api/v1/sync", tags=["sync"])

_WRITE_ROLES = {"owner", "admin", "operator"}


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


class JobCreateIn(BaseModel):
    store_id: int
    resources: list[str] | None = None
    resource: str | None = None
    job_type: str = "incremental"
    scope: dict | None = None
    run_immediately: bool = False


def _require_operator(ctx: TenantContext) -> None:
    if ctx.role not in _WRITE_ROLES:
        raise TenantAccessError(f"需要角色 {sorted(_WRITE_ROLES)}，当前角色 {ctx.role}")


def _map(exc: Exception) -> None:
    if isinstance(exc, SyncJobNotFound):
        raise HTTPException(status_code=404, detail="同步任务不存在")
    if isinstance(exc, SyncConfigNotFound):
        raise HTTPException(status_code=404, detail="同步配置或店铺不存在")
    if isinstance(exc, SyncInvalidResource):
        raise HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, SyncJobStateError):
        raise HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, SyncError):
        raise HTTPException(status_code=409, detail=str(exc))
    raise exc


def _svc(ctx: TenantContext, db: Session, client: ShopeeClient, registry: CapabilityRegistry) -> SyncService:
    return SyncService(db, ctx, client=client, registry=registry)


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
@router.get("/configs")
def list_configs(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    return {"items": [serialize_config(c) for c in _svc(ctx, db, client, registry).list_configs()]}


@router.post("/configs", status_code=201)
def upsert_config(
    body: ConfigIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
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
    _require_operator(ctx)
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
def run_config_now(
    config_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
    svc = _svc(ctx, db, client, registry)
    try:
        return svc.run_config_now(config_id)
    except Exception as exc:  # noqa: BLE001
        _map(exc)


@router.post("/configs/{config_id}/pause")
def pause_config(
    config_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
    svc = _svc(ctx, db, client, registry)
    try:
        return serialize_config(svc.set_config_enabled(config_id, False))
    except Exception as exc:  # noqa: BLE001
        _map(exc)


@router.post("/configs/{config_id}/resume")
def resume_config(
    config_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
    svc = _svc(ctx, db, client, registry)
    try:
        return serialize_config(svc.set_config_enabled(config_id, True))
    except Exception as exc:  # noqa: BLE001
        _map(exc)


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------
@router.post("/jobs", status_code=201)
def create_jobs(
    body: JobCreateIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
    resources = list(body.resources or [])
    if body.resource:
        resources.append(body.resource)
    if not resources:
        raise HTTPException(status_code=422, detail="resources 不能为空")
    svc = _svc(ctx, db, client, registry)
    try:
        created = svc.create_jobs(
            body.store_id, resources, job_type=body.job_type,
            scope=body.scope, requested_by_user_id=ctx.user_id,
        )
    except Exception as exc:  # noqa: BLE001
        _map(exc)
    items = []
    for job, dedup in created:
        if body.run_immediately:
            try:
                result = svc.run_job(job.id)
            except Exception as exc:  # noqa: BLE001
                _map(exc)
            result["deduplicated"] = dedup
            items.append(result)
        else:
            data = serialize_job(job)
            data["deduplicated"] = dedup
            items.append(data)
    return {"items": items}


@router.get("/jobs")
def list_jobs(
    limit: int = 50,
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    return {"items": [serialize_job(j) for j in svc.list_jobs(limit, store_id=store_id)]}


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    try:
        real_id = svc.resolve_job_id(job_id)
        return serialize_job(svc.get_job(real_id))
    except Exception as exc:  # noqa: BLE001
        _map(exc)


@router.post("/jobs/{job_id}/run")
def run_job(
    job_id: str,
    resume: bool = False,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
    svc = _svc(ctx, db, client, registry)
    try:
        real_id = svc.resolve_job_id(job_id)
        return svc.run_job(real_id, resume=resume)
    except Exception as exc:  # noqa: BLE001
        _map(exc)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    _require_operator(ctx)
    svc = _svc(ctx, db, client, registry)
    try:
        real_id = svc.resolve_job_id(job_id)
        return serialize_job(svc.cancel_job(real_id))
    except Exception as exc:  # noqa: BLE001
        _map(exc)


# ---------------------------------------------------------------------------
# 读取本地镜像数据（只读）
# ---------------------------------------------------------------------------
@router.get("/stores/{store_id}/synced/{resource}")
def list_synced(
    store_id: int,
    resource: str,
    limit: int = 100,
    offset: int = 0,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> dict:
    svc = _svc(ctx, db, client, registry)
    try:
        items = svc.list_synced(store_id, resource, limit=limit, offset=offset)
    except Exception as exc:  # noqa: BLE001
        _map(exc)
    return {"items": items}
