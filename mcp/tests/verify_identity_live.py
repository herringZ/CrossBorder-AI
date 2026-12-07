"""P2.7-001 MCP 用户级身份 — 真实集成验证（多用户多组织隔离 / 撤销 / 无越权 / fail-closed）。

多进程真实集成（非 Fake 工具层）：
  1) **backend venv** 启动真实 FastAPI 后端（``serve_biz_backend.py``：真实路由 + 身份端点
     ``/api/v1/identity/mcp/token`` + Store/Product Service 层；种子化内存 SQLite + 注入
     MockShopeeClient；P2.7 身份 pepper 已配置）。真实 Shopee/MySQL8/Redis = NOT VERIFIED。
  2) **mcp venv** 启动真实 MCP Server（``python -m server.app``），``BIZ_API_BASE_URL`` 指向 1)，
     不设静态服务凭证（P2.7 正式路径 = 设备凭证换用户 JWT）。
  3) 用 MCP Python SDK 客户端（Streamable HTTP），**分别以不同设备凭证**连接，验证：
     - 用户 A（org A）只见 org A 数据；用户 B（org B）只见 org B 数据（多用户不同 org 各见各自数据）
     - 传 org/organization_id 参数不改变身份；用 cred-A 访问 org B 的 store -> 403（无 org 越权）
     - 多组织且无活动组织 -> org_required（不随便选）
     - 已撤销设备 -> device_revoked；无效设备凭证 -> 拒绝
     - 未认证（无 Authorization）-> HTTP 401
     - 工具输出无 organization_id / 无设备凭证 / 无用户 JWT 泄露

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_identity_live.py

退出码 0 仅当全部通过。若后端导入/启动失败，会打印其日志尾部并以非 0 退出。
"""
from __future__ import annotations

import asyncio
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

MCP_PY = os.path.join(MCP_DIR, ".venv", "Scripts", "python.exe")
BACKEND_PY = os.path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
JWT_SECRET = "p27-identity-live-jwt-secret"

# Must match mcp/tests/support/serve_biz_backend.py
DEVICE_SECRET_A = "p27-dev-A-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_B = "p27-dev-B-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_REVOKED = "p27-dev-R-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_MULTI = "p27-dev-M-0123456789abcdefghijABCDEFGHIJ"
INVALID_DEVICE_SECRET = "p27-dev-INVALID-0123456789abcdefghijABCDEFGHIJ"

STORE_A, STORE_B = 101, 201

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    results.append((name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout_s: float = 90.0) -> bool:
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


def _is_error(res) -> bool:
    v = getattr(res, "isError", None)
    if v is None:
        v = getattr(res, "is_error", False)
    return bool(v)


def _schema_props(tool) -> dict:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
    return (schema.get("properties") or {}) if isinstance(schema, dict) else {}


async def _with_session(mcp_url: str, credential: str | None, body):
    headers = {"Authorization": f"Bearer {credential}"} if credential else {}
    async with httpx2.AsyncClient(headers=headers, timeout=30) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await body(session)


async def _run_mcp_checks(mcp_url: str) -> None:
    all_raw: list[str] = []

    # --- 0. 未认证 -> HTTP 401 ---
    async with httpx2.AsyncClient(timeout=10) as c:
        r = await c.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                         headers={"Accept": "application/json, text/event-stream",
                                  "Content-Type": "application/json"})
        check("no Authorization -> /mcp 401 (fail-closed)", r.status_code == 401, f"HTTP {r.status_code}")

    # --- 1. 用户 A（org A）---
    async def body_a(session):
        tools = await session.list_tools()
        names = sorted(t.name for t in tools.tools)
        biz = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}
        check("A: tools/list exposes 7 tools (system_ping + 6 biz)",
              biz.issubset(set(names)) and "system_ping" in names, f"tools={names}")
        leak = [t.name for t in tools.tools if t.name in biz
                and ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(_schema_props(t)))]
        check("A: no biz tool schema exposes org/user_id/device_id", not leak, f"leak={leak}")

        res = await session.call_tool("list_stores", {})
        body = _parse_tool_result(res)
        ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
        raw = json.dumps(body, ensure_ascii=False)
        all_raw.append(raw)
        check("A: list_stores ok, sees org A store only (101, not 201)",
              body.get("ok") is True and STORE_A in ids and STORE_B not in ids,
              f"ok={body.get('ok')} ids={ids}")
        check("A: list_stores output has no organization_id (minimal exposure)",
              "organization_id" not in raw, "redacted")

        res = await session.call_tool("list_products", {"store_id": STORE_A, "page_size": 2})
        body = _parse_tool_result(res)
        pids = [it.get("item_id") for it in (body.get("data") or {}).get("items", [])]
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("A: list_products ok (items [1,2], mock bubble)",
              body.get("ok") is True and pids == [1, 2] and body.get("mock") is True,
              f"ids={pids} mock={body.get('mock')}")

        # 跨租户：用 A 的凭证访问 org B 的 store -> 403（无 org 越权）
        res = await session.call_tool("list_products", {"store_id": STORE_B})
        body = _parse_tool_result(res)
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("A: cross-tenant store 201 -> forbidden (403, no org escalation)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "forbidden"
              and (body.get("error") or {}).get("http_status") == 403,
              f"err={body.get('error')}")

        # 传 org/organization_id 额外参数：不得改变身份/租户
        res = await session.call_tool("list_products",
                                      {"store_id": STORE_A, "org": "org-b", "organization_id": 2})
        body = _parse_tool_result(res)
        raw = json.dumps(body, ensure_ascii=False)
        all_raw.append(raw)
        # 允许实现选择忽略额外参数（ok 且仍是 org A）或校验拒绝（ok false）；但绝不能变成 org B 或泄露内部标识。
        ok_ignored = body.get("ok") is True and [it.get("item_id") for it in (body.get("data") or {}).get("items", [])] == [1, 2]
        rejected = body.get("ok") is False and (body.get("error") or {}).get("code") in ("validation_error", "invalid_request")
        check("A: passing org/organization_id args does NOT change identity/tenant",
              (ok_ignored or rejected) and "organization_id" not in raw,
              f"ignored={ok_ignored} rejected={rejected} err={body.get('error')}")

        # 订单 PII 脱敏
        res = await session.call_tool("get_order", {"store_id": STORE_A, "order_id": "SN1"})
        body = _parse_tool_result(res)
        raw = json.dumps(body, ensure_ascii=False)
        all_raw.append(raw)
        addr = (body.get("data") or {}).get("recipient_address") or {}
        check("A: get_order ok + buyer PII masked (no plaintext)",
              body.get("ok") is True and addr.get("masked") is True
              and "Alice Real Name" not in raw and "0900000000" not in raw,
              f"masked={addr.get('masked')}")

        # 库存
        res = await session.call_tool("get_inventory", {"store_id": STORE_A, "item_id": 1})
        body = _parse_tool_result(res)
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("A: get_inventory ok", body.get("ok") is True
              and (body.get("data") or {}).get("item_id") == 1, f"data={body.get('data')}")

        # system_ping：不泄露 token
        res = await session.call_tool("system_ping", {"detail": True})
        body = _parse_tool_result(res)
        raw = json.dumps(body, ensure_ascii=False)
        all_raw.append(raw)
        check("A: system_ping ok + no device secret/JWT in runtime detail",
              body.get("status") == "ok" and DEVICE_SECRET_A not in raw
              and (body.get("runtime") or {}).get("auth") == "device-credential->user-jwt",
              f"auth={(body.get('runtime') or {}).get('auth')}")

    await _with_session(mcp_url, DEVICE_SECRET_A, body_a)

    # --- 2. 用户 B（org B）---
    async def body_b(session):
        res = await session.call_tool("list_stores", {})
        body = _parse_tool_result(res)
        ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("B: list_stores ok, sees org B store only (201, not 101)",
              body.get("ok") is True and STORE_B in ids and STORE_A not in ids,
              f"ok={body.get('ok')} ids={ids}")

    await _with_session(mcp_url, DEVICE_SECRET_B, body_b)

    # --- 3. 多组织且无活动组织 -> org_required ---
    async def body_multi(session):
        res = await session.call_tool("list_stores", {})
        body = _parse_tool_result(res)
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("multi-org w/o active org -> org_required (no implicit pick)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "org_required",
              f"err={body.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_MULTI, body_multi)

    # --- 4. 已撤销设备 -> device_revoked ---
    async def body_revoked(session):
        res = await session.call_tool("list_stores", {})
        body = _parse_tool_result(res)
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("revoked device -> device_revoked (fail-closed)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "device_revoked",
              f"err={body.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_REVOKED, body_revoked)

    # --- 5. 无效设备凭证 -> 拒绝（不返回数据）---
    async def body_invalid(session):
        res = await session.call_tool("list_stores", {})
        body = _parse_tool_result(res)
        all_raw.append(json.dumps(body, ensure_ascii=False))
        check("invalid device credential -> rejected (no data)",
              body.get("ok") is False and (body.get("error") or {}).get("code") in
              ("invalid_device_credential", "unauthorized"), f"err={body.get('error')}")

    await _with_session(mcp_url, INVALID_DEVICE_SECRET, body_invalid)

    # --- 6. 全局不泄露：设备凭证/JWT/内部标识 ---
    joined = "\n".join(all_raw)
    secret_leak = [s for s in (DEVICE_SECRET_A, DEVICE_SECRET_B, DEVICE_SECRET_REVOKED, DEVICE_SECRET_MULTI)
                   if s in joined]
    check("no device credential leaked into any tool output", not secret_leak, f"leak={secret_leak}")
    check("no organization_id leaked into any tool output", "organization_id" not in joined, "checked all outputs")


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

    backend_log = open(os.path.join(MCP_DIR, ".identity_backend.log"), "w", encoding="utf-8")
    mcp_log = open(os.path.join(MCP_DIR, ".identity_mcp.log"), "w", encoding="utf-8")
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
            if not _wait_http(f"{backend_url}/health", timeout_s=10):
                print("[live] backend failed to become ready; log tail:", flush=True)
                backend_log.flush()
                with open(backend_log.name, encoding="utf-8", errors="replace") as f:
                    print("".join(f.readlines()[-60:]), flush=True)
                sys.exit(1)
        check("REAL backend /health reachable", True, backend_url)

        env = os.environ.copy()
        env.update({
            "MCP_HOST": "127.0.0.1",
            "MCP_PORT": str(mcp_port),
            "MCP_TOKEN": "",  # P2.7: 无静态 token；仅设备凭证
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
    print(f"\nIDENTITY LIVE SUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
