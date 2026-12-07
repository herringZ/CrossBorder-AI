"""Remote MCP endpoint guard for P2.7 多租户用户级身份（TASK-02M）。

分两层（缺一不可）：

1. **HTTP 入口守卫（本模块）** —— 保证**无匿名访问**：
   * ``GET /health``            -> 200 JSON 存活探测，免认证（不暴露工具/身份）。
   * ``<protect_prefix>*``       -> 必须带 ``Authorization: Bearer|Device <token>``；
                                  缺失/格式非法 -> ``401`` + JSON-RPC 形状错误体（fail-closed）。
   * 兼容本地协议测试：若配置了旧 ``MCP_TOKEN``（``static_token``），令牌必须**等于它**
     或**形如设备凭证**（>=24 个 urlsafe 字符）；这只是**粗粒度预过滤**，不是身份判定。
     即便用 ``MCP_TOKEN`` 通过入口，业务工具层仍会把它当设备凭证去后端换取用户 JWT，
     换不到即 fail-closed —— 即静态 token **无法**读取任何租户业务数据。

2. **权威身份（server.identity + server.biz_tools）** —— 在每个业务 ``tools/call`` 时，
   用请求头里的**设备凭证**向后端 ``POST /api/v1/identity/mcp/token`` 换取**短期用户 JWT**；
   无效/撤销/过期/锁定 -> 结构化错误，绝不发起业务调用（fail-closed）。

安全边界：本守卫**不决定** org/role；org 由后端 SEC-1 依用户 JWT 实时解析。设备凭证/用户 JWT
**不写日志、不返回 Agent**。
"""

from __future__ import annotations

import hmac
import json
from typing import Any

#: 设备凭证形态：``secrets.token_urlsafe(32)`` 约 43 字符；>=24 且仅 urlsafe 字符即可视为“疑似凭证”。
_MIN_CREDENTIAL_LEN = 24
_URLSAFE = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def looks_like_device_credential(token: str) -> bool:
    """粗判 token 是否“形如高熵设备凭证”（仅入口预过滤，非身份校验）。"""
    if not token or len(token) < _MIN_CREDENTIAL_LEN:
        return False
    return all(ch in _URLSAFE for ch in token)


def _split_authorization(header: str | None) -> tuple[str | None, str | None]:
    if not header:
        return None, None
    parts = header.split(None, 1)
    if len(parts) != 2:
        return (parts[0].lower() if parts else None), None
    return parts[0].lower(), parts[1].strip() or None


class McpAuthASGI:
    """HTTP 入口守卫：/health 免认证；/mcp 需带 Bearer/Device 凭证（无匿名）。"""

    def __init__(self, app: Any, static_token: str = "", protect_prefix: str = "/mcp") -> None:
        self.app = app
        self.static_token = static_token or ""
        self.protect_prefix = protect_prefix

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            method = scope.get("method", "")

            if path == "/health" and method == "GET":
                await self._json(
                    send, 200,
                    {"status": "ok", "auth": "exempt", "identity": "device-credential"},
                    www_authenticate=False,
                )
                return

            if path.startswith(self.protect_prefix):
                headers = {
                    k.decode("latin-1").lower(): v.decode("latin-1")
                    for k, v in scope.get("headers", [])
                }
                scheme, token = _split_authorization(headers.get("authorization"))
                if scheme not in ("bearer", "device") or not token:
                    await self._unauthorized(
                        send, "unauthorized: missing or invalid device credential"
                    )
                    return
                # 兼容本地协议测试：配置了 MCP_TOKEN 时，接受精确匹配或疑似设备凭证。
                if self.static_token and not hmac.compare_digest(token, self.static_token):
                    if not looks_like_device_credential(token):
                        await self._unauthorized(
                            send, "unauthorized: token is neither the configured MCP_TOKEN nor a device credential"
                        )
                        return

        await self.app(scope, receive, send)

    async def _unauthorized(self, send: Any, message: str) -> None:
        await self._json(
            send, 401,
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32001, "message": message},
            },
        )

    async def _json(self, send: Any, status: int, payload: dict, *, www_authenticate: bool = True) -> None:
        body = json.dumps(payload).encode("utf-8")
        headers = [(b"content-type", b"application/json")]
        if www_authenticate:
            headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


#: 向后兼容别名（旧代码/测试曾 import BearerAuthASGI）。
BearerAuthASGI = McpAuthASGI


__all__ = ["McpAuthASGI", "BearerAuthASGI", "looks_like_device_credential"]
