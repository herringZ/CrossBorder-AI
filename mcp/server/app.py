"""CrossBorder AI minimal Remote MCP server (T002).

Transport: MCP Streamable HTTP at POST/GET/DELETE /mcp (matches the DSH
`@deepseek-ai/dsh-mcp-client` config type `streamable-http`).

Run:
    set MCP_TOKEN=dev-token-123
    python -m server.app
Environment:
    MCP_HOST   (default 127.0.0.1)
    MCP_PORT   (default 8000)
    MCP_TOKEN  (required; bearer token enforced by server.auth.BearerAuthASGI)

This module is intentionally small and self-contained so it can be started,
probed and shut down deterministically during validation.
"""

from __future__ import annotations

import os
import platform
import sys
import time
from datetime import datetime, timezone

from mcp.server.mcpserver import MCPServer

from .auth import BearerAuthASGI

SERVICE_NAME = "crossborder-ai-mcp"
SERVER_VERSION = "0.1.0"
PROTOCOL = "mcp-streamable-http"
STARTED_AT = time.time()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


mcp = MCPServer(
    name=SERVICE_NAME,
    version=SERVER_VERSION,
    instructions=(
        "CrossBorder AI remote MCP server (phase-0 technical validation). "
        "Use system_ping to confirm connectivity, service status and version."
    ),
)


@mcp.tool(
    name="system_ping",
    description=(
        "Return the Remote MCP server status and version. Lightweight health probe "
        "used to verify DSH -> MCP connectivity, tool discovery and tool invocation."
    ),
)
async def system_ping(detail: bool = False) -> dict:
    """Return service status and version.

    Args:
        detail: when true, include runtime details (python version, auth mode, start time).
    """
    result = {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": SERVER_VERSION,
        "transport": PROTOCOL,
        "server_time": _now(),
        "uptime_seconds": round(time.time() - STARTED_AT, 3),
    }
    if detail:
        result["runtime"] = {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "auth": "bearer-static-token",
            "started_at": datetime.fromtimestamp(STARTED_AT, timezone.utc).isoformat(),
        }
    return result


def build_app():
    """Build the ASGI app: MCP streamable-http app + health route + bearer auth guard."""
    # json_response=True keeps responses as plain JSON (no SSE stream), which is
    # easier to probe deterministically and is a valid Streamable HTTP mode.
    app = mcp.streamable_http_app(streamable_http_path="/mcp", json_response=True)
    token = os.environ.get("MCP_TOKEN", "")
    return BearerAuthASGI(app, token=token, protect_prefix="/mcp")


def main() -> None:
    import uvicorn

    host = os.environ.get("MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("MCP_PORT", "8000"))
    print(
        f"[{SERVICE_NAME}] starting v{SERVER_VERSION} on http://{host}:{port}/mcp "
        f"(transport={PROTOCOL}, auth={'bearer' if os.environ.get('MCP_TOKEN') else 'MISSING'})",
        flush=True,
    )
    if not os.environ.get("MCP_TOKEN"):
        print("[warn] MCP_TOKEN is not set; the /mcp endpoint will fail closed with 503.", flush=True)
    uvicorn.run(build_app(), host=host, port=port, log_level=os.environ.get("MCP_LOG_LEVEL", "info"))


if __name__ == "__main__":
    sys.exit(main())
