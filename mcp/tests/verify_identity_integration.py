"""TASK-06 / P2.7 MCP ↔ DSH 用户级身份 — 端到端集成验证（多组织 / 无权限正确拒绝）。

多进程真实集成（非 Fake 工具层）：
  1) **backend venv** 启动真实后端（``serve_biz_backend.py``：真实路由 + 身份端点
     ``/api/v1/identity/mcp/token`` + SEC-1 成员实时校验 + L1 能力门控 + Store/Product/
     Order Service 层；种子化内存 SQLite + MockShopeeClient）。
  2) **mcp venv** 启动真实 MCP Server（``python -m server.app``），``BIZ_API_BASE_URL`` 指向 1)。
  3) 用 MCP Python SDK 客户端以**不同设备凭证**连接，验证 TASK-06 验收：

     A. **Agent 不传 org/user_id**：6 业务工具 schema 无 org/organization_id/user_id/device_id；
        传额外 org 参数不改变身份/租户。
     B. **MCP 从认证上下文解析**：设备凭证→短期用户 JWT（MCP 侧完成），非 Agent 输入。
     C. **Backend 再校验 Membership**：禁用成员的设备 -> 403（服务端成员实时校验拒绝）。
     D. **6 只读工具按用户 org 工作**：A(orgA) 只见 store101、B(orgB) 只见 store201；
        list_products/get_product/list_orders/get_order/get_inventory 均 ok。
     E. **工具输出不含 Secret、默认脱敏**：订单买家 PII 默认脱敏；无 access_token/secret/
        设备凭证/JWT/内部主键(organization_id/user_id/device_id)。
     F. **Mock/真实区分**：结果信封 ``mock=true`` + ``source=internal-business-api``（Mock 平台客户端）。
     G. **多组织**：多组织且无活动组织 -> org_required（不随便选）。
     H. **无权限**：跨租户 store -> 403；空 scope 店铺能力门控 -> 403 capability_not_supported（L1 fail-closed）。
     S. **P2.8-06 同步查询/受控触发**：trigger_sync 受控只读触发；list_sync_tasks/get_sync_task 按用户 org
        隔离（A/B 各见各 org 任务）；跨租户 trigger -> 403、跨租户 get -> 404；禁用成员/多组织/空 scope 正确拒绝。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_identity_integration.py

退出码 0 仅当全部通过。真实 Shopee / MySQL8 / Redis = NOT VERIFIED（SQLite + Mock）。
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
JWT_SECRET = "p27-task06-integration-jwt-secret"

# Must match mcp/tests/support/serve_biz_backend.py
DEVICE_SECRET_A = "p27-dev-A-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_B = "p27-dev-B-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_REVOKED = "p27-dev-R-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_MULTI = "p27-dev-M-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_C = "p27-dev-C-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_DISABLED = "p27-dev-D-0123456789abcdefghijABCDEFGHIJ"
INVALID_DEVICE_SECRET = "p27-dev-INVALID-0123456789abcdefghijABCDEFGHIJ"

STORE_A, STORE_B, STORE_C = 101, 201, 301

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


def _schema_props(tool) -> dict:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
    return (schema.get("properties") or {}) if isinstance(schema, dict) else {}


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


async def _with_session(mcp_url: str, credential: str | None, body):
    headers = {"Authorization": f"Bearer {credential}"} if credential else {}
    async with httpx2.AsyncClient(headers=headers, timeout=30) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await body(session)


async def _run_checks(mcp_url: str) -> None:
    raw_all: list[str] = []
    jobs: dict[str, int | None] = {}

    # 0. 未认证 -> 401
    async with httpx2.AsyncClient(timeout=10) as c:
        r = await c.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                         headers={"Accept": "application/json, text/event-stream",
                                  "Content-Type": "application/json"})
        check("0 未认证 -> /mcp 401（fail-closed）", r.status_code == 401, f"HTTP {r.status_code}")

    biz = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}

    # ---- A: Agent 不传 org/user_id + 6 工具按用户 org 工作 + E/F ----
    async def body_a(session):
        tools = await session.list_tools()
        names = sorted(t.name for t in tools.tools)
        check("A 工具发现：system_ping + 6 只读业务工具",
              biz.issubset(set(names)) and "system_ping" in names, f"tools={names}")
        leak = [t.name for t in tools.tools if t.name in biz
                and ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(_schema_props(t)))]
        check("A Agent 不传 org/user_id：6 工具 schema 无 org/user_id/device_id", not leak, f"leak={leak}")

        # D: list_stores 仅本 org
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("D A(orgA) 只见本组织店铺 101（不含 201/301）",
              body.get("ok") is True and STORE_A in ids and STORE_B not in ids and STORE_C not in ids,
              f"ids={ids}")

        # D: list_products (+E/F mock+source)
        body = _parse_tool_result(await session.call_tool("list_products", {"store_id": STORE_A, "page_size": 2}))
        items = (body.get("data") or {}).get("items") or []
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("D list_products 按 org 工作（items [1,2]）",
              body.get("ok") is True and [i.get("item_id") for i in items] == [1, 2], f"ids={[i.get('item_id') for i in items]}")
        check("F Mock/真实区分：信封 mock=true + source=internal-business-api",
              body.get("mock") is True and body.get("source") == "internal-business-api",
              f"mock={body.get('mock')} source={body.get('source')}")

        # D: get_product / list_orders / get_order / get_inventory
        gp = _parse_tool_result(await session.call_tool("get_product", {"store_id": STORE_A, "product_id": 1}))
        raw_all.append(json.dumps(gp, ensure_ascii=False))
        check("D get_product ok", gp.get("ok") is True and (gp.get("data") or {}).get("item_id") == 1,
              f"item_id={(gp.get('data') or {}).get('item_id')}")

        lo = _parse_tool_result(await session.call_tool("list_orders", {"store_id": STORE_A}))
        sns = [o.get("order_sn") for o in (lo.get("data") or {}).get("items", [])]
        raw_all.append(json.dumps(lo, ensure_ascii=False))
        check("D list_orders ok", lo.get("ok") is True and sns == ["SN1", "SN2"], f"sns={sns}")

        go = _parse_tool_result(await session.call_tool("get_order", {"store_id": STORE_A, "order_id": "SN1"}))
        raw = json.dumps(go, ensure_ascii=False)
        raw_all.append(raw)
        addr = (go.get("data") or {}).get("recipient_address") or {}
        check("E get_order ok + 买家 PII 默认脱敏（无明文）",
              go.get("ok") is True and addr.get("masked") is True
              and "Alice Real Name" not in raw and "0900000000" not in raw, f"masked={addr.get('masked')}")

        gi = _parse_tool_result(await session.call_tool("get_inventory", {"store_id": STORE_A, "item_id": 1}))
        raw_all.append(json.dumps(gi, ensure_ascii=False))
        check("D get_inventory ok", gi.get("ok") is True and (gi.get("data") or {}).get("item_id") == 1,
              f"data.item_id={(gi.get('data') or {}).get('item_id')}")

        # ---- P2.8-06: 同步查询按用户 org + 受控只读同步触发 ----
        trig = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_A, "resource": "products", "wait": True}))
        raw_all.append(json.dumps(trig, ensure_ascii=False))
        titems = (trig.get("data") or {}).get("items") or []
        ajob = titems[0] if titems else {}
        jobs["a"] = ajob.get("id")
        check("SYNC A trigger_sync(products, store 101) ok（真实后端受控只读同步）",
              trig.get("ok") is True and ajob.get("id") is not None and str(ajob.get("status") or "") != "",
              f"job={ajob.get('id')} status={ajob.get('status')} created={(ajob.get('stats') or {}).get('created')}")

        lst = _parse_tool_result(await session.call_tool("list_sync_tasks", {}))
        raw_all.append(json.dumps(lst, ensure_ascii=False))
        litms = (lst.get("data") or {}).get("items") or []
        a_ids = [j.get("id") for j in litms]
        a_stores = {j.get("store_id") for j in litms}
        check("SYNC list_sync_tasks 按用户 org（A 仅见本 org 任务，含刚触发任务）",
              lst.get("ok") is True and jobs["a"] in a_ids and a_stores <= {STORE_A},
              f"ids={a_ids} stores={sorted(x for x in a_stores if x is not None)}")

        gt = _parse_tool_result(await session.call_tool("get_sync_task", {"job_id": jobs["a"]}))
        raw_all.append(json.dumps(gt, ensure_ascii=False))
        check("SYNC get_sync_task ok + 输出无 organization_id",
              gt.get("ok") is True and (gt.get("data") or {}).get("id") == jobs["a"]
              and "organization_id" not in json.dumps(gt), f"id={(gt.get('data') or {}).get('id')}")

        # ---- P2.9-08: 业务统计（真实后端本地镜像；产品已同步）+ 跨租户拒绝 ----
        ov = _parse_tool_result(await session.call_tool("get_store_overview", {"store_id": STORE_A}))
        raw_all.append(json.dumps(ov, ensure_ascii=False))
        ovd = ov.get("data") or {}
        check("STATS A get_store_overview ok + data_source/last_sync_at + products synced",
              ov.get("ok") is True and ovd.get("data_source") == "local-mirror"
              and "last_sync_at" in ovd and (ovd.get("products") or {}).get("total") == 3,
              f"products.total={(ovd.get('products') or {}).get('total')} source={ovd.get('data_source')}")

        prs = _parse_tool_result(await session.call_tool("get_product_statistics", {"store_id": STORE_A}))
        raw_all.append(json.dumps(prs, ensure_ascii=False))
        prd = prs.get("data") or {}
        check("STATS A get_product_statistics ok (total=3 synced products)",
              prs.get("ok") is True and prd.get("total") == 3, f"total={prd.get('total')}")

        ors = _parse_tool_result(await session.call_tool("get_order_statistics", {"store_id": STORE_A}))
        raw_all.append(json.dumps(ors, ensure_ascii=False))
        ord_ = ors.get("data") or {}
        check("STATS A get_order_statistics ok + currency_isolation + amount_by_currency list",
              ors.get("ok") is True and ord_.get("currency_isolation") is True
              and isinstance(ord_.get("amount_by_currency"), list), f"abc={ord_.get('amount_by_currency')}")

        lss = _parse_tool_result(await session.call_tool("list_low_stock_items", {"store_id": STORE_A, "page_size": 5}))
        raw_all.append(json.dumps(lss, ensure_ascii=False))
        lsd = lss.get("data") or {}
        check("STATS A list_low_stock_items ok (paged, total int)",
              lss.get("ok") is True and isinstance((lsd.get("page") or {}).get("total"), int),
              f"page={lsd.get('page')}")

        xov = _parse_tool_result(await session.call_tool("get_store_overview", {"store_id": STORE_B}))
        raw_all.append(json.dumps(xov, ensure_ascii=False))
        check("STATS A 跨租户 store 201 -> 403 forbidden（org 隔离）",
              xov.get("ok") is False and (xov.get("error") or {}).get("code") == "forbidden",
              f"err={xov.get('error')}")

        ct = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_B, "resource": "products"}))
        raw_all.append(json.dumps(ct, ensure_ascii=False))
        check("SYNC 跨租户 trigger store 201 -> 403 forbidden（无 org 越权）",
              ct.get("ok") is False and (ct.get("error") or {}).get("code") == "forbidden"
              and (ct.get("error") or {}).get("http_status") == 403, f"err={ct.get('error')}")

        # A: 传额外 org 参数不改变身份/租户
        body = _parse_tool_result(await session.call_tool(
            "list_products", {"store_id": STORE_A, "org": "org-c", "organization_id": 3}))
        raw = json.dumps(body, ensure_ascii=False)
        raw_all.append(raw)
        ok_ignored = body.get("ok") is True and [i.get("item_id") for i in (body.get("data") or {}).get("items", [])] == [1, 2]
        rejected = body.get("ok") is False and (body.get("error") or {}).get("code") in ("validation_error", "invalid_request")
        check("A 传 org/organization_id 参数不改变身份/租户（且输出无 organization_id）",
              (ok_ignored or rejected) and "organization_id" not in raw,
              f"ignored={ok_ignored} rejected={rejected} err={body.get('error')}")

        # H: 跨租户 store -> 403
        body = _parse_tool_result(await session.call_tool("list_products", {"store_id": STORE_B}))
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("H 跨租户 store 201 -> 403 forbidden（无 org 越权）",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "forbidden"
              and (body.get("error") or {}).get("http_status") == 403, f"err={body.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_A, body_a)

    # ---- B: 另一用户不同 org -> 只本 org ----
    async def body_b(session):
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        ids = [it.get("id") for it in (body.get("data") or {}).get("items", [])]
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("D B(orgB) 只见本组织店铺 201（不含 101/301）",
              body.get("ok") is True and STORE_B in ids and STORE_A not in ids and STORE_C not in ids,
              f"ids={ids}")

        # P2.8-06: B 触发本 org 只读同步，并验证 sync 查询按 org 隔离（看不到 A 的任务）
        trig = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_B, "resource": "products", "wait": True}))
        raw_all.append(json.dumps(trig, ensure_ascii=False))
        titems = (trig.get("data") or {}).get("items") or []
        bjob = titems[0] if titems else {}
        jobs["b"] = bjob.get("id")
        check("SYNC B trigger_sync(store 201) ok", trig.get("ok") is True and bjob.get("id") is not None,
              f"job={bjob.get('id')} status={bjob.get('status')}")

        lst = _parse_tool_result(await session.call_tool("list_sync_tasks", {}))
        raw_all.append(json.dumps(lst, ensure_ascii=False))
        bitms = (lst.get("data") or {}).get("items") or []
        b_ids = [j.get("id") for j in bitms]
        b_stores = {j.get("store_id") for j in bitms}
        check("SYNC B list_sync_tasks 仅见本 org(store 201) 任务，看不到 A 的任务",
              lst.get("ok") is True and b_stores <= {STORE_B} and jobs.get("a") not in b_ids,
              f"ids={b_ids} stores={sorted(x for x in b_stores if x is not None)}")

        # ---- P2.9-08: B 统计按本 org（store 201 已同步）+ 跨租户拒绝 ----
        bps = _parse_tool_result(await session.call_tool("get_product_statistics", {"store_id": STORE_B}))
        raw_all.append(json.dumps(bps, ensure_ascii=False))
        bpd = bps.get("data") or {}
        check("STATS B get_product_statistics ok (total=3 in org B, isolated)",
              bps.get("ok") is True and bpd.get("total") == 3, f"total={bpd.get('total')}")

        bx = _parse_tool_result(await session.call_tool("get_store_overview", {"store_id": STORE_A}))
        raw_all.append(json.dumps(bx, ensure_ascii=False))
        check("STATS B 跨租户 store 101 -> 403 forbidden（org 隔离）",
              bx.get("ok") is False and (bx.get("error") or {}).get("code") == "forbidden",
              f"err={bx.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_B, body_b)

    # ---- P2.8-06: 跨租户读取他人任务 -> not_found（fail-closed）----
    async def body_a2(session):
        gt = _parse_tool_result(await session.call_tool("get_sync_task", {"job_id": jobs["b"]}))
        raw_all.append(json.dumps(gt, ensure_ascii=False))
        check("SYNC 跨租户 get_sync_task(org B 的任务) -> not_found（fail-closed）",
              gt.get("ok") is False and (gt.get("error") or {}).get("code") == "not_found"
              and (gt.get("error") or {}).get("http_status") == 404, f"job_b={jobs.get('b')} err={gt.get('error')}")

    if jobs.get("b") is not None:
        await _with_session(mcp_url, DEVICE_SECRET_A, body_a2)

    # ---- C: Backend 再校验 Membership —— 禁用成员 -> 403 ----
    async def body_disabled(session):
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("C 禁用成员设备 -> Backend 拒绝（403 forbidden，成员实时校验）",
              body.get("ok") is False and (body.get("error") or {}).get("http_status") == 403,
              f"err={body.get('error')}")
        # P2.8-06: 禁用成员看同步任务同样被拒（Backend 成员实时校验）
        sc = _parse_tool_result(await session.call_tool("list_sync_tasks", {}))
        raw_all.append(json.dumps(sc, ensure_ascii=False))
        check("SYNC 禁用成员 list_sync_tasks -> 403（成员实时校验）",
              sc.get("ok") is False and (sc.get("error") or {}).get("http_status") == 403, f"err={sc.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_DISABLED, body_disabled)

    # ---- H: 空 scope 店铺能力门控 -> 403 capability_not_supported（L1 fail-closed）----
    async def body_c(session):
        stores = _parse_tool_result(await session.call_tool("list_stores", {}))
        raw_all.append(json.dumps(stores, ensure_ascii=False))
        ids = [it.get("id") for it in (stores.get("data") or {}).get("items", [])]
        check("D C(orgC) list_stores ok（仅 301）", stores.get("ok") is True and ids == [STORE_C], f"ids={ids}")
        body = _parse_tool_result(await session.call_tool("list_products", {"store_id": STORE_C}))
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("H 空 scope 店铺 -> 403 capability_not_supported（无权限 fail-closed）",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "capability_not_supported"
              and (body.get("error") or {}).get("http_status") == 403, f"err={body.get('error')}")
        # P2.8-06: 空 scope 店铺触发同步 -> 任务 FAILED（能力门控 fail-closed，不误报成功）
        tj = _parse_tool_result(await session.call_tool("trigger_sync", {"store_id": STORE_C, "resource": "products", "wait": True}))
        raw_all.append(json.dumps(tj, ensure_ascii=False))
        tj_items = (tj.get("data") or {}).get("items") or []
        tjob = tj_items[0] if tj_items else {}
        check("SYNC 空 scope 店铺 trigger -> 任务 FAILED（能力门控 fail-closed，非 SUCCESS）",
              tj.get("ok") is True and str(tjob.get("status") or "").lower() == "failed" and bool(tjob.get("error")),
              f"status={tjob.get('status')} error={str(tjob.get('error'))[:60]}")

    await _with_session(mcp_url, DEVICE_SECRET_C, body_c)

    # ---- G: 多组织无活动组织 -> org_required ----
    async def body_multi(session):
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("G 多组织且无活动组织 -> org_required（不随便选）",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "org_required",
              f"err={body.get('error')}")
        # P2.8-06: 多组织无活动组织时同步查询同样要求先选组织（不随便选）
        sc = _parse_tool_result(await session.call_tool("list_sync_tasks", {}))
        raw_all.append(json.dumps(sc, ensure_ascii=False))
        check("SYNC 多组织无活动组织 list_sync_tasks -> org_required",
              sc.get("ok") is False and (sc.get("error") or {}).get("code") == "org_required", f"err={sc.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_MULTI, body_multi)

    # ---- 失效/无效拒绝 ----
    async def body_revoked(session):
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("失效撤销设备 -> device_revoked（fail-closed）",
              body.get("ok") is False and (body.get("error") or {}).get("code") == "device_revoked",
              f"err={body.get('error')}")

    await _with_session(mcp_url, DEVICE_SECRET_REVOKED, body_revoked)

    async def body_invalid(session):
        body = _parse_tool_result(await session.call_tool("list_stores", {}))
        raw_all.append(json.dumps(body, ensure_ascii=False))
        check("无效设备凭证 -> 拒绝（无数据）",
              body.get("ok") is False and (body.get("error") or {}).get("code") in
              ("invalid_device_credential", "unauthorized"), f"err={body.get('error')}")

    await _with_session(mcp_url, INVALID_DEVICE_SECRET, body_invalid)

    # ---- E: 全局无泄露 ----
    joined = "\n".join(raw_all)
    secret_leak = [s for s in (DEVICE_SECRET_A, DEVICE_SECRET_B, DEVICE_SECRET_C,
                               DEVICE_SECRET_DISABLED, DEVICE_SECRET_MULTI, DEVICE_SECRET_REVOKED)
                   if s in joined]
    check("E 任何工具输出均无设备凭证/JWT 泄露", not secret_leak, f"leak={secret_leak}")
    check("E 任何工具输出均无 organization_id/user_id/device_id",
          not any(k in joined for k in ("organization_id", "user_id", "device_id")),
          "checked all outputs")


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

    backend_log = open(os.path.join(MCP_DIR, ".task06_backend.log"), "w", encoding="utf-8")
    mcp_log = open(os.path.join(MCP_DIR, ".task06_mcp.log"), "w", encoding="utf-8")
    backend_proc = None
    mcp_proc = None
    try:
        print(f"[live] starting REAL backend (backend venv) on {backend_url}", flush=True)
        backend_proc = subprocess.Popen(
            [BACKEND_PY, os.path.join(HERE, "support", "serve_biz_backend.py"),
             "--port", str(backend_port), "--secret", JWT_SECRET],
            cwd=REPO, stdout=backend_log, stderr=subprocess.STDOUT,
        )
        if not _wait_http(f"{backend_url}/health/live", timeout_s=90) and not _wait_http(f"{backend_url}/health", timeout_s=10):
            print("[live] backend failed to become ready; log tail:", flush=True)
            backend_log.flush()
            with open(backend_log.name, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-60:]), flush=True)
            sys.exit(1)
        check("REAL backend /health reachable", True, backend_url)

        env = os.environ.copy()
        env.update({
            "MCP_HOST": "127.0.0.1", "MCP_PORT": str(mcp_port), "MCP_TOKEN": "",
            "MCP_LOG_LEVEL": "warning", "BIZ_API_BASE_URL": backend_url,
            "BIZ_API_TIMEOUT": "15", "PYTHONPATH": MCP_DIR, "PYTHONUTF8": "1",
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

        asyncio.run(_run_checks(mcp_url))
    finally:
        _terminate(mcp_proc, "MCP server")
        _terminate(backend_proc, "REAL backend")
        backend_log.close()
        mcp_log.close()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nTASK-06 INTEGRATION SUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
