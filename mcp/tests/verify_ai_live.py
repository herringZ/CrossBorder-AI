"""P2.10-09 真实集成验证：MCP AI 工具 -> 真实后端分析/运营 REST API -> Service 层。

**多进程真实集成**（非 Fake）：
  1) 用 **backend venv** 启动真实 FastAPI 后端（``support/serve_biz_backend.py``：真实路由/Service，
     种子化内存 SQLite + 注入 MockShopeeClient；并开启 MockProvider 以演示 ai_insight/is_mock）。
  2) 用 **mcp venv** 启动真实 MCP Server（``python -m server.app``），``BIZ_API_BASE_URL`` 指向该后端。
  3) 用 MCP Python SDK 客户端（Streamable HTTP + 设备凭证）连接，先触发只读同步填充本地镜像，
     再调用 7 个 AI 工具，验证：真实后端分析（data_source=stats_api / data_as_of / is_mock）、
     订单金额按币种隔离、运营建议/报告、跨租户 403、多组织 org_required、禁用成员 403、无 secret 泄露。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_ai_live.py

退出码 0 仅当全部通过。真实 Shopee / MySQL8 / Redis / 真实 LLM = NOT VERIFIED（SQLite + Mock + MockProvider）。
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

MCP_TOKEN = ""  # per-device credential (P2.7-001)
STORE_A, STORE_B = 101, 201
ACCESS_TOKEN_PLAINTEXT = "MOCK_ACCESS_TOKEN_P26_006_NOT_REAL"
# Must match mcp/tests/support/serve_biz_backend.py
DEVICE_SECRET_A = "p27-dev-A-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_MULTI = "p27-dev-M-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_DISABLED = "p27-dev-D-0123456789abcdefghijABCDEFGHIJ"

MCP_PY = os.path.join(MCP_DIR, ".venv", "Scripts", "python.exe")
BACKEND_PY = os.path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")

results: list[tuple[str, bool, str]] = []
_leak_blobs: list[str] = []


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


async def _session_for(mcp_url: str, device: str):
    """Open a streamable HTTP MCP session authenticated by a device credential."""
    headers = {"Authorization": f"Bearer {device}"}
    http_client = httpx2.AsyncClient(headers=headers, timeout=60)
    cm = streamable_http_client(mcp_url, http_client=http_client)
    read, write = await cm.__aenter__()
    session = ClientSession(read, write)
    await session.__aenter__()
    await session.initialize()
    return cm, http_client, session


async def _close(cm, http_client, session):
    try:
        await session.__aexit__(None, None, None)
    except Exception:  # noqa: BLE001
        pass
    try:
        await cm.__aexit__(None, None, None)
    except Exception:  # noqa: BLE001
        pass
    try:
        await http_client.aclose()
    except Exception:  # noqa: BLE001
        pass


async def _run_checks(mcp_url: str) -> None:
    # tools/list discovery (device A)
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_A)
    try:
        tools = await session.list_tools()
        names = sorted(t.name for t in tools.tools)
        need = {"analyze_store_performance", "analyze_product_performance",
                "analyze_order_performance", "analyze_inventory_risk",
                "get_operation_suggestions", "generate_operation_report", "list_operation_reports"}
        check("LIVE tools/list exposes 7 AI tools", need.issubset(set(names)), f"names={names}")

        # Populate the local mirror via controlled read-only sync (products + orders).
        res = await session.call_tool("trigger_sync", {"store_id": STORE_A, "resource": "products", "wait": True})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        check("LIVE trigger_sync products (wait=True) ok", b.get("ok") is True,
              f"ok={b.get('ok')} status={(b.get('data') or {}).get('items',[{}])[0].get('status') if (b.get('data') or {}).get('items') else None}")
        res = await session.call_tool("trigger_sync", {"store_id": STORE_A, "resource": "orders", "wait": True})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        check("LIVE trigger_sync orders (wait=True) ok", b.get("ok") is True, f"ok={b.get('ok')}")

        # 1. analyze_store_performance -> real backend analytics/store
        res = await session.call_tool("analyze_store_performance", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        check("LIVE analyze_store_performance ok (real backend analytics/store)",
              b.get("ok") is True and d.get("data_source") == "stats_api"
              and d.get("as_of") and "is_mock" in d and isinstance(d.get("metrics"), dict),
              f"data_source={d.get('data_source')} as_of={d.get('as_of')} is_mock={d.get('is_mock')}")

        # 2. analyze_product_performance -> real backend analytics/product (metrics from stats)
        res = await session.call_tool("analyze_product_performance", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        check("LIVE analyze_product_performance ok (real backend analysis + findings/ai_insight)",
              b.get("ok") is True and d.get("analysis_type") == "product"
              and d.get("data_source") == "stats_api" and d.get("is_mock") is True
              and isinstance(d.get("metrics"), dict) and isinstance(d.get("findings"), list),
              f"analysis_type={d.get('analysis_type')} is_mock={d.get('is_mock')} metrics_keys={sorted((d.get('metrics') or {}))[:5]}")
        prod_total = (d.get("metrics") or {}).get("product.total")
        check("LIVE product metrics computed by backend stats (product.total >= 1 after sync)",
              isinstance(prod_total, int) and prod_total >= 1, f"product.total={prod_total}")

        # 3. analyze_order_performance -> real backend analytics/order (currency isolation)
        res = await session.call_tool("analyze_order_performance", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        abc = (d.get("metrics") or {}).get("order.amount_by_currency")
        currencies = sorted(x.get("currency") for x in (abc or []) if isinstance(x, dict))
        check("LIVE analyze_order_performance ok (real backend, data_source/is_mock)",
              b.get("ok") is True and d.get("analysis_type") == "order"
              and d.get("data_source") == "stats_api" and "is_mock" in d,
              f"analysis_type={d.get('analysis_type')} is_mock={d.get('is_mock')}")
        check("LIVE order amounts per-currency (list, never a cross-currency total)",
              isinstance(abc, list) and "total_amount" not in (d.get("metrics") or {}),
              f"currencies={currencies}")

        # 4. analyze_inventory_risk -> real backend analytics/inventory
        res = await session.call_tool("analyze_inventory_risk", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        check("LIVE analyze_inventory_risk ok (real backend, low-stock metrics)",
              b.get("ok") is True and d.get("analysis_type") == "inventory"
              and "inventory.low_stock_count" in (d.get("metrics") or {})
              and d.get("data_source") == "stats_api",
              f"low_stock={(d.get('metrics') or {}).get('inventory.low_stock_count')}")

        # 5. get_operation_suggestions -> real backend operation-suggestions
        res = await session.call_tool("get_operation_suggestions", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        check("LIVE get_operation_suggestions ok (real backend)",
              b.get("ok") is True and isinstance(d.get("items"), list)
              and d.get("data_source") == "operation_suggestions" and d.get("as_of"),
              f"n={len(d.get('items') or [])} data_source={d.get('data_source')}")

        # 6. generate_operation_report -> real backend operation-reports/generate
        res = await session.call_tool("generate_operation_report", {"report_type": "daily", "store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        check("LIVE generate_operation_report ok (real backend, ready/stale + data_source)",
              b.get("ok") is True and d.get("status") in ("ready", "stale")
              and d.get("data_source") == "stats_api" and "is_mock" in d,
              f"status={d.get('status')} data_source={d.get('data_source')}")

        # 7. list_operation_reports -> real backend operation-reports
        res = await session.call_tool("list_operation_reports", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        d = b.get("data") or {}
        check("LIVE list_operation_reports ok (real backend, >=1 report)",
              b.get("ok") is True and len(d.get("reports") or []) >= 1
              and d.get("data_source") == "operation_reports",
              f"n={len(d.get('reports') or [])}")

        # 8. cross-tenant store -> forbidden 403 (org A token, store 201 belongs org B)
        res = await session.call_tool("analyze_product_performance", {"store_id": STORE_B})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        check("LIVE cross-tenant store -> forbidden 403",
              b.get("ok") is False and (b.get("error") or {}).get("code") == "forbidden"
              and (b.get("error") or {}).get("http_status") == 403, f"err={b.get('error')}")
    finally:
        await _close(cm, hc, session)

    # 9. multi-org without active org -> org_required(409)
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_MULTI)
    try:
        res = await session.call_tool("analyze_product_performance", {"store_id": STORE_A})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        check("LIVE multi-org without active org -> org_required(409)",
              b.get("ok") is False and (b.get("error") or {}).get("code") == "org_required"
              and (b.get("error") or {}).get("http_status") == 409, f"err={b.get('error')}")
    finally:
        await _close(cm, hc, session)

    # 10. disabled member -> forbidden 403
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_DISABLED)
    try:
        res = await session.call_tool("get_operation_suggestions", {})
        b = _parse_tool_result(res); _leak_blobs.append(json.dumps(b, ensure_ascii=False))
        check("LIVE disabled member (no permission) -> forbidden 403",
              b.get("ok") is False and (b.get("error") or {}).get("code") == "forbidden"
              and (b.get("error") or {}).get("http_status") == 403, f"err={b.get('error')}")
    finally:
        await _close(cm, hc, session)

    # 11. no secret leak across all observed payloads
    blob = "\n".join(_leak_blobs)
    check("LIVE no access_token/secret/device-credential leaked to MCP client",
          ACCESS_TOKEN_PLAINTEXT not in blob and DEVICE_SECRET_A not in blob, "leak-check")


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
        print(f"mcp venv python missing: {MCP_PY}", file=sys.stderr); sys.exit(2)
    if not os.path.exists(BACKEND_PY):
        print(f"backend venv python missing: {BACKEND_PY}", file=sys.stderr); sys.exit(2)

    backend_port = _free_port()
    mcp_port = _free_port()
    backend_url = f"http://127.0.0.1:{backend_port}"
    mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"

    backend_log = open(os.path.join(MCP_DIR, ".ai_live_backend.log"), "w", encoding="utf-8")
    mcp_log = open(os.path.join(MCP_DIR, ".ai_live_mcp.log"), "w", encoding="utf-8")
    backend_proc = None
    mcp_proc = None
    try:
        print(f"[live] starting REAL backend (backend venv) on {backend_url}", flush=True)
        backend_env = os.environ.copy()
        backend_env.update({
            # Enable MockProvider so analysis produces ai_insight with is_mock=True (dev only).
            "LLM_ENABLED": "true", "LLM_PROVIDER_TYPE": "mock",
            "LLM_DEFAULT_PROVIDER_NAME": "mock",
        })
        backend_proc = subprocess.Popen(
            [BACKEND_PY, os.path.join(HERE, "support", "serve_biz_backend.py"),
             "--port", str(backend_port), "--secret", "p210-09-live-jwt-secret"],
            cwd=REPO, stdout=backend_log, stderr=subprocess.STDOUT, env=backend_env,
        )
        if not _wait_http(f"{backend_url}/health/live", timeout_s=120):
            print("[live] backend failed to become ready; log tail:", flush=True)
            backend_log.flush()
            with open(backend_log.name, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-50:]), flush=True)
            sys.exit(1)
        check("REAL backend /health/live reachable", True, backend_url)

        env = os.environ.copy()
        env.update({
            "MCP_HOST": "127.0.0.1", "MCP_PORT": str(mcp_port),
            "MCP_TOKEN": "", "MCP_LOG_LEVEL": "warning",
            "BIZ_API_BASE_URL": backend_url, "BIZ_API_TIMEOUT": "30",
            "PYTHONPATH": MCP_DIR, "PYTHONUTF8": "1",
        })
        env.pop("BIZ_API_TOKEN", None)
        print(f"[live] starting MCP server (mcp venv) on {mcp_url}", flush=True)
        mcp_proc = subprocess.Popen(
            [MCP_PY, "-m", "server.app"], cwd=MCP_DIR, env=env,
            stdout=mcp_log, stderr=subprocess.STDOUT,
        )
        if not _wait_http(f"http://127.0.0.1:{mcp_port}/health", timeout_s=90):
            print("[live] MCP server failed to become ready; log tail:", flush=True)
            mcp_log.flush()
            with open(mcp_log.name, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-50:]), flush=True)
            sys.exit(1)
        check("MCP server /health reachable", True, f"http://127.0.0.1:{mcp_port}/health")

        asyncio.run(_run_checks(mcp_url))
    finally:
        _terminate(mcp_proc, "MCP server")
        _terminate(backend_proc, "REAL backend")
        backend_log.close(); mcp_log.close()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nAI LIVE SUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
