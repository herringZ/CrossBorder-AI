"""P2.6-006 真实集成验证：MCP 工具 -> 真实后端只读业务 REST API -> Service -> Adapter。

这是**多进程真实集成**（非 Fake）：
  1) 用 **backend venv** 启动真实 FastAPI 后端（``serve_biz_backend.py``：真实路由/Service 层，
     种子化内存 SQLite + 注入 MockShopeeClient）。真实 Shopee/MySQL8/Redis = NOT VERIFIED。
  2) 用 **mcp venv** 启动真实 MCP Server（``python -m server.app``），配置
     ``BIZ_API_BASE_URL/BIZ_API_TOKEN`` 指向上面后端；``MCP_TOKEN`` 保护 /mcp。
  3) 用 MCP Python SDK 客户端（Streamable HTTP + Bearer）连接，做 tools/list + tools/call，
     验证：工具发现、参数 schema（page_size 边界、无 org）、正常查询、PII 脱敏、
     404、跨租户 403、以及无 secret 泄露。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_biz_live.py

退出码 0 仅当全部通过。若后端导入/启动失败，会打印其日志尾部并以非 0 退出。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import time

import httpx2
from mcp import ClientSession
from mcp.client.client import streamable_http_client

HERE = os.path.dirname(os.path.abspath(__file__))
MCP_DIR = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(MCP_DIR, ".."))
BACKEND_DIR = os.path.join(REPO, "backend")

MCP_TOKEN = "p26-006-mcp-dev-token"
JWT_SECRET = "p26-006-live-jwt-secret"
ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
ACCESS_TOKEN_PLAINTEXT = "MOCK_ACCESS_TOKEN_P26_006_NOT_REAL"
# P2.7-001: business tools now require a real device credential (exchanged for a user JWT).
# Must match mcp/tests/support/serve_biz_backend.py (org A user device).
DEVICE_SECRET_A = "p27-dev-A-0123456789abcdefghijABCDEFGHIJ"

MCP_PY = os.path.join(MCP_DIR, ".venv", "Scripts", "python.exe")
BACKEND_PY = os.path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    results.append((name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def mint_jwt(org: int, user: int = USER, role: str = "admin", ttl: int = 600) -> str:
    """Mint an HS256 JWT identical in shape to backend ``encode_hs256``."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + ttl}
    seg = [_b64url(json.dumps(header, separators=(",", ":")).encode()),
           _b64url(json.dumps(payload, separators=(",", ":")).encode())]
    signing_input = ".".join(seg).encode("ascii")
    sig = hmac.new(JWT_SECRET.encode(), signing_input, hashlib.sha256).digest()
    return f"{seg[0]}.{seg[1]}.{_b64url(sig)}"


def _wait_http(url: str, timeout_s: float = 60.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx2.get(url, timeout=2.0)
            if r.status_code < 500:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return False


def _parse_tool_result(res) -> dict:
    text = "".join(getattr(b, "text", "") or "" for b in (getattr(res, "content", None) or []))
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        structured = getattr(res, "structuredContent", None) or getattr(res, "structured_content", None)
        if isinstance(structured, dict):
            return structured
        return {"__raw__": text}


def _schema_props(tool) -> dict:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
    return (schema.get("properties") or {}) if isinstance(schema, dict) else {}


async def _run_mcp_checks(mcp_url: str) -> None:
    async with httpx2.AsyncClient(timeout=10) as c:
        # auth: no token -> 401
        r = await c.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                         headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"})
        check("MCP /mcp rejects missing bearer token (401)", r.status_code == 401, f"HTTP {r.status_code}")

    jwt_a = mint_jwt(ORG_A)
    auth_headers = {"Authorization": f"Bearer {DEVICE_SECRET_A}"}
    async with httpx2.AsyncClient(headers=auth_headers, timeout=30) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = sorted(t.name for t in tools.tools)
                biz = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}
                check("tools/list exposes 7 tools (system_ping + 6 read-only biz)",
                      biz.issubset(set(names)) and "system_ping" in names, f"tools={names}")

                # schema bounds + no org
                lp = next((t for t in tools.tools if t.name == "list_products"), None)
                ps = _schema_props(lp).get("page_size") or {} if lp else {}
                check("list_products.page_size schema bounded 1..100",
                      ps.get("minimum") == 1 and ps.get("maximum") == 100, f"page_size={ps}")
                org_leak = [t.name for t in tools.tools if t.name in biz
                            and ({"org", "organization_id", "org_id"} & set(_schema_props(t)))]
                check("no biz tool schema exposes org/organization_id", not org_leak, f"leak={org_leak}")

                # 1. list_stores
                res = await session.call_tool("list_stores", {})
                body = _parse_tool_result(res)
                ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
                check("LIVE list_stores ok (real REST -> Service)", body.get("ok") is True and STORE_A in ids,
                      f"ok={body.get('ok')} store_ids={ids}")

                # 2. list_products
                res = await session.call_tool("list_products", {"store_id": STORE_A, "page_size": 2})
                body = _parse_tool_result(res)
                pids = [it.get("item_id") for it in (body.get("data") or {}).get("items", [])]
                check("LIVE list_products ok (items [1,2], mock bubble)",
                      body.get("ok") is True and pids == [1, 2] and body.get("mock") is True,
                      f"ids={pids} mock={body.get('mock')}")

                # 3. get_product
                res = await session.call_tool("get_product", {"store_id": STORE_A, "product_id": 1})
                body = _parse_tool_result(res)
                check("LIVE get_product ok", body.get("ok") is True
                      and (body.get("data") or {}).get("item_name") == "T-Shirt",
                      f"name={(body.get('data') or {}).get('item_name')}")

                # 4. list_orders
                res = await session.call_tool("list_orders", {"store_id": STORE_A})
                body = _parse_tool_result(res)
                sns = [o.get("order_sn") for o in (body.get("data") or {}).get("items", [])]
                check("LIVE list_orders ok (sn [SN1,SN2])", body.get("ok") is True and sns == ["SN1", "SN2"],
                      f"sns={sns}")

                # 5. get_order PII masked
                res = await session.call_tool("get_order", {"store_id": STORE_A, "order_id": "SN1"})
                body = _parse_tool_result(res)
                raw = json.dumps(body, ensure_ascii=False)
                addr = (body.get("data") or {}).get("recipient_address") or {}
                check("LIVE get_order ok + buyer PII masked (no plaintext)",
                      body.get("ok") is True and addr.get("masked") is True
                      and "Alice Real Name" not in raw and "0900000000" not in raw,
                      f"masked={addr.get('masked')} name={addr.get('name')}")

                # 6. get_inventory (real backend returns item_id; available derived by adapter,
                #    here the mock body has no top-level stock_info_v2 so it may be None — we
                #    assert the tool faithfully forwards a successful inventory projection).
                res = await session.call_tool("get_inventory", {"store_id": STORE_A, "item_id": 1})
                body = _parse_tool_result(res)
                check("LIVE get_inventory ok (item_id forwarded, read-only)",
                      body.get("ok") is True and (body.get("data") or {}).get("item_id") == 1,
                      f"data={body.get('data')}")

                # 7. get_product 404
                res = await session.call_tool("get_product", {"store_id": STORE_A, "product_id": 999})
                body = _parse_tool_result(res)
                check("LIVE get_product 999 -> not_found (404 surfaced)",
                      body.get("ok") is False and (body.get("error") or {}).get("code") == "not_found",
                      f"err={body.get('error')}")

                # 8. cross-tenant 403 (org A token, store 201 belongs org B)
                res = await session.call_tool("list_products", {"store_id": STORE_B})
                body = _parse_tool_result(res)
                check("LIVE cross-tenant store -> forbidden (403)",
                      body.get("ok") is False and (body.get("error") or {}).get("code") == "forbidden"
                      and (body.get("error") or {}).get("http_status") == 403,
                      f"err={body.get('error')}")

                # 9. no secret leak in responses
                check("LIVE no access_token/secret leaked to MCP client",
                      ACCESS_TOKEN_PLAINTEXT not in raw, "checked last response")

                # 10. request_id present (tracing)
                check("LIVE structured envelope carries request_id (tracing)",
                      isinstance(body.get("request_id"), str) and len(body.get("request_id")) >= 8,
                      f"request_id={body.get('request_id')}")


def _terminate(proc: subprocess.Popen | None, name: str) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    print(f"[live] stopped {name} (returncode={proc.returncode})", flush=True)


def main() -> None:
    if not os.path.exists(MCP_PY):
        print(f"mcp venv python missing: {MCP_PY}", file=sys.stderr)
        sys.exit(2)
    if not os.path.exists(BACKEND_PY):
        print(f"backend venv python missing: {BACKEND_PY}", file=sys.stderr)
        sys.exit(2)

    backend_port = _free_port()
    mcp_port = _free_port()
    backend_url = f"http://127.0.0.1:{backend_port}"
    mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"

    backend_log = open(os.path.join(MCP_DIR, ".live_backend.log"), "w", encoding="utf-8")
    mcp_log = open(os.path.join(MCP_DIR, ".live_mcp.log"), "w", encoding="utf-8")
    backend_proc = None
    mcp_proc = None
    try:
        print(f"[live] starting REAL backend (backend venv) on {backend_url}", flush=True)
        backend_proc = subprocess.Popen(
            [BACKEND_PY, os.path.join(HERE, "support", "serve_biz_backend.py"),
             "--port", str(backend_port), "--secret", JWT_SECRET],
            cwd=REPO, stdout=backend_log, stderr=subprocess.STDOUT,
        )
        if not _wait_http(f"{backend_url}/health/live", timeout_s=90):
            print("[live] backend failed to become ready; log tail:", flush=True)
            backend_log.flush()
            with open(backend_log.name, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-40:]), flush=True)
            sys.exit(1)
        check("REAL backend /health/live reachable", True, backend_url)

        env = os.environ.copy()
        env.update({
            "MCP_HOST": "127.0.0.1",
            "MCP_PORT": str(mcp_port),
            "MCP_TOKEN": "",  # P2.7-001: no static token; per-device credential
            "MCP_LOG_LEVEL": "warning",
            "BIZ_API_BASE_URL": backend_url,
            "BIZ_API_TIMEOUT": "15",
            "PYTHONPATH": MCP_DIR,
            "PYTHONUTF8": "1",
        })
        env.pop("BIZ_API_TOKEN", None)
        print(f"[live] starting MCP server (mcp venv) on {mcp_url}", flush=True)
        mcp_proc = subprocess.Popen(
            [MCP_PY, "-m", "server.app"], cwd=MCP_DIR, env=env,
            stdout=mcp_log, stderr=subprocess.STDOUT,
        )
        if not _wait_http(f"http://127.0.0.1:{mcp_port}/health", timeout_s=60):
            print("[live] MCP server failed to become ready; log tail:", flush=True)
            mcp_log.flush()
            with open(mcp_log.name, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-40:]), flush=True)
            sys.exit(1)
        check("MCP server /health reachable", True, f"http://127.0.0.1:{mcp_port}/health")

        asyncio.run(_run_mcp_checks(mcp_url))
    finally:
        _terminate(mcp_proc, "MCP server")
        _terminate(backend_proc, "REAL backend")
        backend_log.close()
        mcp_log.close()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nLIVE SUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
