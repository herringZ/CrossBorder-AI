"""审批 API（最小框架）。

- GET  /api/v1/approvals                 列当前租户审批单
- POST /api/v1/approvals                 创建审批单（pending）
- GET  /api/v1/approvals/{id}            查看（404 / 跨租户 403）
- POST /api/v1/approvals/{id}/approve    审批通过（需 owner/admin）
- POST /api/v1/approvals/{id}/reject     驳回（需 owner/admin）
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.approval import ApprovalRequest
from app.security.deps import get_tenant_context, require_role
from app.security.tenant import TenantContext
from app.services.approval_service import ApprovalService

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


class ApprovalCreateIn(BaseModel):
    action: str = Field(min_length=1, max_length=64)
    object_type: str | None = Field(default=None, max_length=64)
    object_id: str | None = Field(default=None, max_length=64)
    payload: dict | None = None
    expires_at: datetime | None = None


class DecisionIn(BaseModel):
    reason: str | None = None


def _value(v):
    return v.value if hasattr(v, "value") else v


def _serialize(req: ApprovalRequest) -> dict:
    return {
        "id": req.id,
        "organization_id": req.organization_id,
        "action": req.action,
        "object_type": req.object_type,
        "object_id": req.object_id,
        "status": _value(req.status),
        "requested_by_user_id": req.requested_by_user_id,
        "decided_by_user_id": req.decided_by_user_id,
        "requested_at": req.requested_at.isoformat() if req.requested_at else None,
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
        "reason": req.reason,
    }


@router.get("")
def list_approvals(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    items = ApprovalService(db, ctx).list_requests()
    return {"items": [_serialize(r) for r in items], "total": len(items)}


@router.post("", status_code=201)
def create_approval(
    body: ApprovalCreateIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    req = ApprovalService(db, ctx).create(
        body.action,
        object_type=body.object_type,
        object_id=body.object_id,
        payload=body.payload,
        expires_at=body.expires_at,
    )
    db.commit()
    return _serialize(req)


@router.get("/{request_id}")
def get_approval(
    request_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    req = ApprovalService(db, ctx).get(request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="审批单不存在")
    return _serialize(req)


@router.post("/{request_id}/approve")
def approve(
    request_id: int,
    body: DecisionIn,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    service = ApprovalService(db, ctx)
    if service.get(request_id) is None:
        raise HTTPException(status_code=404, detail="审批单不存在")
    req = service.approve(request_id, decided_by_user_id=ctx.user_id, reason=body.reason)
    db.commit()
    return _serialize(req)


@router.post("/{request_id}/reject")
def reject(
    request_id: int,
    body: DecisionIn,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    service = ApprovalService(db, ctx)
    if service.get(request_id) is None:
        raise HTTPException(status_code=404, detail="审批单不存在")
    req = service.reject(request_id, decided_by_user_id=ctx.user_id, reason=body.reason)
    db.commit()
    return _serialize(req)
