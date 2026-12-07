"""End-to-end local verification of the CrossBorder AI Remote MCP server.

Requires the server to be running (see run_server.ps1 / verify.ps1).
Checks, against the real HTTP endpoint:
  1. GET /health                      -> 200 (no auth)
  2. POST /mcp without token          -> 401
  3. POST /mcp with wrong token        -> 401
  4. MCP initialize handshake          -> serverInfo
  5. tools/list discovery              -> contains system_ping
  6. tools/list discovery              -> contains 6 read-only biz tools (P2.6-006)
  7. tools/call system_ping            -> status ok + version
  8. tools/call unknown tool           -> isError = True (abnormal return)
  9. malformed JSON-RPC body           -> error response

Exit code 0 only if every check passes.
Env:
  MCP_URL    default http://127.0.0.1:8000/mcp
  MCP_TOKEN  required
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx2
from mcp import ClientSession
from mcp.client.client import streamable_http_client

MCP_URL = os.environ.get("MCP_URL", "http://127.0.0.1:8000/mcp")
HEALTH_URL = MCP_URL.rsplit("/", 1)[0] + "/health"
TOKEN = os.environ.get("MCP_TOKEN", "")

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    results.append((name, ok, evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


def _text(content) -> str:
    parts = []
    for block in content or []:
        parts.append(getattr(block, "text", None) or "")
    return "".join(parts)


def _attr(obj, *names, default=None):
    """Read the first present attribute among names (SDK 2.x uses snake_case)."""
    for n in names:
        if hasattr(obj, n):
            return getattr(obj, n)
    return default


def _is_error(res) -> bool:
    return bool(_attr(res, "isError", "is_error", default=False))


async def main() -> None:
    if not TOKEN:
        print("MCP_TOKEN is not set", file=sys.stderr)
        sys.exit(2)

    # --- HTTP-level checks (auth + health) ---
    async with httpx2.AsyncClient(timeout=10) as c:
        r = await c.get(HEALTH_URL)
        check("health endpoint reachable without auth", r.status_code == 200, f"HTTP {r.status_code} {r.text[:80]}")

        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        accept = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

        r = await c.post(MCP_URL, json=body, headers=accept)
        check("missing token rejected (401)", r.status_code == 401, f"HTTP {r.status_code} {r.text[:120]}")

        r = await c.post(MCP_URL, json=body, headers={**accept, "Authorization": "Bearer wrong-token"})
        check("wrong token rejected (401)", r.status_code == 401, f"HTTP {r.status_code} {r.text[:120]}")

    # --- MCP protocol checks (authenticated) ---
    auth_headers = {"Authorization": f"Bearer {TOKEN}"}
    async with httpx2.AsyncClient(headers=auth_headers, timeout=20) as http_client:
        async with streamable_http_client(MCP_URL, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                info = _attr(init, "serverInfo", "server_info")
                sname = _attr(info, "name", default="?")
                sver = _attr(info, "version", default="?")
                proto = _attr(init, "protocolVersion", "protocol_version", default="?")
                check("initialize handshake", bool(sname) and sname != "?", f"server={sname} v{sver} protocol={proto}")

                tools = await session.list_tools()
                names = [t.name for t in tools.tools]
                check("tools/list discovery contains system_ping", "system_ping" in names, f"tools={names}")
                biz = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}
                check("tools/list discovery contains 6 read-only biz tools", biz.issubset(set(names)),
                      f"missing={sorted(biz - set(names))}")
                for t in tools.tools:
                    if t.name == "system_ping":
                        schema = _attr(t, "inputSchema", "input_schema", default={})
                        print("  system_ping.inputSchema =", json.dumps(schema, ensure_ascii=False), flush=True)
                        print("  system_ping.description  =", (t.description or "")[:160], flush=True)

                res = await session.call_tool("system_ping", {"detail": True})
                text = _text(res.content)
                structured = _attr(res, "structuredContent", "structured_content")
                ok_call = (not _is_error(res)) and (
                    (isinstance(structured, dict) and structured.get("status") == "ok") or ("ok" in text)
                )
                check("tools/call system_ping returns status ok", ok_call,
                      f"isError={_is_error(res)} structured={structured} text={text[:160]}")

                res2 = await session.call_tool("does_not_exist", {})
                check("tools/call unknown tool returns error", _is_error(res2),
                      f"isError={_is_error(res2)} text={_text(res2.content)[:140]}")

    # --- Malformed JSON-RPC body ---
    async with httpx2.AsyncClient(timeout=10) as c:
        r = await c.post(
            MCP_URL,
            content=b"{not valid json",
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream"},
        )
        ok = (r.status_code >= 400) or ("-32700" in r.text) or ("error" in r.text.lower())
        check("malformed JSON-RPC body returns an error", ok, f"HTTP {r.status_code} {r.text[:140]}")

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nSUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    asyncio.run(main())
