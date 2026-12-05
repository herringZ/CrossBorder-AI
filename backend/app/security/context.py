"""请求作用域的 TenantContext 上下文变量。

- 认证中间件在请求进入时写入、请求结束时重置。
- Service / Repository 可在无 request 参数的深层调用中读取当前租户上下文。
"""
from __future__ import annotations

from contextvars import ContextVar, Token

from app.security.tenant import TenantContext

_current_tenant_context: ContextVar[TenantContext | None] = ContextVar(
    "current_tenant_context", default=None
)


def set_current_tenant_context(context: TenantContext) -> Token:
    """写入当前请求的租户上下文，返回用于重置的 token。"""
    return _current_tenant_context.set(context)


def reset_current_tenant_context(token: Token) -> None:
    """重置上下文变量（用于请求结束清理）。"""
    _current_tenant_context.reset(token)


def get_current_tenant_context() -> TenantContext | None:
    """读取当前请求的租户上下文（可能为 None）。"""
    return _current_tenant_context.get()
