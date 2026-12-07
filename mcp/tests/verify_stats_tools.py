"""P2.9-08 业务统计工具 + 受控只读同步 — 契约测试（Fake 内部 API + Fake 身份端点，无需真实后端/DB）。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_stats_tools.py

用进程内标准库 ``http.server`` 起的 **Fake 内部服务**（既是 Fake 身份端点
``POST /api/v1/identity/mcp/token``，也是 Fake 业务/统计 REST 后端）驱动
``server.biz_tools`` 的新增 4 个统计工具与受控只读同步触发，验证（P2.9-08）：

  1. get_store_overview / get_product_statistics / get_order_statistics /
     list_low_stock_items 正常结构化返回；信封 {ok,tool,request_id,source,data}。
  2. 每个统计结果都带 **数据来源 + 最后同步**（data_source=local-mirror、last_sync_at、as_of）。
  3. **金额按币种隔离**：amount_by_currency 原样透传（TWD/USD 分开，绝不跨币种求和）。
  4. list_low_stock_items **分页**（offset/page_size，page_size 有上限）且 total（low_stock_count）
     权威、样例截断标记 truncated；未设阈值/缺失不误判（后端口径透传）。
  5. **多组织无活动组织** -> org_required（409，不随便选 org）。
  6. **无权限（禁用成员）** -> forbidden（403，不发起统计查询）。
  7. **跨租户 store** -> forbidden（403，先按 org 校验 store 归属，绝不查询/泄露跨租户聚合）。
  8. **无 org 参数**：4 个统计工具输入 schema 不含 org/organization_id/user_id/device_id。
  9. **不泄 Secret/PII/内部主键**：输出无 organization_id/user_id/device_id；无设备凭证/JWT。
 10. **无任意 SQL/HTTP**：注册表无 execute/sql/shell/任意 http 类工具。
 11. **受控只读同步触发**：默认不等待（run_immediately=false，返回 task_id）；
     wait=true 兼容同步执行；仅 products/orders/inventory；请求体无 org/user_id。
 12. fail-closed：无设备凭证 -> unauthorized（不发起任何上游）；请求追踪 X-Request-Id。

退出码 0 仅当全部通过。真实 Shopee / MySQL8 / Redis = NOT VERIFIED（Fake/Fake）。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
MCP_DIR = os.path.abspath(os.path.join(HERE, ".."))
if MCP_DIR not in sys.path:
    sys.path.insert(0, MCP_DIR)

FAKE_TOKEN = "test-user-jwt-token"
DISABLED_TOKEN = "test-user-jwt-disabled"
VALID_CRED = "fake-device-credential-0123456789ABCDEF"
DISABLED_CRED = "disabled-member-credential-0123456789ABCDEF"
MULTI_CRED = "multi-org-credential-0123456789ABCDEF"
INVALID_CRED = "invalid-device-credential-0123456789ABCDEF"

LAST_SYNC = "2026-12-08T01:02:03+00:00"

# 低库存样例（5 条），但权威 low_stock_count=25（>samples）以验证 truncated。
LOW_SAMPLES = [
    {"store_id": 101, "item_id": 1001, "model_id": None, "available": 1, "threshold": 5},
    {"store_id": 101, "item_id": 1002, "model_id": 0, "available": 2, "threshold": 5},
    {"store_id": 102, "item_id": 1003, "model_id": None, "available": 0, "threshold": 3},
    {"store_id": 102, "item_id": 1004, "model_id": None, "available": 4, "threshold": 5},
    {"store_id": 101, "item_id": 1005, "model_id": None, "available": 1, "threshold": 2},
]

AMOUNT_BY_CURRENCY = [
    {"currency": "USD", "order_count": 1, "total_amount": 10.0},
    {"currency": "TWD", "order_count": 2, "total_amount": 150.0},
]

JOB = {
    "id": 77,
    "job_id": 77,
    "job_ref": "sj_fake",
    "store_id": 101,
    "organization_id": 1,
    "platform": "shopee",
    "resource": "products",
    "job_type": "incremental",
    "sync_type": "incremental",
    "status": "pending",
    "attempts": 0,
    "idempotency_key": "1:101:products:deadbeef",
    "requested_by_user_id": 7,
    "started_at": None,
    "finished_at": None,
}


class FakeServer(BaseHTTPRequestHandler):
    server_version = "FakeStatsServer/1.0"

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

    def _record(self, method: str, parsed, body=None) -> None:
        state = self.server.state  # type: ignore[attr-defined]
        state.requests.append(
            {
                "path": parsed.path,
                "query": {k: v for k, v in parse_qs(parsed.query).items()},
                "method": method,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
        )

    # ---- 身份端点 ----
    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            body = {}
        self._record("POST", parsed, body)

        if parsed.path == "/api/v1/identity/mcp/token":
            auth = self.headers.get("Authorization", "")
            cred = auth[len("Device "):].strip() if auth.startswith("Device ") else ""
            mapping = {
                VALID_CRED: (FAKE_TOKEN, {"org_ref": "org-a", "name": "Org A", "role": "owner"},
                             [{"org_ref": "org-a", "name": "Org A", "role": "owner", "status": "active"}]),
                DISABLED_CRED: (DISABLED_TOKEN, {"org_ref": "org-a", "name": "Org A", "role": "owner"},
                                [{"org_ref": "org-a", "name": "Org A", "role": "owner", "status": "active"}]),
                MULTI_CRED: (FAKE_TOKEN, None,
                             [{"org_ref": "org-a", "name": "Org A", "role": "owner", "status": "active"},
                              {"org_ref": "org-b", "name": "Org B", "role": "operator", "status": "active"}]),
            }
            if cred in mapping:
                token, active_org, orgs = mapping[cred]
                self._json(200, {
                    "access_token": token, "token_type": "Bearer", "expires_in": 900,
                    "user": {"user_ref": "usr_fake", "email": "u@example.com"},
                    "active_org": active_org, "orgs": orgs,
                    "device_ref": "dev_fake_a",
                })
                return
            self._json(401, {"detail": "设备凭证无效", "code": "invalid_device_credential"})
            return

        if parsed.path == "/api/v1/sync/jobs":
            if self.headers.get("Authorization", "") not in (f"Bearer {FAKE_TOKEN}", f"Bearer {DISABLED_TOKEN}"):
                self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
                return
            store_id = body.get("store_id")
            if store_id == 403:
                self._json(403, {"detail": "forbidden", "code": "forbidden"})
                return
            job = dict(JOB)
            if store_id is not None:
                job["store_id"] = store_id
            job["deduplicated"] = False
            job["run_immediately"] = bool(body.get("run_immediately"))
            self._json(201, {"items": [job]})
            return

        self._json(404, {"detail": "not found", "code": "not_found"})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        query = parse_qs(parsed.query)
        self._record("GET", parsed)

        if parsed.path == "/health":
            self._json(200, {"status": "ok"})
            return

        token = self.headers.get("Authorization", "")
        if token not in (f"Bearer {FAKE_TOKEN}", f"Bearer {DISABLED_TOKEN}"):
            self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
            return

        # 无权限：禁用成员 -> 任何 org 资源 403（含 stores 预校验）
        if token == f"Bearer {DISABLED_TOKEN}":
            self._json(403, {"detail": "无有效组织成员关系", "code": "forbidden"})
            return

        def _store_echo():
            raw = query.get("store_id")
            return int(raw[0]) if raw else None

        if parsed.path == "/api/v1/stores":
            self._json(200, {
                "items": [
                    {"id": 101, "organization_id": 1, "platform": "shopee", "name": "S A",
                     "external_store_id": "9001", "region": "TW", "status": "authorized"},
                    {"id": 102, "organization_id": 1, "platform": "shopee", "name": "S B",
                     "external_store_id": "9002", "region": "TW", "status": "authorized"},
                ],
                "total": 2,
            })
            return

        if parsed.path == "/api/v1/stats/overview":
            self._json(200, {
                "organization_id": 1,
                "store_id": _store_echo(),
                "products": {"total": 10, "active": 8, "soft_deleted": 2,
                             "by_status": {"NORMAL": 8, "BANNED": 2}},
                "skus": {"total": 20},
                "orders": {"total": 5, "status_distribution": {"COMPLETED": 3, "READY_TO_SHIP": 2},
                           "amount_by_currency": AMOUNT_BY_CURRENCY},
                "inventory": {"low_stock_count": 25, "evaluated_count": 30,
                              "no_threshold_count": 5, "no_available_count": 2,
                              "samples": LOW_SAMPLES},
                "sync": {"total_jobs": 4, "by_status": {"SUCCESS": 3, "FAILED": 1},
                         "failure_count": 1, "last_success_at": LAST_SYNC, "recent": []},
            })
            return

        if parsed.path == "/api/v1/stats/products":
            self._json(200, {"organization_id": 1, "total": 10, "active": 8, "soft_deleted": 2,
                             "by_status": {"NORMAL": 8, "BANNED": 2}})
            return

        if parsed.path == "/api/v1/stats/orders":
            self._json(200, {"organization_id": 1, "total": 5,
                             "status_distribution": {"COMPLETED": 3, "READY_TO_SHIP": 2},
                             "amount_by_currency": AMOUNT_BY_CURRENCY})
            return

        if parsed.path == "/api/v1/stats/inventory/low-stock":
            self._json(200, {"organization_id": 1, "low_stock_count": 25, "evaluated_count": 30,
                             "no_threshold_count": 5, "no_available_count": 2,
                             "samples": LOW_SAMPLES})
            return

        if parsed.path == "/api/v1/stats/sync":
            self._json(200, {"organization_id": 1, "total_jobs": 4,
                             "by_status": {"SUCCESS": 3, "FAILED": 1}, "failure_count": 1,
                             "last_success_at": LAST_SYNC, "recent": []})
            return

        self._json(404, {"detail": "not found", "code": "not_found"})


_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    _results.append((name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


def ctx_with(cred: str | None) -> SimpleNamespace:
    headers = {"Authorization": f"Bearer {cred}"} if cred else {}
    return SimpleNamespace(headers=headers)


def _contains_forbidden_key(obj) -> list[str]:
    found: list[str] = []

    def walk(v):
        if isinstance(v, dict):
            for k, vv in v.items():
                if k in ("organization_id", "organizationId", "org_id", "user_id", "device_id",
                         "requested_by_user_id", "requestedByUserId", "idempotency_key", "idempotencyKey"):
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


def _tool_props(tool) -> dict:
    schema = getattr(tool, "parameters", None) or getattr(tool, "inputSchema", None) or {}
    return (schema.get("properties") or {}) if isinstance(schema, dict) else {}


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
    server.state = SimpleNamespace(token=FAKE_TOKEN, requests=[])  # type: ignore[attr-defined]
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    os.environ["BIZ_API_BASE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["BIZ_API_TIMEOUT"] = "5"
    os.environ.pop("BIZ_API_TOKEN", None)

    from server import biz_tools
    from server.identity import reset_identity_provider_for_tests

    reset_identity_provider_for_tests()

    ctx = ctx_with(VALID_CRED)
    try:
        # 1. get_store_overview（org 级，无 store_id）+ data_source/last_sync + redaction
        r = await biz_tools.get_store_overview(ctx=ctx)
        d = r.get("data") or {}
        check("get_store_overview ok + envelope",
              r.get("ok") is True and r.get("tool") == "get_store_overview"
              and r.get("source") == "internal-business-api" and r.get("request_id"),
              f"ok={r.get('ok')} req={r.get('request_id')}")
        check("get_store_overview returns data_source + last_sync_at + as_of",
              d.get("data_source") == "local-mirror" and d.get("last_sync_at") == LAST_SYNC and d.get("as_of"),
              f"source={d.get('data_source')} last_sync={d.get('last_sync_at')}")
        check("get_store_overview aggregates present + internal ids redacted",
              (d.get("products") or {}).get("total") == 10
              and (d.get("orders") or {}).get("total") == 5
              and not _contains_forbidden_key(r.get("data"))
              and "organization_id" not in json.dumps(r),
              f"forbidden={_contains_forbidden_key(r.get('data'))}")

        # 2. get_product_statistics（store 101）
        r = await biz_tools.get_product_statistics(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        check("get_product_statistics ok + counts + meta",
              r.get("ok") is True and d.get("total") == 10 and d.get("active") == 8
              and d.get("soft_deleted") == 2 and d.get("data_source") == "local-mirror"
              and d.get("last_sync_at") == LAST_SYNC and d.get("store_id") == 101,
              f"total={d.get('total')} source={d.get('data_source')}")

        # 3. get_order_statistics：金额按币种隔离（TWD/USD 分开，绝不合并）
        r = await biz_tools.get_order_statistics(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        abc = d.get("amount_by_currency") or []
        currencies = sorted(x.get("currency") for x in abc if isinstance(x, dict))
        check("get_order_statistics ok + currency_isolation flag",
              r.get("ok") is True and d.get("currency_isolation") is True and d.get("total") == 5,
              f"total={d.get('total')} iso={d.get('currency_isolation')}")
        check("order amounts separated by currency (TWD & USD, never summed across)",
              currencies == ["TWD", "USD"]
              and {x["currency"]: x["total_amount"] for x in abc} == {"TWD": 150.0, "USD": 10.0},
              f"currencies={currencies} abc={abc}")
        check("get_order_statistics has no cross-currency total_amount key",
              "total_amount" not in d, f"keys={sorted(d)}")

        # 4. list_low_stock_items：分页 + total 权威 + truncated
        r = await biz_tools.list_low_stock_items(ctx=ctx, store_id=101, offset=1, page_size=2)
        d = r.get("data") or {}
        page = d.get("page") or {}
        items = d.get("items") or []
        check("list_low_stock_items ok + pagination slice",
              r.get("ok") is True and len(items) == 2
              and [i.get("item_id") for i in items] == [1002, 1003],
              f"items={[i.get('item_id') for i in items]}")
        check("list_low_stock_items page metadata (total authoritative, sample truncated)",
              page.get("offset") == 1 and page.get("page_size") == 2 and page.get("total") == 25
              and page.get("returned") == 2 and page.get("sample_size") == 5
              and page.get("truncated") is True and page.get("sample_cap") == 20,
              f"page={page}")
        check("list_low_stock_items returns counts + meta",
              (d.get("counts") or {}).get("no_threshold_count") == 5
              and d.get("data_source") == "local-mirror" and d.get("last_sync_at") == LAST_SYNC,
              f"counts={d.get('counts')}")

        # 5. 多组织无活动组织 -> org_required (409)，不发起业务调用
        before = len(server.state.requests)
        r = await biz_tools.get_store_overview(ctx=ctx_with(MULTI_CRED))
        biz_calls = [
            q for q in server.state.requests[before:]
            if q["path"].startswith("/api/v1/") and not q["path"].startswith("/api/v1/identity")
        ]
        check("multi-org without active org -> org_required (409), no business call",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "org_required"
              and (r.get("error") or {}).get("http_status") == 409 and len(biz_calls) == 0,
              f"err={r.get('error')} biz_calls={len(biz_calls)}")

        # 6. 无权限（禁用成员）-> forbidden 403（stores 预校验直接拒绝）
        r = await biz_tools.get_store_overview(ctx=ctx_with(DISABLED_CRED), store_id=101)
        check("disabled member (no permission) -> forbidden 403",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "forbidden"
              and (r.get("error") or {}).get("http_status") == 403, f"err={r.get('error')}")

        # 7. 跨租户 store -> forbidden 403，且不发起任何 /stats 查询
        before = len(server.state.requests)
        r = await biz_tools.get_product_statistics(ctx=ctx, store_id=999)
        stats_calls = [q for q in server.state.requests[before:] if q["path"].startswith("/api/v1/stats")]
        check("cross-tenant store -> forbidden 403 (no cross-tenant stats query)",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "forbidden"
              and (r.get("error") or {}).get("http_status") == 403 and len(stats_calls) == 0,
              f"err={r.get('error')} stats_calls={len(stats_calls)}")

        # 8. 无 org/organization_id/user_id 出现在任何统计/同步查询参数
        def _no_org_query(state) -> bool:
            for q in state.requests:
                keys = {k.lower() for k in q.get("query", {})}
                if {"org", "organization_id", "org_id", "user_id"} & keys:
                    return False
            return True
        check("no org/organization_id/user_id sent upstream (org via user identity)", _no_org_query(server.state))

        # 9. 请求追踪：每次上游请求带 X-Request-Id
        check("every upstream request carries X-Request-Id (tracing)",
              all("x-request-id" in q["headers"] for q in server.state.requests),
              f"n={len(server.state.requests)}")

        # 10. fail-closed：无设备凭证 -> unauthorized（不发起上游）
        before = len(server.state.requests)
        r = await biz_tools.get_store_overview(ctx=ctx_with(None))
        after = len(server.state.requests)
        check("missing device credential -> unauthorized (fail-closed, no upstream call)",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "unauthorized"
              and after == before, f"err={r.get('error')} upstream_calls={after - before}")

        # 11. 凭证/JWT 不泄露
        blob = json.dumps(await biz_tools.get_store_overview(ctx=ctx), ensure_ascii=False)
        check("device credential & user JWT never leak into output",
              VALID_CRED not in blob and FAKE_TOKEN not in blob, "leak-check")

        # 12. 受控只读同步触发：默认不等待（run_immediately=false）
        before = len(server.state.requests)
        r = await biz_tools.trigger_sync(ctx=ctx, store_id=101, resource="products")
        post = [q for q in server.state.requests[before:] if q["method"] == "POST" and q["path"] == "/api/v1/sync/jobs"]
        body = post[-1]["body"] if post else {}
        items = (r.get("data") or {}).get("items") or []
        check("trigger_sync default: non-waiting (run_immediately=false) + returns task_id",
              r.get("ok") is True and body.get("run_immediately") is False
              and len(items) == 1 and items[0].get("id") == 77,
              f"body.run_immediately={body.get('run_immediately')} job={items[0].get('id') if items else None}")
        check("trigger_sync body controlled + no org/user_id",
              body.get("store_id") == 101 and body.get("resources") == ["products"]
              and not ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(body)),
              f"body={body}")
        check("trigger_sync output redacts internal ids",
              not _contains_forbidden_key(r.get("data")), f"forbidden={_contains_forbidden_key(r.get('data'))}")

        # 13. wait=true 兼容同步执行（run_immediately=true）
        before = len(server.state.requests)
        r = await biz_tools.trigger_sync(ctx=ctx, store_id=101, resource="orders", wait=True)
        post = [q for q in server.state.requests[before:] if q["method"] == "POST" and q["path"] == "/api/v1/sync/jobs"]
        body = post[-1]["body"] if post else {}
        check("trigger_sync wait=true -> synchronous (run_immediately=true)",
              r.get("ok") is True and body.get("run_immediately") is True
              and body.get("resources") == ["orders"], f"body={body}")

        # 14. 注册表：4 个统计工具 + 无写/任意 SQL/HTTP 工具
        from server.app import mcp as mcp_app

        tools = {getattr(t, "name", "?"): t for t in _enumerate_tools(mcp_app)}
        need = {"get_store_overview", "get_product_statistics", "get_order_statistics", "list_low_stock_items"}
        check("registry exposes 4 statistics tools", need.issubset(set(tools)), f"names={sorted(tools)}")
        forbidden_tools = [n for n in tools if any(x in n.lower() for x in
                           ("write", "delete", "execute", "sql", "shell", "http_"))]
        check("no write/execute/sql/http tools registered (read-only, no bypass)", not forbidden_tools,
              f"forbidden={forbidden_tools}")

        # 15. 统计工具输入 schema 无 org/organization_id/user_id/device_id；无自由 sql/http/url 参数
        leak = [n for n in need if n in tools
                and ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(_tool_props(tools[n])))]
        check("no statistics tool schema exposes org/organization_id/user_id/device_id", not leak, f"leak={leak}")
        freeform = [n for n in need if n in tools
                    and ({"sql", "http", "url", "body", "query", "scope"} & set(_tool_props(tools[n])))]
        check("no statistics tool exposes free-form sql/http/url/body/query/scope", not freeform,
              f"freeform={freeform}")

        # 16. list_low_stock_items.page_size 上限
        lls = tools.get("list_low_stock_items")
        ps = _tool_props(lls).get("page_size") or {} if lls else {}
        check("list_low_stock_items.page_size bounded 1..100",
              ps.get("maximum") == 100, f"page_size={ps}")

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
