"""TASK-06 / P2.12 — DSH/MCP 进程级验收（process-level, NOT GUI).

目的：以**真实进程**（真实 FastAPI 后端 + 真实 Remote MCP Server）做 MCP 进程级验收，覆盖
P2.12 TASK-06 验收矩阵：

    用户身份 / 组织 / 店铺概览 / 商品·订单·库存统计 / AI 分析 / 多轮 / 跨租户拒绝 /
    Token 失效 / MCP 异常 / LLM 不可用；并且：工具真调后端数据（不编造）、切组织不串。

**关键区分（不得混淆）**：
  * 本验收是 **进程级（MCP 协议 + 真实后端进程）**：证明 DSH 所用的 MCP `streamable-http`
    客户端栈能连接/发现/调用工具，且工具真调后端、按用户身份解析组织、跨租户 fail-closed、
    上游/身份不可用时结构化降级、LLM 不可用时如实降级（不编造）。
  * **DSH 桌面 GUI = NOT VERIFIED**：本机无桌面/无 DSH GUI，进程级通过 ≠ GUI 通过。
  * **真实 Shopee / 真实 MySQL8 / 真实 Redis / 真实 LLM = NOT VERIFIED**：本验收用内存 SQLite +
    MockShopeeClient + 无 LLM（LLM 不可用路径）。Mock 通过 ≠ 真实联调通过，已在文档如实标注。

**多进程真实集成（非 Fake 工具层）**：
  1) backend venv 启动真实后端 ``support/serve_biz_backend.py``（真实路由/Service + 身份端点
     ``POST /api/v1/identity/mcp/token`` + SEC-1 成员实时校验 + L1 能力门控；种子化内存 SQLite +
     注入 MockShopeeClient；**默认不开 LLM** -> 覆盖「LLM 不可用」）。
  2) mcp venv 启动真实 Remote MCP Server（``python -m server.app``），``BIZ_API_BASE_URL`` 指向 1)。
  3) 再启动一个指向**不可达后端**的 MCP Server，覆盖「MCP 异常 / 身份·上游不可用 -> 结构化降级」。
  4) 用 MCP Python SDK（Streamable HTTP + 设备凭证，与 DSH ``@deepseek-ai/dsh-mcp-client`` 同传输/协议）
     连接，逐项调用真实工具。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_task06_acceptance.py

退出码 0 仅当全部通过。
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
JWT_SECRET = "p212-task06-acceptance-jwt-secret"

# Must match mcp/tests/support/serve_biz_backend.py
DEVICE_SECRET_A = "p27-dev-A-0123456789abcdefghijABCDEFGHIJ"          # org A owner
DEVICE_SECRET_B = "p27-dev-B-0123456789abcdefghijABCDEFGHIJ"          # org B admin
DEVICE_SECRET_REVOKED = "p27-dev-R-0123456789abcdefghijABCDEFGHIJ"    # revoked
DEVICE_SECRET_MULTI = "p27-dev-M-0123456789abcdefghijABCDEFGHIJ"      # multi-org, no active org
DEVICE_SECRET_C = "p27-dev-C-0123456789abcdefghijABCDEFGHIJ"          # org C, empty scopes
DEVICE_SECRET_DISABLED = "p27-dev-D-0123456789abcdefghijABCDEFGHIJ"   # DISABLED membership
DEVICE_SECRET_EXPIRED = "p27-dev-X-0123456789abcdefghijABCDEFGHIJ"    # expired device credential
INVALID_DEVICE_SECRET = "p27-dev-INVALID-0123456789abcdefghijABCDEFGHIJ"

STORE_A, STORE_B, STORE_C = 101, 201, 301
BUSINESS_TOOLS = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}
STATS_TOOLS = {"get_store_overview", "get_product_statistics", "get_order_statistics", "list_low_stock_items"}
SYNC_TOOLS = {"list_sync_tasks", "get_sync_task", "trigger_sync"}
AI_TOOLS = {"analyze_store_performance", "analyze_product_performance", "analyze_order_performance",
            "analyze_inventory_risk", "get_operation_suggestions", "generate_operation_report",
            "list_operation_reports"}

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


def _schema_props(tool) -> dict:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
    return (schema.get("properties") or {}) if isinstance(schema, dict) else {}


def _is_error(res) -> bool:
    for n in ("isError", "is_error"):
        if hasattr(res, n):
            return bool(getattr(res, n))
    return False


def _forbidden_keys(obj) -> list[str]:
    found: list[str] = []

    def walk(v):
        if isinstance(v, dict):
            for k, vv in v.items():
                if k in ("organization_id", "organizationId", "org_id", "user_id", "device_id"):
                    found.append(k)
                walk(vv)
        elif isinstance(v, list):
            for vv in v:
                walk(vv)

    walk(obj)
    return found


async def _session_for(mcp_url: str, device: str):
    headers = {"Authorization": f"Bearer {device}"}
    http_client = httpx2.AsyncClient(headers=headers, timeout=60)
    cm = streamable_http_client(mcp_url, http_client=http_client)
    read, write = await cm.__aenter__()
    session = ClientSession(read, write)
    await session.__aenter__()
    await session.initialize()
    return cm, http_client, session


async def _close(cm, http_client, session):
    for fn in (
        lambda: session.__aexit__(None, None, None),
        lambda: cm.__aexit__(None, None, None),
        lambda: http_client.aclose(),
    ):
        try:
            await fn()
        except Exception:  # noqa: BLE001
            pass


async def _run_checks(mcp_url: str, dead_mcp_url: str) -> None:
    state: dict[str, object] = {}

    # =====================================================================
    # Phase 0 — HTTP 入口（健康/认证 fail-closed）
    # =====================================================================
    async with httpx2.AsyncClient(timeout=10) as c:
        r = await c.get(mcp_url.rsplit("/", 1)[0] + "/health")
        check("0.1 GET /health reachable without auth (200)", r.status_code == 200, f"HTTP {r.status_code}")
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        acc = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        r = await c.post(mcp_url, json=body, headers=acc)
        check("0.2 POST /mcp without credential -> 401 (fail-closed)", r.status_code == 401, f"HTTP {r.status_code}")
        # A non-device auth scheme is rejected at the entry guard. (A bogus *device-shaped* bearer may
        # pass the coarse entry filter by design, but it can NEVER read tenant data — the identity
        # exchange fails -> business tools rejected; see F.3 invalid_device_credential.)
        r = await c.post(mcp_url, json=body, headers={**acc, "Authorization": "Basic Zm9vOmJhcg=="})
        check("0.3 POST /mcp with non-device auth scheme -> 401 (fail-closed)", r.status_code == 401,
              f"HTTP {r.status_code}")

    # =====================================================================
    # Phase A1 — 设备 A（org A）：身份/组织/多轮/统计/AI/业务读/容错
    # =====================================================================
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_A)
    try:
        # --- 工具发现（21：system_ping + 13 只读业务/统计/同步 + 7 AI）---
        tools = await session.list_tools()
        names = sorted(t.name for t in tools.tools)
        need = {"system_ping"} | BUSINESS_TOOLS | STATS_TOOLS | SYNC_TOOLS | AI_TOOLS
        check("A.1 tools/list discovery = 21 tools (system_ping + 13 biz/stats/sync + 7 AI)",
              need.issubset(set(names)) and len(names) == 21, f"count={len(names)} missing={sorted(need - set(names))}")
        leak = [t.name for t in tools.tools if t.name in (BUSINESS_TOOLS | STATS_TOOLS | SYNC_TOOLS | AI_TOOLS)
                and ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(_schema_props(t)))]
        check("A.2 no tool schema exposes org/organization_id/user_id/device_id (identity from credential)",
              not leak, f"leak={leak}")

        # --- 用户身份 / 组织：A 只见 org A 的 store 101 ---
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
        check("A.3 identity->org resolved server-side: A(orgA) sees only store 101 (not 201/301)",
              body.get("ok") is True and STORE_A in ids and STORE_B not in ids and STORE_C not in ids, f"ids={ids}")
        check("A.4 envelope: source=internal-business-api (real backend served the data)",
              body.get("source") == "internal-business-api",
              f"source={body.get('source')}")

        # --- 多轮：同一 session 连续调用，数据一致性（真实后端、不编造）---
        trig_p = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_A, "resource": "products", "wait": True}))
        _leak_blobs.append(json.dumps(trig_p, ensure_ascii=False))
        pitems = (trig_p.get("data") or {}).get("items") or []
        state["job_a"] = (pitems[0] or {}).get("id") if pitems else None
        check("A.5 multi-turn[1] trigger_sync products (store 101) via real backend",
              trig_p.get("ok") is True and state["job_a"] is not None, f"job_a={state['job_a']}")

        trig_o = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_A, "resource": "orders", "wait": True}))
        _leak_blobs.append(json.dumps(trig_o, ensure_ascii=False))
        check("A.6 multi-turn[2] trigger_sync orders (store 101) via real backend", trig_o.get("ok") is True,
              f"ok={trig_o.get('ok')}")

        ov = _parse_tool_result(await session.call_tool("get_store_overview", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(ov, ensure_ascii=False))
        ovd = ov.get("data") or {}
        ov_total = (ovd.get("products") or {}).get("total")
        check("A.7 multi-turn[3] get_store_overview: data_source=local-mirror + last_sync_at + products.total=3",
              ov.get("ok") is True and ovd.get("data_source") == "local-mirror"
              and "last_sync_at" in ovd and ov_total == 3, f"products.total={ov_total} source={ovd.get('data_source')}")

        ps = _parse_tool_result(await session.call_tool("get_product_statistics", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(ps, ensure_ascii=False))
        psd = ps.get("data") or {}
        state["product_total"] = psd.get("total")
        check("A.8 multi-turn[4] get_product_statistics total=3 (consistent with overview)",
              ps.get("ok") is True and psd.get("total") == 3 and psd.get("total") == ov_total, f"total={psd.get('total')}")

        os_ = _parse_tool_result(await session.call_tool("get_order_statistics", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(os_, ensure_ascii=False))
        osd = os_.get("data") or {}
        abc = osd.get("amount_by_currency")
        check("A.9 get_order_statistics: currency_isolation=true, amount_by_currency is per-currency list",
              os_.get("ok") is True and osd.get("currency_isolation") is True and isinstance(abc, list),
              f"currency_isolation={osd.get('currency_isolation')} abc={abc}")

        lss = _parse_tool_result(await session.call_tool("list_low_stock_items", {"store_id": STORE_A, "page_size": 5}))
        _leak_blobs.append(json.dumps(lss, ensure_ascii=False))
        lsd = lss.get("data") or {}
        check("A.10 list_low_stock_items: paged; total int (unset thresholds not falsely flagged)",
              lss.get("ok") is True and isinstance((lsd.get("page") or {}).get("total"), int),
              f"page={lsd.get('page')}")

        # --- 业务读（商品/订单/库存；PII 脱敏）---
        lp = _parse_tool_result(await session.call_tool("list_products", {"store_id": STORE_A, "page_size": 2}))
        _leak_blobs.append(json.dumps(lp, ensure_ascii=False))
        pids = [i.get("item_id") for i in (lp.get("data") or {}).get("items", [])]
        check("A.11 list_products (org A): items [1,2] + mock bubble surfaced (Mock client != real)",
              lp.get("ok") is True and pids == [1, 2] and lp.get("mock") is True,
              f"ids={pids} mock={lp.get('mock')}")

        gp = _parse_tool_result(await session.call_tool("get_product", {"store_id": STORE_A, "product_id": 1}))
        _leak_blobs.append(json.dumps(gp, ensure_ascii=False))
        check("A.12 get_product item 1 ok", gp.get("ok") is True and (gp.get("data") or {}).get("item_id") == 1,
              f"item_id={(gp.get('data') or {}).get('item_id')}")

        lo = _parse_tool_result(await session.call_tool("list_orders", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(lo, ensure_ascii=False))
        sns = [o.get("order_sn") for o in (lo.get("data") or {}).get("items", [])]
        check("A.13 list_orders: SN1,SN2", lo.get("ok") is True and sns == ["SN1", "SN2"], f"sns={sns}")

        go = _parse_tool_result(await session.call_tool("get_order", {"store_id": STORE_A, "order_id": "SN1"}))
        raw_go = json.dumps(go, ensure_ascii=False)
        _leak_blobs.append(raw_go)
        addr = (go.get("data") or {}).get("recipient_address") or {}
        check("A.14 get_order: buyer PII masked by default (no plaintext)",
              go.get("ok") is True and addr.get("masked") is True
              and "Alice Real Name" not in raw_go and "0900000000" not in raw_go, f"masked={addr.get('masked')}")

        gi = _parse_tool_result(await session.call_tool("get_inventory", {"store_id": STORE_A, "item_id": 1}))
        _leak_blobs.append(json.dumps(gi, ensure_ascii=False))
        check("A.15 get_inventory item 1 ok", gi.get("ok") is True and (gi.get("data") or {}).get("item_id") == 1,
              f"item_id={(gi.get('data') or {}).get('item_id')}")

        # --- AI 分析（真实后端 metrics；LLM 不可用 -> 如实降级，不编造）---
        asp = _parse_tool_result(await session.call_tool("analyze_store_performance", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(asp, ensure_ascii=False))
        aspd = asp.get("data") or {}
        check("A.16 analyze_store_performance: data_source=stats_api + metrics (pure backend aggregate)",
              asp.get("ok") is True and aspd.get("data_source") == "stats_api" and isinstance(aspd.get("metrics"), dict),
              f"data_source={aspd.get('data_source')}")

        app = _parse_tool_result(await session.call_tool("analyze_product_performance", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(app, ensure_ascii=False))
        appd = app.get("data") or {}
        ai_metrics = appd.get("metrics") or {}
        ai_total = ai_metrics.get("product.total")
        lims = " | ".join(str(x) for x in (appd.get("limitations") or []))
        warns = " | ".join(str(x) for x in (appd.get("warnings") or []))
        check("A.17 analyze_product_performance: analysis_type=product, data_source=stats_api, findings list",
              app.get("ok") is True and appd.get("analysis_type") == "product"
              and appd.get("data_source") == "stats_api" and isinstance(appd.get("findings"), list),
              f"analysis_type={appd.get('analysis_type')} findings={len(appd.get('findings') or [])}")
        check("A.18 [NO FABRICATION] AI product metric == backend stats total (3) (metrics from backend, not invented)",
              ai_total == state["product_total"] == 3, f"ai.product.total={ai_total} backend.total={state['product_total']}")
        check("A.19 [LLM UNAVAILABLE] ai_insight=None + limitations carry NOT VERIFIED (honest degrade, no narrative)",
              appd.get("ai_insight") is None and "NOT VERIFIED" in lims,
              f"ai_insight={appd.get('ai_insight')} is_mock={appd.get('is_mock')} warn_hit={'不可用' in warns or 'unavailable' in warns.lower()}")
        check("A.20 [LLM UNAVAILABLE] is_mock=False (no LLM/narrative claimed) — no fake 'real model' assertion",
              appd.get("is_mock") is False, f"is_mock={appd.get('is_mock')}")

        aop = _parse_tool_result(await session.call_tool("analyze_order_performance", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(aop, ensure_ascii=False))
        aopd = aop.get("data") or {}
        aop_abc = (aopd.get("metrics") or {}).get("order.amount_by_currency")
        check("A.21 analyze_order_performance: analysis_type=order, amounts per-currency list (never summed)",
              aop.get("ok") is True and aopd.get("analysis_type") == "order" and isinstance(aop_abc, list)
              and "total_amount" not in (aopd.get("metrics") or {}), f"abc={aop_abc}")

        air = _parse_tool_result(await session.call_tool("analyze_inventory_risk", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(air, ensure_ascii=False))
        aird = air.get("data") or {}
        check("A.22 analyze_inventory_risk: analysis_type=inventory, low-stock metric present",
              air.get("ok") is True and aird.get("analysis_type") == "inventory"
              and "inventory.low_stock_count" in (aird.get("metrics") or {}),
              f"low_stock={(aird.get('metrics') or {}).get('inventory.low_stock_count')}")

        gsug = _parse_tool_result(await session.call_tool("get_operation_suggestions", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(gsug, ensure_ascii=False))
        gd = gsug.get("data") or {}
        check("A.23 get_operation_suggestions: items list + data_source=operation_suggestions",
              gsug.get("ok") is True and isinstance(gd.get("items"), list)
              and gd.get("data_source") == "operation_suggestions", f"n={len(gd.get('items') or [])}")

        greport = _parse_tool_result(await session.call_tool("generate_operation_report", {"report_type": "daily", "store_id": STORE_A}))
        _leak_blobs.append(json.dumps(greport, ensure_ascii=False))
        grd = greport.get("data") or {}
        check("A.24 generate_operation_report: status ready/stale, data_source=stats_api (report record only)",
              greport.get("ok") is True and grd.get("status") in ("ready", "stale")
              and grd.get("data_source") == "stats_api", f"status={grd.get('status')}")

        lreport = _parse_tool_result(await session.call_tool("list_operation_reports", {"store_id": STORE_A}))
        _leak_blobs.append(json.dumps(lreport, ensure_ascii=False))
        lrd = lreport.get("data") or {}
        check("A.25 list_operation_reports: reports list >=1 (persisted)", lreport.get("ok") is True
              and len(lrd.get("reports") or []) >= 1, f"n={len(lrd.get('reports') or [])}")

        # --- 切组织不串：伪造 org 参数一律无效（身份来自凭证）---
        spoof = _parse_tool_result(await session.call_tool(
            "list_products", {"store_id": STORE_A, "org": "org-c", "organization_id": 3}))
        raw_spoof = json.dumps(spoof, ensure_ascii=False)
        _leak_blobs.append(raw_spoof)
        spoof_ids = [i.get("item_id") for i in (spoof.get("data") or {}).get("items", [])]
        ignored = spoof.get("ok") is True and spoof_ids == [1, 2]
        rejected = spoof.get("ok") is False and (spoof.get("error") or {}).get("code") in ("validation_error", "invalid_request")
        check("A.26 [ORG SWITCH] spoofed org/organization_id params do NOT change tenant (ignored/rejected) & no leak",
              (ignored or rejected) and "organization_id" not in raw_spoof,
              f"ignored={ignored} rejected={rejected}")

        # --- 多轮容错：工具错误不破坏会话（错误后继续成功）---
        err1 = _parse_tool_result(await session.call_tool("get_product", {"store_id": STORE_A, "product_id": 999}))
        _leak_blobs.append(json.dumps(err1, ensure_ascii=False))
        after = _parse_tool_result(await session.call_tool("list_stores", {}))
        check("A.27 [MCP resilience] tool error (get_product 999 -> not_found) then session still works (list_stores ok)",
              err1.get("ok") is False and (err1.get("error") or {}).get("code") == "not_found"
              and after.get("ok") is True, f"err={(err1.get('error') or {}).get('code')} after_ok={after.get('ok')}")

        # --- 跨租户拒绝（同 session）：store B 的列表/统计/分析全部 403 ---
        for tool, args, label in [
            ("list_products", {"store_id": STORE_B}, "A.28"),
            ("get_store_overview", {"store_id": STORE_B}, "A.29"),
            ("analyze_product_performance", {"store_id": STORE_B}, "A.30"),
        ]:
            b = _parse_tool_result(await session.call_tool(tool, args))
            _leak_blobs.append(json.dumps(b, ensure_ascii=False))
            e = b.get("error") or {}
            check(f"{label} cross-tenant {tool}(store 201) -> 403 forbidden (org isolation, no cross-tenant query)",
                  b.get("ok") is False and e.get("code") == "forbidden" and e.get("http_status") == 403, f"err={e}")
    finally:
        await _close(cm, hc, session)

    # =====================================================================
    # Phase B — 设备 B（org B）：隔离 + 产生 job_b（供跨租户 get_sync_task 测试）
    # =====================================================================
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_B)
    try:
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
        check("B.1 B(orgB) sees only store 201 (not 101/301)", body.get("ok") is True and STORE_B in ids
              and STORE_A not in ids and STORE_C not in ids, f"ids={ids}")
        trig = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_B, "resource": "products", "wait": True}))
        _leak_blobs.append(json.dumps(trig, ensure_ascii=False))
        titems = (trig.get("data") or {}).get("items") or []
        state["job_b"] = (titems[0] or {}).get("id") if titems else None
        check("B.2 B trigger_sync(store 201) ok -> job_b", trig.get("ok") is True and state["job_b"] is not None,
              f"job_b={state['job_b']}")
        lst = _parse_tool_result(await session.call_tool("list_sync_tasks", {}))
        _leak_blobs.append(json.dumps(lst, ensure_ascii=False))
        b_stores = {j.get("store_id") for j in ((lst.get("data") or {}).get("items") or [])}
        b_ids = [j.get("id") for j in ((lst.get("data") or {}).get("items") or [])]
        check("B.3 B list_sync_tasks: only org B jobs (store 201), cannot see A's job",
              lst.get("ok") is True and b_stores <= {STORE_B} and state.get("job_a") not in b_ids,
              f"ids={b_ids} stores={sorted(x for x in b_stores if x is not None)}")
    finally:
        await _close(cm, hc, session)

    # A2 — 跨租户读取他人任务 -> not_found（fail-closed）
    if state.get("job_b") is not None:
        cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_A)
        try:
            gt = _parse_tool_result(await session.call_tool("get_sync_task", {"job_id": state["job_b"]}))
            _leak_blobs.append(json.dumps(gt, ensure_ascii=False))
            e = gt.get("error") or {}
            check("C.1 A get_sync_task(org B job) -> not_found 404 (cross-tenant read fail-closed)",
                  gt.get("ok") is False and e.get("code") == "not_found" and e.get("http_status") == 404, f"err={e}")
        finally:
            await _close(cm, hc, session)

    # =====================================================================
    # Phase D — 多组织无活动组织 -> org_required（不随便选/不串）
    # =====================================================================
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_MULTI)
    try:
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        check("D.1 multi-org without active org -> org_required (409, never auto-pick)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "org_required"
              and (body.get("error") or {}).get("http_status") == 409, f"err={body.get('error')}")
    finally:
        await _close(cm, hc, session)

    # =====================================================================
    # Phase E — 禁用成员 / 空 scope 能力门控 -> 403（服务端实时校验）
    # =====================================================================
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_DISABLED)
    try:
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        check("E.1 disabled member -> Backend rejects 403 (server-side membership check)",
              body.get("ok") is False and (body.get("error") or {}).get("http_status") == 403, f"err={body.get('error')}")
    finally:
        await _close(cm, hc, session)

    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_C)
    try:
        body = _parse_tool_result(await session.call_tool("list_products", {"store_id": STORE_C}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        check("E.2 empty-scope store -> 403 capability_not_supported (L1 fail-closed)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "capability_not_supported"
              and (body.get("error") or {}).get("http_status") == 403, f"err={body.get('error')}")
    finally:
        await _close(cm, hc, session)

    # =====================================================================
    # Phase F — Token 失效（过期/撤销/无效凭证 -> fail-closed，无数据）
    # =====================================================================
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_EXPIRED)
    try:
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        check("F.1 [TOKEN EXPIRY] expired device credential -> device_expired (401, fail-closed, no data)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "device_expired"
              and (body.get("error") or {}).get("http_status") == 401, f"err={body.get('error')}")
    finally:
        await _close(cm, hc, session)

    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_REVOKED)
    try:
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        check("F.2 [TOKEN INVALID] revoked device -> device_revoked (fail-closed, no data)",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "device_revoked", f"err={body.get('error')}")
    finally:
        await _close(cm, hc, session)

    cm, hc, session = await _session_for(mcp_url, INVALID_DEVICE_SECRET)
    try:
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        _leak_blobs.append(json.dumps(body, ensure_ascii=False))
        check("F.3 invalid device credential -> rejected (invalid_device_credential/unauthorized), no data",
              body.get("ok") is False and (body.get("error") or {}).get("code") in
              ("invalid_device_credential", "unauthorized"), f"err={body.get('error')}")
    finally:
        await _close(cm, hc, session)

    # =====================================================================
    # Phase G — MCP 异常：未知工具 / 畸形 JSON-RPC / 参数校验错误
    # =====================================================================
    cm, hc, session = await _session_for(mcp_url, DEVICE_SECRET_A)
    try:
        bad = await session.call_tool("does_not_exist", {})
        check("G.1 unknown tool -> isError (abnormal return, no crash)", _is_error(bad),
              f"isError={_is_error(bad)}")
        # 参数校验：store_id 非法类型/越界 -> 参数校验错误（isError 或结构化错误），服务不崩
        try:
            badarg = await session.call_tool("list_products", {"store_id": -5})
            ok_badarg = _is_error(badarg)
            txt = json.dumps(_parse_tool_result(badarg), ensure_ascii=False)
            ok_badarg = ok_badarg or ("error" in txt.lower())
        except Exception as exc:  # noqa: BLE001 - SDK 层参数校验异常也可接受
            ok_badarg = True
            txt = type(exc).__name__
        check("G.2 invalid tool argument (store_id=-5) -> validation error (no crash)", ok_badarg, f"{txt[:120]}")
        after = _parse_tool_result(await session.call_tool("system_ping", {}))
        check("G.3 server still responsive after errors (system_ping ok)", after.get("status") == "ok" or after.get("ok") is True,
              f"ping={json.dumps(after)[:80]}")
    finally:
        await _close(cm, hc, session)

    async with httpx2.AsyncClient(timeout=10) as c:
        r = await c.post(mcp_url, content=b"{not valid json",
                         headers={"Authorization": f"Bearer {DEVICE_SECRET_A}",
                                  "Content-Type": "application/json",
                                  "Accept": "application/json, text/event-stream"})
        ok = (r.status_code >= 400) or ("-32700" in r.text) or ("error" in r.text.lower())
        check("G.4 malformed JSON-RPC body -> error response (no crash)", ok, f"HTTP {r.status_code} {r.text[:100]}")

    # =====================================================================
    # Phase H — 上游/身份服务不可达（MCP 异常）：结构化降级，服务不崩
    # =====================================================================
    cm, hc, session = await _session_for(dead_mcp_url, DEVICE_SECRET_A)
    try:
        tools = await session.list_tools()
        has_tools = any(t.name == "system_ping" for t in tools.tools)
        check("H.1 [upstream down] MCP server still serves protocol (tools/list works)", has_tools,
              f"count={len(tools.tools)}")
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        e = body.get("error") or {}
        check("H.2 [upstream down] tool returns STRUCTURED error (identity_unavailable/timeout), no crash",
              body.get("ok") is False and e.get("code") in
              ("identity_unavailable", "identity_timeout", "upstream_unavailable", "upstream_timeout"),
              f"err={e}")
        ping = _parse_tool_result(await session.call_tool("system_ping", {}))
        check("H.3 [upstream down] server still responsive after upstream failure (system_ping ok)",
              ping.get("status") == "ok" or ping.get("ok") is True, f"ping={json.dumps(ping)[:80]}")
    finally:
        await _close(cm, hc, session)

    # =====================================================================
    # Phase I — 全局无 secret / 内部标识泄露
    # =====================================================================
    joined = "\n".join(_leak_blobs)
    secret_leak = [s for s in (DEVICE_SECRET_A, DEVICE_SECRET_B, DEVICE_SECRET_C, DEVICE_SECRET_DISABLED,
                               DEVICE_SECRET_MULTI, DEVICE_SECRET_REVOKED, DEVICE_SECRET_EXPIRED,
                               "MOCK_ACCESS_TOKEN_P26_006_NOT_REAL") if s in joined]
    check("I.1 no device credential / access_token / JWT leaked to MCP client", not secret_leak, f"leak={secret_leak}")
    check("I.2 no organization_id/user_id/device_id in any tool output (defense-in-depth redaction)",
          not any(k in joined for k in ("organization_id", "user_id", "device_id")), "checked all outputs")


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


def _tail(path: str, n: int = 40) -> str:
    """Return an ASCII-safe tail of a (possibly non-UTF8 / GBK-unprintable) log for diagnostics."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = "".join(f.readlines()[-n:])
    except Exception:  # noqa: BLE001
        return ""
    return txt.encode("ascii", "replace").decode("ascii")


def _start_mcp(port: int, backend_url: str, log_path: str) -> subprocess.Popen:
    env = os.environ.copy()
    env.update({
        "MCP_HOST": "127.0.0.1", "MCP_PORT": str(port), "MCP_TOKEN": "",
        "MCP_LOG_LEVEL": "warning", "BIZ_API_BASE_URL": backend_url,
        "BIZ_API_TIMEOUT": "8", "BIZ_IDENTITY_TIMEOUT": "4",
        "PYTHONPATH": MCP_DIR, "PYTHONUTF8": "1",
    })
    env.pop("BIZ_API_TOKEN", None)
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen([MCP_PY, "-m", "server.app"], cwd=MCP_DIR, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    proc._log_handle = log  # type: ignore[attr-defined]
    return proc


def main() -> None:
    if not os.path.exists(MCP_PY):
        print(f"mcp venv python missing: {MCP_PY}", file=sys.stderr); sys.exit(2)
    if not os.path.exists(BACKEND_PY):
        print(f"backend venv python missing: {BACKEND_PY}", file=sys.stderr); sys.exit(2)

    mcp_port = _free_port()
    dead_mcp_port = _free_port()
    backend_url = ""
    dead_backend_port = _free_port()  # nothing will listen here
    dead_backend_url = f"http://127.0.0.1:{dead_backend_port}"
    mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"
    dead_mcp_url = f"http://127.0.0.1:{dead_mcp_port}/mcp"

    backend_log = open(os.path.join(MCP_DIR, ".task06_backend.log"), "w", encoding="utf-8")
    backend_proc = None
    mcp_proc = None
    dead_mcp_proc = None
    try:
        # Boot the REAL backend with retries: another teammate may be mid-editing backend
        # source in this shared workspace, so a transient import error must not fail acceptance.
        backend_ready = False
        for attempt in range(1, 4):
            backend_port = _free_port()
            backend_url = f"http://127.0.0.1:{backend_port}"
            print(f"[live] starting REAL backend (attempt {attempt}) on {backend_url} "
                  f"(LLM disabled -> LLM-unavailable case)", flush=True)
            backend_proc = subprocess.Popen(
                [BACKEND_PY, os.path.join(HERE, "support", "serve_biz_backend.py"),
                 "--port", str(backend_port), "--secret", JWT_SECRET],
                cwd=REPO, stdout=backend_log, stderr=subprocess.STDOUT,
            )
            if _wait_http(f"{backend_url}/health/live", timeout_s=120) or _wait_http(f"{backend_url}/health", timeout_s=15):
                backend_ready = True
                break
            print(f"[live] backend attempt {attempt} failed; tail:\n" + _tail(backend_log.name, 40), flush=True)
            _terminate(backend_proc, f"backend attempt {attempt}")
            backend_proc = None
            backend_log.flush()
            time.sleep(2)
        if not backend_ready:
            print("[live] backend failed to become ready after retries", flush=True)
            sys.exit(1)
        check("BOOT.1 REAL backend reachable", True, backend_url)

        print(f"[live] starting MCP server on {mcp_url}", flush=True)
        mcp_proc = _start_mcp(mcp_port, backend_url, os.path.join(MCP_DIR, ".task06_mcp.log"))
        if not _wait_http(f"http://127.0.0.1:{mcp_port}/health", timeout_s=90):
            print("[live] MCP server failed to become ready", flush=True)
            sys.exit(1)
        check("BOOT.2 MCP server reachable", True, f"http://127.0.0.1:{mcp_port}/health")

        print(f"[live] starting 2nd MCP server (unreachable backend {dead_backend_url}) on {dead_mcp_url}", flush=True)
        dead_mcp_proc = _start_mcp(dead_mcp_port, dead_backend_url, os.path.join(MCP_DIR, ".task06_mcp_dead.log"))
        if not _wait_http(f"http://127.0.0.1:{dead_mcp_port}/health", timeout_s=90):
            print("[live] 2nd MCP server failed to become ready", flush=True)
            sys.exit(1)
        check("BOOT.3 2nd MCP server (unreachable backend) reachable", True, f"http://127.0.0.1:{dead_mcp_port}/health")

        asyncio.run(_run_checks(mcp_url, dead_mcp_url))
    finally:
        _terminate(dead_mcp_proc, "2nd MCP server (dead backend)")
        _terminate(mcp_proc, "MCP server")
        _terminate(backend_proc, "REAL backend")
        backend_log.close()
        for p in (mcp_proc, dead_mcp_proc):
            lh = getattr(p, "_log_handle", None) if p else None
            try:
                if lh:
                    lh.close()
            except Exception:  # noqa: BLE001
                pass

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nTASK-06 ACCEPTANCE SUMMARY {passed}/{total} checks passed", flush=True)
    print("DSH_GUI = NOT VERIFIED (no desktop; process-level != GUI)", flush=True)
    print("REAL_SHOPEE / REAL_MySQL8 / REAL_Redis / REAL_LLM = NOT VERIFIED (SQLite + MockShopee + no LLM)", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
