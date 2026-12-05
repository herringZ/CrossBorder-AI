"""Minimal bearer-token ASGI guard for the Remote MCP endpoint.

Scope: T002 technical validation only. This is the "server-side token check位"
required by the task. It deliberately does NOT integrate with a key-management
system, OAuth resource-server metadata, or token rotation -- those belong to a
later phase. The token is read from the MCP_TOKEN environment variable and
compared with a constant-time check.

Behaviour:
  * GET /health            -> 200 JSON health probe, no auth (liveness only).
  * <protect_prefix>*      -> requires `Authorization: Bearer <MCP_TOKEN>`;
                              missing/invalid token -> HTTP 401 + JSON-RPC-shaped error body.
  * everything else         -> passed through unchanged (lifespan, other routes).
"""

from __future__ import annotations

import hmac
import json
from typing import Any


class BearerAuthASGI:
    def __init__(self, app: Any, token: str, protect_prefix: str = "/mcp") -> None:
        self.app = app
        self.token = token or ""
        self.protect_prefix = protect_prefix

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            method = scope.get("method", "")

            if path == "/health" and method == "GET":
                await self._json(send, 200, {"status": "ok", "auth": "exempt"})
                return

            if path.startswith(self.protect_prefix):
                if not self.token:
                    # Fail closed: never serve the protected endpoint without a configured token.
                    await self._json(
                        send, 503,
                        {"error": "server token not configured (set MCP_TOKEN)"},
                        www_authenticate=False,
                    )
                    return
                headers = {
                    k.decode("latin-1").lower(): v.decode("latin-1")
                    for k, v in scope.get("headers", [])
                }
                supplied = headers.get("authorization", "")
                expected = f"Bearer {self.token}"
                if not hmac.compare_digest(supplied, expected):
                    await self._json(
                        send, 401,
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {
                                "code": -32001,
                                "message": "unauthorized: missing or invalid bearer token",
                            },
                        },
                    )
                    return

        await self.app(scope, receive, send)

    async def _json(self, send: Any, status: int, payload: dict, *, www_authenticate: bool = True) -> None:
        body = json.dumps(payload).encode("utf-8")
        headers = [(b"content-type", b"application/json")]
        if www_authenticate:
            headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
