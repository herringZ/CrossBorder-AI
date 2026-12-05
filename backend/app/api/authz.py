"""身份自省 API：返回当前请求解析出的租户上下文。

用于验证认证中间件把 TenantContext 同时注入 request.state 与 contextvar。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.security.context import get_current_tenant_context
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext

router = APIRouter(prefix="/api/v1", tags=["authz"])


@router.get("/whoami")
def whoami(ctx: TenantContext = Depends(get_tenant_context)) -> dict:
    contextvar_ctx = get_current_tenant_context()
    return {
        "organization_id": ctx.organization_id,
        "user_id": ctx.user_id,
        "role": ctx.role,
        "contextvar_organization_id": (
            contextvar_ctx.organization_id if contextvar_ctx else None
        ),
    }
