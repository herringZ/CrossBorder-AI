"""统一认证中间件（纯 ASGI）。

- 从 `Authorization: Bearer <jwt>` 解析**身份**（仅 user_id 可信；org/role 为提示）。
- 校验通过后把 `TokenIdentity` 写入 `scope["state"]["token_identity"]`。
- 真正的 org/role 由 `get_tenant_context` 依赖经 SEC-1 成员实时校验（DB）解析。
- token 缺失：放行到下游（公共路由可用；受保护路由由依赖返回 401）。
- token 非法/过期：直接 401。
"""
from __future__ import annotations

import json

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.security.auth import decode_token_identity, extract_bearer_token
from app.security.errors import AuthenticationError
from app.security.token_revocation import is_token_revoked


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
            state["token_identity"] = None
            await self.app(scope, receive, send)
            return

        try:
            identity = decode_token_identity(token)
        except AuthenticationError as exc:
            await self._reject(send, 401, str(exc))
            return

        # L4（P2.9-05）：登出即时失效 —— jti 命中撤销黑名单则拒绝（无状态 JWT 的补充）。
        if is_token_revoked(identity.jti):
            await self._reject(send, 401, "token 已失效（已登出/撤销）")
            return

        state["token_identity"] = identity
        await self.app(scope, receive, send)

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
