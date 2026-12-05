"""FastAPI 认证/授权依赖。"""
from __future__ import annotations

from fastapi import Depends, Request

from app.security.context import get_current_tenant_context
from app.security.errors import AuthenticationError
from app.security.tenant import TenantAccessError, TenantContext


def get_tenant_context(request: Request) -> TenantContext:
    """从请求作用域获取 TenantContext（中间件注入），缺失则 401。

    优先读 request.state（中间件写入），其次回退 contextvar。
    """
    ctx = getattr(request.state, "tenant_context", None)
    if ctx is None:
        ctx = get_current_tenant_context()
    if ctx is None:
        raise AuthenticationError("缺少认证上下文")
    return ctx


def require_role(*roles: str):
    """依赖工厂：要求当前角色属于给定集合，否则 403。"""

    def _dependency(
        ctx: TenantContext = Depends(get_tenant_context),
    ) -> TenantContext:
        if ctx.role not in roles:
            raise TenantAccessError(f"需要角色 {roles}，当前角色 {ctx.role}")
        return ctx

    return _dependency
