"""统一认证中间件（纯 ASGI）。

- 从 `Authorization: Bearer <jwt>` 解析身份（服务端可信来源）。
- 校验通过后把 TenantContext 写入 `scope["state"]`（request.state）与 contextvar。
- token 缺失：不在此拦截（交由 `get_tenant_context` 依赖对受保护路由返回 401），
  以便 /health 等公共路由可用。
- token 非法/过期：直接 401。
- **organization_id 只来自 token**，不接受任何客户端传入的租户标识。
"""
from __future__ import annotations

import json

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.security.auth import authenticate_bearer_token, extract_bearer_token
from app.security.context import (
    reset_current_tenant_context,
    set_current_tenant_context,
)
from app.security.errors import AuthenticationError


class AuthMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        token = extract_bearer_token(headers.get("authorization"))
        state = scope.setdefault("state", {})

        if token is None:
            # 未携带凭证：放行到下游（公共路由可用；受保护路由由依赖返回 401）。
            state["tenant_context"] = None
            await self.app(scope, receive, send)
            return

        try:
            context = authenticate_bearer_token(token)
        except AuthenticationError as exc:
            await self._reject(send, 401, str(exc))
            return

        state["tenant_context"] = context
        token_reset = set_current_tenant_context(context)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_current_tenant_context(token_reset)

    async def _reject(self, send: Send, status: int, detail: str) -> None:
        body = json.dumps(
            {"detail": detail, "code": "unauthorized"}, ensure_ascii=False
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
