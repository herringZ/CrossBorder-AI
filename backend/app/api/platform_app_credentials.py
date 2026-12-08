"""P2.13 平台应用凭证 API（凭证产品化 Web 配置）。

端点（前缀 ``/api/v1/platforms``，全部需认证）：
- ``GET  /{platform}/app-credentials``        掩码视图（应用凭证是否已配置）
- ``POST /{platform}/app-credentials``        保存/更新（owner/admin；加密入库，返回掩码）
- ``POST /{platform}/app-credentials/test``   结构校验（真实连通 = NOT VERIFIED）
- ``DELETE /{platform}/app-credentials``      删除

安全：**绝不返回明文 app_secret**（仅 ``app_secret_masked``）；租户隔离（TenantContext）；
写操作 owner/admin。平台应用凭证与店铺授权凭证（PlatformCredential）分离。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.enums import AppCredentialMode, Platform
from app.security.deps import get_tenant_context, require_role
from app.security.tenant import TenantContext
from app.services.platform_app_credential_service import (
    AppCredentialConfigError,
    PlatformApplicationCredentialService,
)

router = APIRouter(prefix="/api/v1/platforms", tags=["platform-app-credentials"])


def _plat(name: str) -> Platform:
    try:
        return Platform(str(name).strip().lower())
    except ValueError:
        raise HTTPException(status_code=404, detail="未知平台")


class AppCredentialIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_id: str
    app_secret: str
    mode: str = AppCredentialMode.PLATFORM_MANAGED.value
    oauth_callback_uri: str | None = None


@router.get("/{platform_name}/app-credentials")
def get_app_credentials(
    platform_name: str,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """返回应用凭证掩码视图（无明文）。"""
    return PlatformApplicationCredentialService(db, ctx).masked_view(_plat(platform_name))


@router.post("/{platform_name}/app-credentials")
def upsert_app_credentials(
    platform_name: str,
    body: AppCredentialIn,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    """保存/更新应用凭证（加密入库，返回掩码）。"""
    platform = _plat(platform_name)
    try:
        mode = AppCredentialMode(body.mode)
    except ValueError:
        raise HTTPException(status_code=422, detail="mode 非法（platform_managed|organization_managed）")
    try:
        view = PlatformApplicationCredentialService(db, ctx).upsert(
            partner_id=body.partner_id,
            app_secret=body.app_secret,
            mode=mode,
            oauth_callback_uri=body.oauth_callback_uri,
            platform=platform,
        )
        db.commit()
        return view
    except AppCredentialConfigError as exc:
        db.rollback()
        return JSONResponse(status_code=422, content={"detail": str(exc), "code": "invalid_app_credential"})
    except Exception:  # noqa: BLE001 - 统一失败，不泄露内部细节
        db.rollback()
        return JSONResponse(status_code=500, content={"detail": "保存应用凭证失败", "code": "persist_failed"})


@router.post("/{platform_name}/app-credentials/test")
def test_app_credentials(
    platform_name: str,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    """结构校验（不发起真实上游调用；真实连通 = NOT VERIFIED）。"""
    platform = _plat(platform_name)
    svc = PlatformApplicationCredentialService(db, ctx)
    creds = svc.resolve(platform)
    if creds is None:
        raise HTTPException(status_code=404, detail="应用凭证未配置")
    # 仅结构与掩码；真实连通需真实凭证 + 联网（NOT VERIFIED）
    return {
        "configured": True,
        "partner_id": creds[0],
        "app_secret_masked": svc.masked_view(platform)["app_secret_masked"],
        "structural_ok": True,
        "real_verify": "NOT_VERIFIED",
    }


@router.delete("/{platform_name}/app-credentials")
def delete_app_credentials(
    platform_name: str,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    platform = _plat(platform_name)
    deleted = PlatformApplicationCredentialService(db, ctx).delete(platform)
    db.commit()
    return {"deleted": bool(deleted)}
