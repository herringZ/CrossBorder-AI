"""CrossBorder AI Remote MCP server (T002 → P2.7-001 用户级身份).

Transport: MCP Streamable HTTP at POST/GET/DELETE /mcp (matches the DSH
`@deepseek-ai/dsh-mcp-client` config type `streamable-http`).

身份模型（P2.7-001，见 docs/P2.7_IDENTITY.md §7）：
    客户端（DSH）在每请求头带 ``Authorization: Bearer <device_credential>``；
    MCP 用该**设备凭证**向后端 ``POST /api/v1/identity/mcp/token`` 换**短期用户 JWT**，
    再以 ``Bearer <user JWT>`` 调后端只读业务 API。工具**无 org/user_id 参数**，
    org 由后端 SEC-1 依用户身份实时解析。无有效设备凭证 -> fail-closed。

Run:
    set BIZ_API_BASE_URL=http://127.0.0.1:8001
    python -m server.app
Environment:
    MCP_HOST            (default 127.0.0.1)
    MCP_PORT            (default 8000)
    BIZ_API_BASE_URL    (backend base, default http://127.0.0.1:8001; identity + business)
    BIZ_IDENTITY_TIMEOUT / BIZ_API_TIMEOUT  (seconds, default 10)
    MCP_TOKEN           (OPTIONAL legacy local-protocol token; enables protocol testing only —
                         it can NEVER read tenant business data because it is not a device credential)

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

from .ai_tools import register_ai_tools
from .auth import McpAuthASGI
from .biz_tools import register_biz_tools

SERVICE_NAME = "crossborder-ai-mcp"
SERVER_VERSION = "0.6.0"
PROTOCOL = "mcp-streamable-http"
STARTED_AT = time.time()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


mcp = MCPServer(
    name=SERVICE_NAME,
    version=SERVER_VERSION,
    instructions=(
        "CrossBorder AI remote MCP server (multi-tenant, user-level identity). Use system_ping to "
        "confirm connectivity and version. Read-only business tools (list_stores, list_products, "
        "get_product, list_orders, get_order, get_inventory) run AS THE AUTHENTICATED USER: the "
        "device credential supplied by the client is exchanged server-side for a short-lived user "
        "JWT, and the backend resolves the organization from that user identity. Read-only business "
        "statistics (get_store_overview, get_product_statistics, get_order_statistics, "
        "list_low_stock_items) come from the local mirror and return data_source + last_sync_at; "
        "order amounts are reported per-currency (never summed across currencies). Sync tools "
        "(list_sync_tasks, get_sync_task) query sync tasks of the user's organization; trigger_sync "
        "is a CONTROLLED read-only sync trigger limited to products/orders/inventory (the platform is "
        "never written to) that by default returns the task_id immediately without waiting. No "
        "org/user_id parameter is accepted or exposed. Invalid/revoked device credentials are "
        "rejected (fail-closed). All business tools are read-only. AI analysis / operation tools "
        "(analyze_store_performance, analyze_product_performance, analyze_order_performance, "
        "analyze_inventory_risk, get_operation_suggestions, generate_operation_report, "
        "list_operation_reports) reuse the backend read-only stats/analytics/operation APIs — "
        "metrics are computed by the backend, the LLM only explains/advises (never fabricates); "
        "results carry data_source/as_of/is_mock. No org/user_id parameter; read-only (no business "
        "writes; generate_operation_report only records a report)."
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
            # 认证模式标签（不含任何凭证/token/JWT；仅描述机制）。
            "auth": "device-credential->user-jwt",
            "identity": "per-user (backend SEC-1 resolves org; no org param)",
            "started_at": datetime.fromtimestamp(STARTED_AT, timezone.utc).isoformat(),
        }
    return result


# Register the read-only business tools (P2.6-006). They call the internal
# business REST API via server.biz_client — no direct DB access, no business
# logic duplicated in MCP.
register_biz_tools(mcp)

# Register the AI analysis / operation tools (P2.10-09). They reuse the backend
# read-only stats/analytics/operation REST APIs (metrics computed by the backend;
# LLM only explains). Read-only; no org parameter; no sensitive fields/PII.
register_ai_tools(mcp)


def build_app():
    """Build the ASGI app: MCP streamable-http app + health route + device-credential guard."""
    # json_response=True keeps responses as plain JSON (no SSE stream), which is
    # easier to probe deterministically and is a valid Streamable HTTP mode.
    app = mcp.streamable_http_app(streamable_http_path="/mcp", json_response=True)
    static_token = os.environ.get("MCP_TOKEN", "")
    return McpAuthASGI(app, static_token=static_token, protect_prefix="/mcp")


def main() -> None:
    import uvicorn

    host = os.environ.get("MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("MCP_PORT", "8000"))
    backend = os.environ.get("BIZ_API_BASE_URL", "http://127.0.0.1:8001")
    print(
        f"[{SERVICE_NAME}] starting v{SERVER_VERSION} on http://{host}:{port}/mcp "
        f"(transport={PROTOCOL}, identity=device-credential->user-jwt, backend={backend})",
        flush=True,
    )
    if not os.environ.get("BIZ_API_BASE_URL"):
        print(
            "[warn] BIZ_API_BASE_URL not set; business tools will use default http://127.0.0.1:8001.",
            flush=True,
        )
    if os.environ.get("MCP_TOKEN"):
        print(
            "[info] MCP_TOKEN is set (legacy local-protocol token). It only gates protocol access; "
            "business tools still require a real device credential (fail-closed).",
            flush=True,
        )
    uvicorn.run(build_app(), host=host, port=port, log_level=os.environ.get("MCP_LOG_LEVEL", "info"))


if __name__ == "__main__":
    sys.exit(main())
