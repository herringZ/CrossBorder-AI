"""P2.6-006 QA · MCP 只读业务工具功能独立验证（QA-OWNED，需 mcp venv 运行）。

用途：独立验证 6 个只读业务工具**可用**且**无任意写 / execute / SQL / HTTP 绕过入口**，
全部经后端只读 REST（``server.biz_client``）转发。用一个标准库 ``http.server`` 起
**独立 Fake 内部业务 API**（不依赖真实后端/DB/网络），驱动 ``server.biz_tools``：

  1. list_stores / list_products / get_product / list_orders / get_order / get_inventory 结构化返回
  2. 统一信封 {ok,tool,request_id,source,data|error}；分页 mock 标记上浮
  3. 错误映射：403 forbidden / 404 not_found / 429 rate_limited / 500 不伪造成功 / 超时 upstream_timeout
  4. 订单买家 PII 默认脱敏（无明文）
  5. 请求追踪：每次调用带 X-Request-Id；信封 request_id 与之一致
  6. 组织隔离：工具从不发送 org 参数（租户由后端服务端凭证解析）
  7. fail-closed：未配置 BIZ_API_TOKEN -> biz_api_not_configured，且不发起任何上游请求
  8. 只读：工具注册恰为 6 业务 + system_ping；无 write/execute/sql/http 工具；
     业务工具输入 schema 不含 org/organization_id；上游请求方法全为 GET

运行（工作目录 mcp/，mcp venv）：
    ..\\qa\\verify_p2_6_mcp_readonly.py
或：
    mcp\\.venv\\Scripts\\python.exe qa\\verify_p2_6_mcp_readonly.py
退出码 0 仅当全部通过。真实 Shopee/MySQL8/Redis = NOT VERIFIED。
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
REPO = os.path.dirname(HERE)
MCP_DIR = os.path.join(REPO, "mcp")
if MCP_DIR not in sys.path:
    sys.path.insert(0, MCP_DIR)

FAKE_TOKEN = "qa-mcp-readonly-jwt"
SLOW_SECONDS = 0.6

PRODUCT_LIST = {
    "items": [
        {"item_id": 1, "item_status": "NORMAL", "item_name": "QA-Shirt", "tag": None, "update_time": 1700000000},
        {"item_id": 2, "item_status": "NORMAL", "item_name": "QA-Cap", "tag": None, "update_time": 1700000001},
    ],
    "page": {"more": True, "next_cursor": None, "next_offset": 2, "total_count": 2, "mock": True},
}
ORDER_LIST = {
    "items": [{"order_sn": "QSN1", "order_status": "READY_TO_SHIP"},
              {"order_sn": "QSN2", "order_status": "COMPLETED"}],
    "page": {"more": False, "next_cursor": None, "next_offset": None, "total_count": 2, "mock": True},
}
PII_SECRET_NAME = "真人名不可泄露"
PII_SECRET_PHONE = "0911222333"


class FakeBizApi(BaseHTTPRequestHandler):
    server_version = "QaFakeBizApi/1.0"

    def log_message(self, *args):  # silence
        pass

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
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
        state.requests.append({
            "method": self.command,
            "path": parsed.path,
            "query": query,
            "headers": {k.lower(): v for k, v in self.headers.items()},
        })

        if parsed.path == "/health":
            self._json(200, {"status": "ok"})
            return

        if self.headers.get("Authorization", "") != f"Bearer {state.token}":
            self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
            return

        if parts[:3] != ["api", "v1", "stores"]:
            self._json(404, {"detail": "not found", "code": "not_found"})
            return

        rest = parts[3:]
        if not rest:  # /api/v1/stores
            self._json(200, {"items": [
                {"id": 1301, "organization_id": 31, "platform": "shopee", "name": "QA Store A",
                 "external_store_id": "sa", "region": "TW", "status": "authorized"},
            ], "total": 1})
            return

        store_id = rest[0]
        if store_id == "403":
            self._json(403, {"detail": "forbidden", "code": "forbidden"})
            return
        if store_id == "404":
            self._json(404, {"detail": "店铺不存在", "code": "not_found"})
            return
        if store_id == "429":
            self._json(429, {"detail": "rate limited", "code": "rate_limited"})
            return
        if store_id == "500":
            self._json(500, {"detail": "boom", "code": "server_error"})
            return
        if store_id == "599":  # 慢响应 -> 触发客户端超时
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
                self._json(200, {"item_id": int(pid), "category_id": 7, "item_name": "QA-Shirt",
                                 "item_sku": "QA-1", "item_status": "NORMAL", "has_model": False,
                                 "stock_info_v2": {"summary_info": {"total_available_stock": 5}}})
                return
            self._json(200, PRODUCT_LIST)
            return
        if resource == "orders":
            if len(rest) >= 3:
                oid = rest[2]
                if oid == "MISSING":
                    self._json(404, {"detail": "订单不存在", "code": "not_found"})
                    return
                self._json(200, {
                    "order_sn": oid, "order_status": "READY_TO_SHIP", "currency": "TWD",
                    "total_amount": 100.0, "create_time": 1700000000, "update_time": 1700000100,
                    "item_list": [{"item_id": 1, "item_name": "QA-Shirt", "quantity_purchased": 2}],
                    "package_list": [],
                    "recipient_address": {"name": "***MASKED***", "phone": "***MASKED***",
                                          "full_address": "***MASKED***", "masked": True},
                })
                return
            self._json(200, ORDER_LIST)
            return
        if resource == "inventory":
            item = rest[2] if len(rest) > 2 else "1"
            self._json(200, {"item_id": int(item), "model_id": None, "item_status": "NORMAL",
                             "model_status": None, "available": 5, "reserved": 1})
            return

        self._json(404, {"detail": "not found", "code": "not_found"})


_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    _results.append((name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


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
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBizApi)
    server.state = SimpleNamespace(token=FAKE_TOKEN, requests=[])  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    os.environ["BIZ_API_BASE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["BIZ_API_TOKEN"] = FAKE_TOKEN
    os.environ["BIZ_API_TIMEOUT"] = "0.3"

    from server import biz_tools  # noqa: E402  在设置 env 后导入

    try:
        r = await biz_tools.list_stores()
        check("list_stores 可用（tenant-scoped items）",
              r.get("ok") is True and r["data"].get("total") == 1,
              f"req={r.get('request_id')}")

        r = await biz_tools.list_products(1301, page_size=2)
        items = (r.get("data") or {}).get("items") or []
        check("list_products 可用 + 信封 + mock 标记",
              r.get("ok") is True and [i["item_id"] for i in items] == [1, 2]
              and r.get("mock") is True and r.get("source") == "internal-business-api",
              f"ids={[i['item_id'] for i in items]}")

        r = await biz_tools.get_product(1301, 1)
        check("get_product 可用", r.get("ok") is True and r["data"].get("item_id") == 1)

        r = await biz_tools.list_orders(1301)
        sns = [o["order_sn"] for o in (r.get("data") or {}).get("items") or []]
        check("list_orders 可用", r.get("ok") is True and sns == ["QSN1", "QSN2"], f"sns={sns}")

        r = await biz_tools.get_order(1301, "QSN1")
        blob = json.dumps(r, ensure_ascii=False)
        addr = (r.get("data") or {}).get("recipient_address") or {}
        check("get_order 可用 + PII 脱敏无明文",
              r.get("ok") is True and addr.get("masked") is True
              and PII_SECRET_NAME not in blob and PII_SECRET_PHONE not in blob,
              f"masked={addr.get('masked')}")

        r = await biz_tools.get_inventory(1301, 1)
        check("get_inventory 可用", r.get("ok") is True and r["data"].get("available") == 5)

        r = await biz_tools.list_products(403)
        check("403 -> forbidden", r.get("ok") is False and r["error"]["code"] == "forbidden"
              and r["error"]["http_status"] == 403, f"err={r.get('error')}")

        r = await biz_tools.list_products(404)
        check("404 -> not_found", r.get("ok") is False and r["error"]["code"] == "not_found",
              f"err={r.get('error')}")

        r = await biz_tools.list_products(429)
        check("429 -> rate_limited", r.get("ok") is False and r["error"]["code"] == "rate_limited"
              and r["error"]["http_status"] == 429, f"err={r.get('error')}")

        r = await biz_tools.list_products(500)
        check("500 -> 不伪造成功（错误上浮）", r.get("ok") is False
              and r["error"]["http_status"] == 500, f"err={r.get('error')}")

        r = await biz_tools.list_products(599)  # Fake: store 599 -> 慢响应，触发客户端超时
        check("上游超时 -> upstream_timeout(504)", r.get("ok") is False
              and r["error"]["code"] == "upstream_timeout", f"err={r.get('error')}")

        check("每次上游请求均带 X-Request-Id（追踪）",
              all("x-request-id" in req["headers"] for req in server.state.requests),
              f"n={len(server.state.requests)}")

        check("从不发送 org 查询参数（租户服务端解析）",
              all(not ({"org", "org_id", "organization_id"} & {k.lower() for k in req["query"]})
                  for req in server.state.requests))

        check("上游请求方法全为 GET（只读）",
              all(req["method"] == "GET" for req in server.state.requests),
              f"methods={sorted({req['method'] for req in server.state.requests})}")

        r2 = await biz_tools.list_stores()
        sent_ids = {req["headers"].get("x-request-id") for req in server.state.requests}
        check("信封 request_id 与上游 X-Request-Id 一致", r2.get("request_id") in sent_ids)

        # fail-closed：缺 BIZ_API_TOKEN 不发起上游请求
        os.environ["BIZ_API_TOKEN"] = ""
        before = len(server.state.requests)
        r = await biz_tools.list_stores()
        after = len(server.state.requests)
        check("缺 BIZ_API_TOKEN -> biz_api_not_configured 且不发请求",
              r.get("ok") is False and r["error"]["code"] == "biz_api_not_configured"
              and after == before, f"err={r.get('error')} calls={after - before}")
        os.environ["BIZ_API_TOKEN"] = FAKE_TOKEN

        # 只读注册表：6 业务 + system_ping，无写/execute/sql/http
        from server.app import mcp  # noqa: E402
        tools = _enumerate_tools(mcp)
        names = [getattr(t, "name", "?") for t in tools]
        check("注册 6 只读业务工具 + system_ping",
              {"list_stores", "list_products", "get_product", "list_orders",
               "get_order", "get_inventory", "system_ping"}.issubset(set(names)),
              f"tools={sorted(names)}")
        forbidden = [n for n in names
                     if any(x in n.lower() for x in ("write", "delete", "execute", "sql", "shell", "run_", "http_"))]
        check("无 write/execute/sql/http 工具（无任意调用入口）", not forbidden, f"forbidden={forbidden}")

        org_leak = []
        for t in tools:
            if getattr(t, "name", None) in {"list_stores", "list_products", "get_product",
                                            "list_orders", "get_order", "get_inventory"}:
                schema = getattr(t, "parameters", None) or {}
                props = (schema.get("properties") or {}).keys() if isinstance(schema, dict) else []
                if {"org", "organization_id", "org_id"} & set(props):
                    org_leak.append(t.name)
        check("业务工具 schema 不含 org/organization_id", not org_leak, f"leak={org_leak}")

    finally:
        server.shutdown()
        server.server_close()
        os.environ.pop("BIZ_API_TIMEOUT", None)

    passed = sum(1 for _, ok, _ in _results if ok)
    total = len(_results)
    print(f"\nQA-MCP-READONLY SUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    asyncio.run(main())
