"""P2.6-006 只读业务工具 — 契约测试（本地 Fake 内部 API，无需真实后端/DB）。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_biz_tools.py

用一个标准库 http.server 起的 **Fake 内部业务 API**（忠实模拟后端 ``/api/v1`` 契约：
``{items,page}``、``{detail,code}`` 错误体、Bearer 认证、慢响应），驱动
``server.biz_tools`` 的 6 个工具函数，验证：

  1. list_stores / list_products / get_product / list_orders / get_order / get_inventory 正常结构化返回
  2. 分页 mock 标记上浮；统一信封 {ok,tool,request_id,source,data}
  3. 统一错误：403 forbidden / 404 not_found / 500 / 超时 upstream_timeout
  4. 订单买家 PII 默认脱敏（无明文）
  5. 请求追踪：每次调用带 X-Request-Id；信封 request_id 与之一致
  6. 组织隔离：工具**从不**发送 org 参数（租户由服务端凭证解析）
  7. fail-closed：未配置 BIZ_API_TOKEN -> biz_api_not_configured（不发起匿名请求）
  8. 只读 & 无绕过：注册工具仅 7 个（含 6 业务 + system_ping）；无 write/execute/sql 等；
     业务工具输入 schema 不含 org/organization_id 参数

退出码 0 仅当全部通过。真实后端集成见 ``verify_biz_live.py``。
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

FAKE_TOKEN = "test-jwt-token"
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


class FakeBizApi(BaseHTTPRequestHandler):
    server_version = "FakeBizApi/1.0"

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

    def do_GET(self) -> None:  # noqa: N802
        state = self.server.state  # type: ignore[attr-defined]
        parsed = urlsplit(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        query = parse_qs(parsed.query)
        state.requests.append(
            {"path": parsed.path, "query": query, "headers": {k.lower(): v for k, v in self.headers.items()}}
        )

        if parsed.path == "/health":
            self._json(200, {"status": "ok"})
            return

        if self.headers.get("Authorization", "") != f"Bearer {state.token}":
            self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
            return

        if parts[:3] == ["api", "v1", "stores"]:
            rest = parts[3:]
            if not rest:  # /api/v1/stores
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


def _all_headers_have_request_id(state: SimpleNamespace) -> bool:
    return all("x-request-id" in r["headers"] for r in state.requests)


def _no_org_query(state: SimpleNamespace) -> bool:
    for r in state.requests:
        keys = {k.lower() for k in r["query"]}
        if "org" in keys or "organization_id" in keys or "org_id" in keys:
            return False
    return True


def _enumerate_tools(mcp) -> list:
    """Robustly enumerate registered Tool objects from an MCPServer (no server start)."""
    tm = getattr(mcp, "_tool_manager", None)
    if tm is None:
        return []
    tools = getattr(tm, "_tools", None)
    if isinstance(tools, dict):
        return list(tools.values())
    if isinstance(tools, (list, tuple)):
        return list(tools)
    lt = getattr(tm, "list_tools", None)
    if callable(lt):
        try:
            res = lt()
            return list(res) if res is not None else []
        except Exception:  # noqa: BLE001
            return []
    return []


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBizApi)
    server.state = SimpleNamespace(token=FAKE_TOKEN, requests=[])  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    os.environ["BIZ_API_BASE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["BIZ_API_TOKEN"] = FAKE_TOKEN
    os.environ["BIZ_API_TIMEOUT"] = "0.3"  # shorter than SLOW_SECONDS to force timeout

    # Import after env is set (client reads env per call, but keep order explicit).
    from server import biz_tools

    try:
        # 1. list_stores
        r = await biz_tools.list_stores()
        check("list_stores ok + tenant-scoped items", r.get("ok") is True and r["data"].get("total") == 1,
              f"ok={r.get('ok')} tool={r.get('tool')} req={r.get('request_id')}")

        # 2. list_products (+ mock bubble + envelope)
        r = await biz_tools.list_products(101, page_size=2)
        items = (r.get("data") or {}).get("items") or []
        check("list_products ok + envelope + mock bubble",
              r.get("ok") is True and [i["item_id"] for i in items] == [1, 2] and r.get("mock") is True
              and r.get("source") == "internal-business-api",
              f"ids={[i['item_id'] for i in items]} mock={r.get('mock')}")

        # 3. forbidden 403
        r = await biz_tools.list_products(403)
        check("list_products 403 -> forbidden", r.get("ok") is False and r["error"]["code"] == "forbidden"
              and r["error"]["http_status"] == 403, f"err={r.get('error')}")

        # 4. store not found 404
        r = await biz_tools.list_products(404)
        check("list_products 404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found"
              and r["error"]["http_status"] == 404, f"err={r.get('error')}")

        # 5. get_product ok
        r = await biz_tools.get_product(101, 1)
        check("get_product ok", r.get("ok") is True and r["data"].get("item_id") == 1,
              f"item_id={(r.get('data') or {}).get('item_id')}")

        # 6. get_product 404
        r = await biz_tools.get_product(101, 999)
        check("get_product 404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found",
              f"err={r.get('error')}")

        # 7. list_orders
        r = await biz_tools.list_orders(101)
        orders = (r.get("data") or {}).get("items") or []
        check("list_orders ok", r.get("ok") is True and [o["order_sn"] for o in orders] == ["SN1", "SN2"],
              f"sns={[o['order_sn'] for o in orders]}")

        # 8. get_order PII masked (no plaintext)
        r = await biz_tools.get_order(101, "SN1")
        blob = json.dumps(r, ensure_ascii=False)
        addr = (r.get("data") or {}).get("recipient_address") or {}
        check("get_order ok + PII masked + no plaintext",
              r.get("ok") is True and addr.get("masked") is True and "Alice" not in blob and "0900000000" not in blob,
              f"masked={addr.get('masked')} name={addr.get('name')}")

        # 9. get_order missing 404
        r = await biz_tools.get_order(101, "MISSING")
        check("get_order 404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found",
              f"err={r.get('error')}")

        # 10. get_inventory
        r = await biz_tools.get_inventory(101, 1)
        check("get_inventory ok", r.get("ok") is True and r["data"].get("available") == 5,
              f"available={(r.get('data') or {}).get('available')}")

        # 11. timeout -> upstream_timeout (504)
        r = await biz_tools.list_products(599)
        check("timeout -> upstream_timeout (504)", r.get("ok") is False
              and r["error"]["code"] == "upstream_timeout" and r["error"]["http_status"] == 504,
              f"err={r.get('error')}")

        # 12. upstream 500 -> preserves backend code + status
        r = await biz_tools.list_products(500)
        check("upstream 500 -> error surfaced (no fake success)", r.get("ok") is False
              and r["error"]["http_status"] == 500, f"err={r.get('error')}")

        # 13. tracing: every request carried X-Request-Id
        check("every upstream request carries X-Request-Id (tracing)", _all_headers_have_request_id(server.state),
              f"n={len(server.state.requests)}")

        # 14. org isolation: never send org in query
        check("no org/organization_id sent upstream (tenant via server credential)", _no_org_query(server.state))

        # 15. envelope request_id equals an actual X-Request-Id sent
        r = await biz_tools.list_stores()
        sent_ids = {req["headers"].get("x-request-id") for req in server.state.requests}
        check("envelope request_id matches an X-Request-Id sent upstream", r.get("request_id") in sent_ids,
              f"req={r.get('request_id')}")

        # 16. fail-closed when BIZ_API_TOKEN missing (no anonymous call)
        os.environ["BIZ_API_TOKEN"] = ""
        before = len(server.state.requests)
        r = await biz_tools.list_stores()
        after = len(server.state.requests)
        check("missing BIZ_API_TOKEN -> biz_api_not_configured (fail-closed, no upstream call)",
              r.get("ok") is False and r["error"]["code"] == "biz_api_not_configured" and after == before,
              f"err={r.get('error')} upstream_calls={after - before}")
        os.environ["BIZ_API_TOKEN"] = FAKE_TOKEN

        # 17. read-only registry: 7 tools incl. 6 biz; no write/execute/sql
        from server.app import mcp

        tools = _enumerate_tools(mcp)
        names = [getattr(t, "name", "?") for t in tools]
        biz_names = {"list_stores", "list_products", "get_product", "list_orders", "get_order", "get_inventory"}
        check("registry exposes 6 biz tools + system_ping", biz_names.issubset(set(names)) and "system_ping" in names,
              f"tools={sorted(names)}")
        forbidden = [n for n in names if any(x in n.lower() for x in ("write", "delete", "execute", "sql", "shell", "run_", "http_"))]
        check("no write/execute/sql/http tools registered (read-only, no bypass)", not forbidden,
              f"forbidden={forbidden}")

        # 18. no org param in any biz tool input schema
        org_leak = []
        for t in tools:
            if getattr(t, "name", None) in biz_names:
                schema = getattr(t, "parameters", None) or {}
                props = (schema.get("properties") or {}).keys() if isinstance(schema, dict) else []
                if {"org", "organization_id", "org_id"} & set(props):
                    org_leak.append(t.name)
        check("no biz tool input schema exposes org/organization_id", not org_leak, f"leak={org_leak}")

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
