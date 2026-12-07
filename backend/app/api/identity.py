"""P2.7-001 多租户身份 API（冻结契约 v1：docs/P2.7_IDENTITY.md §9）。

端点（前缀 /api/v1/identity）：
- E1 POST /identity/devices/pairing-codes   生成一次性配对码（用户 JWT）
- E2 POST /identity/devices/pair            用配对码换设备凭证（无认证，body 带码）
- E3 POST /identity/mcp/token               设备凭证换短期用户 JWT（Device 认证）
- E4 GET  /identity/orgs                    列出当前用户的有效组织（用户 JWT）
- E5 POST /identity/orgs/{org_ref}/switch   切换活动组织（用户 JWT 或设备凭证）
- E6 GET  /identity/devices                  列出自己的设备（用户 JWT，无 secret）
- E7 POST /identity/devices/{device_ref}/rotate  轮换设备凭证（用户 JWT）
- E8 DELETE /identity/devices/{device_ref}  撤销设备（用户 JWT，即时生效）
- E9 GET  /identity/me                      当前主体与活动组织（用户 JWT 或设备凭证）

安全：org 以服务端 SEC-1 为准；响应**不含内部主键**（只回 org_ref/user_ref/device_ref）；
配对码/设备 secret 明文仅创建时返回一次；越权/跨租户/未认证一律拒绝。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.security.identity_deps import (
    require_device_subject,
    require_identity_subject,
    require_user_subject,
)
from app.services.identity_service import IdentityService, IdentitySubject

router = APIRouter(prefix="/api/v1/identity", tags=["identity"])


# --------------------------- 请求体 ---------------------------
class PairingCodeCreateIn(BaseModel):
    device_name_hint: str | None = Field(default=None, max_length=120)
    ttl_seconds: int | None = Field(default=None, ge=1, le=3600)


class PairIn(BaseModel):
    pairing_code: str = Field(min_length=1, max_length=64)
    device_name: str | None = Field(default=None, max_length=120)
    platform: str = Field(default="dsh", max_length=32)
    device_fingerprint: str | None = Field(default=None, max_length=256)


class McpTokenIn(BaseModel):
    org_ref: str | None = Field(default=None, max_length=120)


# --------------------------- 工具 ---------------------------
def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _orgs_for(user_id: int, current_org_id: int | None, service: IdentityService) -> tuple[dict | None, list[dict]]:
    """返回 (active_org_brief, orgs[{org_ref,name,role,status}])。"""
    raw = service.list_orgs(user_id=user_id, current_org_id=current_org_id)
    active = None
    orgs = []
    for item in raw:
        orgs.append(
            {
                "org_ref": item["org_ref"],
                "name": item["name"],
                "role": item["role"],
                "status": item["status"],
            }
        )
        if item.get("is_active"):
            active = {
                "org_ref": item["org_ref"],
                "name": item["name"],
                "role": item["role"],
            }
    return active, orgs


# --------------------------- E1 生成配对码 ---------------------------
@router.post("/devices/pairing-codes", status_code=201)
def create_pairing_code(
    body: PairingCodeCreateIn,
    request: Request,
    subject: IdentitySubject = Depends(require_user_subject),
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    code, row, code_ref = service.create_pairing_code(
        user_id=subject.user_id,
        device_name_hint=body.device_name_hint,
        ttl_seconds=body.ttl_seconds,
        client_ip=_client_ip(request),
    )
    return {
        "pairing_code": code,
        "code_ref": code_ref,
        "expires_at": row.expires_at.isoformat(),
        "max_attempts": row.max_attempts,
        "instructions": "在 DSH 应用内输入此配对码完成绑定，5 分钟内有效。",
    }


# --------------------------- E2 兑换设备凭证 ---------------------------
@router.post("/devices/pair", status_code=201)
def pair_device(
    body: PairIn,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    device, secret, user = service.pair_device(
        pairing_code=body.pairing_code,
        device_name=body.device_name,
        platform=body.platform,
        device_fingerprint=body.device_fingerprint,
        client_ip=_client_ip(request),
    )
    active_org, orgs = _orgs_for(int(device.user_id), device.organization_id, service)
    return {
        "device_ref": device.device_ref,
        "device_credential": secret,
        "credential_type": "device",
        "credential_version": device.credential_version,
        "expires_at": device.expires_at.isoformat() if device.expires_at else None,
        "user": {"user_ref": _user_ref(user), "email": user.email if user else None},
        "active_org": active_org,
        "orgs": orgs,
    }


def _user_ref(user) -> str | None:  # noqa: ANN001
    from app.security.identity_tokens import user_ref_from_id

    return user_ref_from_id(user.id) if user is not None else None


# --------------------------- E3 设备凭证换用户 JWT ---------------------------
@router.post("/mcp/token")
def issue_mcp_token(
    request: Request,
    body: McpTokenIn | None = None,
    device=Depends(require_device_subject),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    service = IdentityService(db)
    token, user, active_org, orgs, device = service.issue_mcp_token(
        device=device,
        org_ref=(body.org_ref if body is not None else None),
        client_ip=_client_ip(request),
    )
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": int(settings.mcp_user_token_ttl_seconds),
        "user": {"user_ref": _user_ref(user), "email": user.email if user else None},
        "active_org": active_org,
        "orgs": orgs,
        "device_ref": device.device_ref,
    }


# --------------------------- E4 列出组织 ---------------------------
@router.get("/orgs")
def list_orgs(
    subject: IdentitySubject = Depends(require_user_subject),
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    items = service.list_orgs(user_id=subject.user_id, current_org_id=subject.org_id)
    return {"items": items}


# --------------------------- E5 切换组织 ---------------------------
@router.post("/orgs/{org_ref}/switch")
def switch_org(
    org_ref: str,
    subject: IdentitySubject = Depends(require_identity_subject),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    service = IdentityService(db)
    token, active_org = service.switch_org(subject=subject, org_ref=org_ref)
    return {
        "active_org": active_org,
        "access_token": token,
        "expires_in": int(settings.mcp_user_token_ttl_seconds),
    }


# --------------------------- E6 列出设备 ---------------------------
@router.get("/devices")
def list_devices(
    subject: IdentitySubject = Depends(require_user_subject),
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    return {"items": service.list_devices(user_id=subject.user_id)}


# --------------------------- E7 轮换 ---------------------------
@router.post("/devices/{device_ref}/rotate")
def rotate_device(
    device_ref: str,
    subject: IdentitySubject = Depends(require_user_subject),
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    device, new_secret = service.rotate_device(user_id=subject.user_id, device_ref=device_ref)
    return {
        "device_ref": device.device_ref,
        "device_credential": new_secret,
        "credential_version": device.credential_version,
        "rotated_at": datetime.utcnow().isoformat(),
    }


# --------------------------- E8 撤销 ---------------------------
@router.delete("/devices/{device_ref}")
def revoke_device(
    device_ref: str,
    reason: str | None = None,
    subject: IdentitySubject = Depends(require_user_subject),
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    device, _revoked_now = service.revoke_device(
        user_id=subject.user_id, device_ref=device_ref, reason=reason
    )
    return {
        "device_ref": device.device_ref,
        "status": (device.status.value if hasattr(device.status, "value") else device.status),
        "revoked_at": device.revoked_at.isoformat() if device.revoked_at else None,
    }


# --------------------------- E9 当前主体 ---------------------------
@router.get("/me")
def get_me(
    subject: IdentitySubject = Depends(require_identity_subject),
    db: Session = Depends(get_db),
) -> dict:
    service = IdentityService(db)
    return service.get_me(subject=subject)
