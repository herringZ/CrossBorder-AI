"""P2.6-003 SEC-P2：PII 数据主体请求（导出/删除）受控 API。

端点（契约 §1.1）：
- POST /api/v1/pii/export-requests                  发起导出申请（创建 approval，pending）
- GET  /api/v1/pii/export-requests/{id}             查导出申请状态（脱敏）
- POST /api/v1/pii/export-requests/{id}/confirm     审批通过后二次确认并执行导出
- GET  /api/v1/pii/export-requests/{id}/download    重新鉴权下载（短时有效、一次性）
- POST /api/v1/pii/deletion-requests                发起删除申请（创建 approval，pending）
- GET  /api/v1/pii/deletion-requests/{id}           查删除申请状态（脱敏）
- POST /api/v1/pii/deletion-requests/{id}/confirm   审批通过后二次确认并执行删除

安全：org/role 仅来自服务端（SEC-1）；maker-checker；审计 fail-closed；PII 明文不外泄。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.pii_dsr_service import (
    DsrConflict,
    DsrError,
    DsrNotFound,
    DsrTokenInvalid,
    PiiDsrService,
)

router = APIRouter(prefix="/api/v1/pii", tags=["pii-dsr"])


class DsrCreateIn(BaseModel):
    store_id: int
    external_order_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, description="导出目的 / 删除原因（必填）")
    scope: dict | None = Field(default=None, description="明确的导出/删除数据范围")


class ConfirmIn(BaseModel):
    confirm_token: str = Field(min_length=1)


# ---- 统一错误映射（DSR 业务错误 -> HTTP） ----
def _handle_exc(exc: Exception):
    from fastapi import HTTPException

    if isinstance(exc, DsrNotFound):
        raise HTTPException(status_code=404, detail="资源不存在", )
    if isinstance(exc, DsrConflict):
        raise HTTPException(status_code=409, detail=str(exc) or "状态冲突")
    if isinstance(exc, DsrTokenInvalid):
        raise HTTPException(status_code=403, detail=str(exc) or "令牌无效")
    if isinstance(exc, DsrError):
        raise HTTPException(status_code=400, detail=str(exc) or "请求无效")
    raise exc


# ---- 导出 ----
@router.post("/export-requests", status_code=201)
def create_export_request(
    body: DsrCreateIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = PiiDsrService(db, ctx)
    try:
        req, confirm_token = svc.create_export_request(
            store_id=body.store_id,
            external_order_id=body.external_order_id,
            reason=body.reason,
            scope=body.scope,
            idempotency_key=idempotency_key,
        )
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    data = svc.serialize(req)
    # confirm_token 明文仅在此首次响应返回一次；后续不可再取
    data["confirm_token"] = confirm_token
    return data


@router.get("/export-requests/{dsr_id}")
def get_export_request(
    dsr_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = PiiDsrService(db, ctx)
    try:
        req = svc.get(dsr_id)
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    return svc.serialize(req)


@router.post("/export-requests/{dsr_id}/confirm")
def confirm_export_request(
    dsr_id: int,
    body: ConfirmIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = PiiDsrService(db, ctx)
    try:
        req, download_token = svc.confirm(dsr_id, confirm_token=body.confirm_token)
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    data = svc.serialize(req)
    # 成功执行后才签发一次性 download token（明文仅返回一次）
    data["download_token"] = download_token
    data["download_url"] = (
        f"/api/v1/pii/export-requests/{dsr_id}/download?token={download_token}"
        if download_token
        else None
    )
    return data


@router.get("/export-requests/{dsr_id}/download")
def download_export_request(
    dsr_id: int,
    token: str | None = Query(default=None, description="一次性下载令牌"),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    from fastapi.responses import JSONResponse

    svc = PiiDsrService(db, ctx)
    try:
        data = svc.download(dsr_id, download_token=token)
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    return JSONResponse(content=data)


# ---- 删除 ----
@router.post("/deletion-requests", status_code=201)
def create_deletion_request(
    body: DsrCreateIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = PiiDsrService(db, ctx)
    try:
        req, confirm_token = svc.create_deletion_request(
            store_id=body.store_id,
            external_order_id=body.external_order_id,
            reason=body.reason,
            scope=body.scope,
            idempotency_key=idempotency_key,
        )
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    data = svc.serialize(req)
    data["confirm_token"] = confirm_token
    return data


@router.get("/deletion-requests/{dsr_id}")
def get_deletion_request(
    dsr_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = PiiDsrService(db, ctx)
    try:
        req = svc.get(dsr_id)
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    return svc.serialize(req)


@router.post("/deletion-requests/{dsr_id}/confirm")
def confirm_deletion_request(
    dsr_id: int,
    body: ConfirmIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = PiiDsrService(db, ctx)
    try:
        req, _ = svc.confirm(dsr_id, confirm_token=body.confirm_token)
    except Exception as exc:  # noqa: BLE001
        _handle_exc(exc)
    return svc.serialize(req)
