"""P2.7-001 / P2.6-006 只读业务工具 — 契约测试（Fake 内部 API + Fake 身份端点，无需真实后端/DB）。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_biz_tools.py

用一个标准库 http.server 起的 **Fake 内部服务**（同一进程内既是 Fake 身份端点
``POST /api/v1/identity/mcp/token``，也是 Fake 业务后端 ``/api/v1/...``）驱动
``server.biz_tools`` 的 6 个工具函数，验证（P2.7-001 用户级身份）：

  1. 工具用**设备凭证**（来自 ctx.headers）经 Fake 身份端点换成用户 JWT，再以 Bearer 调业务 API
  2. list_stores / list_products / get_product / list_orders / get_order / get_inventory 正常结构化返回
  3. 分页 mock 标记上浮；统一信封 {ok,tool,request_id,source,data}
  4. 统一错误：403 forbidden / 404 not_found / 500 / 超时 upstream_timeout
  5. 订单买家 PII 默认脱敏（无明文）
  6. 请求追踪：每次上游调用带 X-Request-Id；信封 request_id 与之一致
  7. 组织隔离：工具**从不**发送 org 参数（org 由后端 SEC-1 依用户身份解析）
  8. fail-closed：无设备凭证 -> unauthorized（不发起任何上游）；无效凭证 -> 拒绝
  9. 数据最小暴露：响应剔除 organization_id/user_id/device_id；不含设备凭证/JWT 明文
 10. 只读 & 无绕过：注册工具含 6 业务 + system_ping（P2.8-06 另含 3 同步工具）；无 write/execute/sql 等；
     业务工具输入 schema 不含 org/organization_id/user_id 参数

退出码 0 仅当全部通过。真实后端集成见 ``verify_identity_live.py``。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
MCP_DIR = os.path.abspath(os.path.join(HERE, ".."))
if MCP_DIR not in sys.path:
    sys.path.insert(0, MCP_DIR)

FAKE_TOKEN = "test-user-jwt-token"
VALID_CRED = "fake-device-credential-0123456789ABCDEF"
INVALID_CRED = "invalid-device-credential-0123456789ABCDEF"
SLOW_SECONDS = 0.6

BODY_PRODUCT_LIST = {
    "items": [
        {"item_id": 1, "item_status": "NORMAL", "item_name": "T-Shirt", "tag": None, "update_time": 1700000000},
        {"item_id": 2, "item_status": "NORMAL", "item_name": "Cap", "tag": None, "update_time": 1700000001},
    ],
    "page": {"more": True, "next_cursor": None, "next_offset": 2, "total_count": 2, "mock": True},
}
BODY_ORDER_LIST = {
    "items": [{"order_sn": "SN1", "order_status": "READY_TO_SHIP"}, {"order_sn": "SN2", "order_status": "COMPLETED"}],
    "page": {"more": False, "next_cursor": None, "next_offset": None, "total_count": 2, "mock": True},
}


class FakeServer(BaseHTTPRequestHandler):
    server_version = "FakeServer/1.1"

    def log_message(self, *args):  # silence
        pass

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    # ---- Fake 身份端点 ----
    def do_POST(self) -> None:  # noqa: N802
        state = self.server.state  # type: ignore[attr-defined]
        parsed = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        state.requests.append(
            {"path": parsed.path, "query": {}, "method": "POST",
             "headers": {k.lower(): v for k, v in self.headers.items()}}
        )
        if parsed.path == "/api/v1/identity/mcp/token":
            auth = self.headers.get("Authorization", "")
            cred = auth[len("Device "):].strip() if auth.startswith("Device ") else ""
            if cred == VALID_CRED:
                self._json(200, {
                    "access_token": FAKE_TOKEN, "token_type": "Bearer", "expires_in": 900,
                    "user": {"user_ref": "usr_fake", "email": "u@example.com"},
                    "active_org": {"org_ref": "org-a", "name": "Org A", "role": "owner"},
                    "orgs": [{"org_ref": "org-a", "name": "Org A", "role": "owner", "status": "active"}],
                    "device_ref": "dev_fake_a",
                })
                return
            self._json(401, {"detail": "设备凭证无效", "code": "invalid_device_credential"})
            return
        self._json(404, {"detail": "not found", "code": "not_found"})

    # ---- Fake 业务后端 ----
    def do_GET(self) -> None:  # noqa: N802
        state = self.server.state  # type: ignore[attr-defined]
        parsed = urlsplit(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        query = parse_qs(parsed.query)
        state.requests.append(
            {"path": parsed.path, "query": query, "method": "GET",
             "headers": {k.lower(): v for k, v in self.headers.items()}}
        )

        if parsed.path == "/health":
            self._json(200, {"status": "ok"})
            return

        if self.headers.get("Authorization", "") != f"Bearer {state.token}":
            self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
            return

        if parts[:3] == ["api", "v1", "stores"]:
            rest = parts[3:]
            if not rest:  # /api/v1/stores  (含 organization_id 以验证 MCP 侧剔除)
                self._json(
                    200,
                    {
                        "items": [
                            {
                                "id": 101,
                                "organization_id": 1,
                                "platform": "shopee",
                                "name": "S A",
                                "external_store_id": "9001",
                                "region": "TW",
                                "status": "authorized",
                            }
                        ],
                        "total": 1,
                    },
                )
                return
            store_id = rest[0]
            if store_id == "403":
                self._json(403, {"detail": "forbidden", "code": "forbidden"})
                return
            if store_id == "404":
                self._json(404, {"detail": "店铺不存在", "code": "not_found"})
                return
            if store_id == "500":
                self._json(500, {"detail": "boom", "code": "server_error"})
                return
            if store_id == "599":  # slow -> client timeout
                time.sleep(SLOW_SECONDS)
                self._json(200, {"items": [], "page": {"more": False, "mock": True}})
                return

            resource = rest[1] if len(rest) > 1 else None
            if resource == "products":
                if len(rest) >= 3:
                    pid = rest[2]
                    if pid == "999":
                        self._json(404, {"detail": "商品不存在", "code": "not_found"})
                        return
                    self._json(
                        200,
                        {
                            "item_id": int(pid),
                            "category_id": 7,
                            "item_name": "T-Shirt",
                            "item_sku": "TS-1",
                            "item_status": "NORMAL",
                            "user_id": 424242,  # 内部标识，MCP 侧应剔除
                            "has_model": False,
                            "stock_info_v2": {"summary_info": {"total_available_stock": 5}},
                        },
                    )
                    return
                self._json(200, BODY_PRODUCT_LIST)
                return
            if resource == "orders":
                if len(rest) >= 3:
                    oid = rest[2]
                    if oid == "MISSING":
                        self._json(404, {"detail": "订单不存在", "code": "not_found"})
                        return
                    self._json(
                        200,
                        {
                            "order_sn": oid,
                            "order_status": "READY_TO_SHIP",
                            "currency": "TWD",
                            "total_amount": 100.0,
                            "create_time": 1700000000,
                            "update_time": 1700000100,
                            "item_list": [{"item_id": 1, "item_name": "T-Shirt", "quantity_purchased": 2}],
                            "package_list": [],
                            "recipient_address": {
                                "name": "***MASKED***",
                                "phone": "***MASKED***",
                                "full_address": "***MASKED***",
                                "masked": True,
                            },
                        },
                    )
                    return
                self._json(200, BODY_ORDER_LIST)
                return
            if resource == "inventory":
                item = rest[2] if len(rest) > 2 else "1"
                self._json(
                    200,
                    {
                        "item_id": int(item),
                        "model_id": None,
                        "item_status": "NORMAL",
                        "model_status": None,
                        "available": 5,
                        "reserved": 1,
                    },
                )
                return

        self._json(404, {"detail": "not found", "code": "not_found"})


_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    _results.append((name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


def ctx_with(cred: str | None) -> SimpleNamespace:
    """构造带 Authorization 头的 Fake MCP Context（模拟 SDK 注入的 ctx.headers）。"""
    headers = {"Authorization": f"Bearer {cred}"} if cred else {}
    return SimpleNamespace(headers=headers)


def _all_headers_have_request_id(state: SimpleNamespace) -> bool:
    return all("x-request-id" in r["headers"] for r in state.requests)


def _no_org_query(state: SimpleNamespace) -> bool:
    for r in state.requests:
        keys = {k.lower() for k in r.get("query", {})}
        if {"org", "organization_id", "org_id", "user_id"} & keys:
            return False
    return True


def _contains_forbidden_key(obj) -> list[str]:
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


def _enumerate_tools(mcp) -> list:
    tm = getattr(mcp, "_tool_manager", None)
    if tm is None:
        return []
    tools = getattr(tm, "_tools", None)
    if isinstance(tools, dict):
        return list(tools.values())
    if isinstance(tools, (list, tuple)):
        return list(tools)
    return []


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
    server.state = SimpleNamespace(token=FAKE_TOKEN, requests=[])  # type: ignore[attr-defined]
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    os.environ["BIZ_API_BASE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["BIZ_API_TIMEOUT"] = "0.3"  # shorter than SLOW_SECONDS to force timeout
    os.environ.pop("BIZ_API_TOKEN", None)  # P2.7: no fixed service credential

    # Import after env is set; reset identity provider so it reads the fake base URL.
    from server import biz_tools
    from server.identity import reset_identity_provider_for_tests

    reset_identity_provider_for_tests()

    ctx = ctx_with(VALID_CRED)
    try:
        # 1. list_stores (+ redaction of organization_id)
        r = await biz_tools.list_stores(ctx=ctx)
        check("list_stores ok + tenant-scoped items", r.get("ok") is True and r["data"].get("total") == 1,
              f"ok={r.get('ok')} tool={r.get('tool')} req={r.get('request_id')}")
        check("list_stores output redacts organization_id",
              not _contains_forbidden_key(r.get("data")) and "organization_id" not in json.dumps(r),
              f"forbidden={_contains_forbidden_key(r.get('data'))}")

        # 2. list_products (+ mock bubble + envelope)
        r = await biz_tools.list_products(ctx=ctx, store_id=101, page_size=2)
        items = (r.get("data") or {}).get("items") or []
        check("list_products ok + envelope + mock bubble",
              r.get("ok") is True and [i["item_id"] for i in items] == [1, 2] and r.get("mock") is True
              and r.get("source") == "internal-business-api",
              f"ids={[i['item_id'] for i in items]} mock={r.get('mock')}")

        # 3. forbidden 403
        r = await biz_tools.list_products(ctx=ctx, store_id=403)
        check("list_products 403 -> forbidden", r.get("ok") is False and r["error"]["code"] == "forbidden"
              and r["error"]["http_status"] == 403, f"err={r.get('error')}")

        # 4. store not found 404
        r = await biz_tools.list_products(ctx=ctx, store_id=404)
        check("list_products 404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found"
              and r["error"]["http_status"] == 404, f"err={r.get('error')}")

        # 5. get_product ok (+ user_id redaction)
        r = await biz_tools.get_product(ctx=ctx, store_id=101, product_id=1)
        check("get_product ok", r.get("ok") is True and r["data"].get("item_id") == 1,
              f"item_id={(r.get('data') or {}).get('item_id')}")
        check("get_product output redacts user_id",
              "user_id" not in json.dumps(r) and not _contains_forbidden_key(r.get("data")),
              f"forbidden={_contains_forbidden_key(r.get('data'))}")

        # 6. get_product 404
        r = await biz_tools.get_product(ctx=ctx, store_id=101, product_id=999)
        check("get_product 404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found",
              f"err={r.get('error')}")

        # 7. list_orders
        r = await biz_tools.list_orders(ctx=ctx, store_id=101)
        orders = (r.get("data") or {}).get("items") or []
        check("list_orders ok", r.get("ok") is True and [o["order_sn"] for o in orders] == ["SN1", "SN2"],
              f"sns={[o['order_sn'] for o in orders]}")

        # 8. get_order PII masked (no plaintext)
        r = await biz_tools.get_order(ctx=ctx, store_id=101, order_id="SN1")
        blob = json.dumps(r, ensure_ascii=False)
        addr = (r.get("data") or {}).get("recipient_address") or {}
        check("get_order ok + PII masked + no plaintext",
              r.get("ok") is True and addr.get("masked") is True and "Alice" not in blob and "0900000000" not in blob,
              f"masked={addr.get('masked')} name={addr.get('name')}")

        # 9. get_order missing 404
        r = await biz_tools.get_order(ctx=ctx, store_id=101, order_id="MISSING")
        check("get_order 404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found",
              f"err={r.get('error')}")

        # 10. get_inventory
        r = await biz_tools.get_inventory(ctx=ctx, store_id=101, item_id=1)
        check("get_inventory ok", r.get("ok") is True and r["data"].get("available") == 5,
              f"available={(r.get('data') or {}).get('available')}")

        # 11. timeout -> upstream_timeout (504)
        r = await biz_tools.list_products(ctx=ctx, store_id=599)
        check("timeout -> upstream_timeout (504)", r.get("ok") is False
              and r["error"]["code"] == "upstream_timeout" and r["error"]["http_status"] == 504,
              f"err={r.get('error')}")

        # 12. upstream 500 -> preserves backend code + status
        r = await biz_tools.list_products(ctx=ctx, store_id=500)
        check("upstream 500 -> error surfaced (no fake success)", r.get("ok") is False
              and r["error"]["http_status"] == 500, f"err={r.get('error')}")

        # 13. tracing: every upstream request carried X-Request-Id
        check("every upstream request carries X-Request-Id (tracing)", _all_headers_have_request_id(server.state),
              f"n={len(server.state.requests)}")

        # 14. org isolation: never send org/user_id in query
        check("no org/organization_id/user_id sent upstream (org via user identity)", _no_org_query(server.state))

        # 15. envelope request_id equals an actual X-Request-Id sent
        r = await biz_tools.list_stores(ctx=ctx)
        sent_ids = {req["headers"].get("x-request-id") for req in server.state.requests}
        check("envelope request_id matches an X-Request-Id sent upstream", r.get("request_id") in sent_ids,
              f"req={r.get('request_id')}")

        # 16. fail-closed: no device credential -> unauthorized, no upstream call
        before = len(server.state.requests)
        r = await biz_tools.list_stores(ctx=ctx_with(None))
        after = len(server.state.requests)
        check("missing device credential -> unauthorized (fail-closed, no upstream call)",
              r.get("ok") is False and r["error"]["code"] == "unauthorized" and after == before,
              f"err={r.get('error')} upstream_calls={after - before}")

        # 17. invalid device credential -> rejected by identity endpoint (no business call)
        before = len(server.state.requests)
        r = await biz_tools.list_stores(ctx=ctx_with(INVALID_CRED))
        biz_calls = [x for x in server.state.requests[before:] if x["path"].startswith("/api/v1/stores")]
        check("invalid device credential -> rejected (no business call)",
              r.get("ok") is False and r["error"]["code"] in ("invalid_device_credential", "unauthorized")
              and len(biz_calls) == 0, f"err={r.get('error')} biz_calls={len(biz_calls)}")

        # 18. device credential / JWT never leak into tool output
        r = await biz_tools.list_stores(ctx=ctx)
        blob = json.dumps(r)
        check("device credential & user JWT never leak into output",
              VALID_CRED not in blob and FAKE_TOKEN not in blob, "leak-check")

        # 19. read-only registry: 7 tools incl. 6 biz; no write/execute/sql
        from server.app import mcp

        tools = _enumerate_tools(mcp)
        names = [getattr(t, "name", "?") for t in tools]
        biz_names = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}
        check("registry exposes 6 biz tools + system_ping", biz_names.issubset(set(names)) and "system_ping" in names,
              f"tools={sorted(names)}")
        forbidden = [n for n in names if any(x in n.lower() for x in ("write", "delete", "execute", "sql", "shell", "run_", "http_"))]
        check("no write/execute/sql/http tools registered (read-only, no bypass)", not forbidden,
              f"forbidden={forbidden}")

        # 20. no org/user_id/device_id param in any biz tool input schema
        leak = []
        for t in tools:
            if getattr(t, "name", None) in biz_names:
                schema = getattr(t, "parameters", None) or {}
                props = (schema.get("properties") or {}).keys() if isinstance(schema, dict) else []
                if {"org", "organization_id", "org_id", "user_id", "device_id"} & set(props):
                    leak.append(t.name)
        check("no biz tool input schema exposes org/organization_id/user_id/device_id", not leak, f"leak={leak}")

    finally:
        server.shutdown()
        server.server_close()
        os.environ.pop("BIZ_API_TIMEOUT", None)

    passed = sum(1 for _, ok, _ in _results if ok)
    total = len(_results)
    print(f"\nSUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    asyncio.run(main())
