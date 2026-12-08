"""P2.10-09 MCP AI 工具 — 契约测试（Fake 内部 API + Fake 身份端点，无需真实后端/DB）。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_ai_tools.py

用进程内标准库 ``http.server`` 起 **Fake 内部服务**（既是 Fake 身份端点
``POST /api/v1/identity/mcp/token``，也是 Fake 业务/分析/运营 REST 后端）驱动
``server.ai_tools`` 的 7 个 AI 工具，验证（P2.10-09）：

  1. analyze_store_performance / analyze_product_performance / analyze_order_performance /
     analyze_inventory_risk 正常结构化返回；信封 {ok,tool,request_id,source,data}。
  2. 每个分析结果都带 data_source、as_of（统计时间）、data_as_of（数据截止）、is_mock。
  3. **订单金额按币种隔离**：amount_by_currency 原样透传（TWD/USD 分开，无跨币种合计字段）。
  4. get_operation_suggestions / list_operation_reports / generate_operation_report 正常返回，
     均带 data_source/as_of/is_mock；generate 仅 POST 报告记录，body 受控且无 org/user。
  5. **多组织无活动组织** -> org_required（409，不随便选 org，不发起业务调用）。
  6. **无权限（禁用成员）** -> forbidden（403，不发起业务查询）。
  7. **跨租户 store** -> forbidden（403，先按 org 校验 store 归属，绝不查询/泄露跨租户分析）。
  8. **无 org 参数**：7 个工具输入 schema 不含 org/organization_id/org_id/user_id/device_id。
  9. **不泄 Secret/PII/内部主键**：输出无 organization_id/user_id/device_id；无设备凭证/JWT。
 10. **无任意 SQL/HTTP/写业务工具**：注册表无 execute/sql/shell/任意 http 类；7 个 AI 工具只读
     （generate_operation_report 仅写报告记录，非业务写）。
 11. fail-closed：无设备凭证 -> unauthorized（不发起任何上游）；请求追踪 X-Request-Id。

退出码 0 仅当全部通过。真实 Shopee / MySQL8 / Redis / 真实 LLM = NOT VERIFIED（Fake/Fake）。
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

LAST_SYNC = "2026-12-08T01:02:03+00:00"
GENERATED_AT = "2026-12-08T02:00:00+00:00"

AMOUNT_BY_CURRENCY = [
    {"currency": "USD", "order_count": 1, "total_amount": 10.0},
    {"currency": "TWD", "order_count": 2, "total_amount": 150.0},
]

ANALYSIS_PRODUCT = {
    "analysis_type": "product",
    "analysis_version": "1.0",
    "org": {"scope": "self", "organization_id": 1},
    "organization_id": 1,
    "store_id": 101,
    "generated_at": GENERATED_AT,
    "data_as_of": LAST_SYNC,
    "data_source": "stats_api",
    "is_mock": True,
    "metrics": {"product.total": 10, "product.active": 8, "product.soft_deleted": 2},
    "findings": [
        {"code": "product.banned_ratio", "severity": "warning", "title": "存在被禁商品",
         "detail": "BANNED 2 个", "metric_refs": ["product.soft_deleted"], "recommended_action": "复核"}
    ],
    "warnings": [],
    "evidence": {"source": "/api/v1/stats", "metric_provenance": {"product.total": {"source": "stats"}}},
    "limitations": ["真实平台数据核验 = NOT VERIFIED。"],
    "ai_insight": {"provider": "mock", "model": "mock-model", "provider_type": "mock", "is_mock": True,
                   "summary": "商品结构总体稳定。", "key_observations": [], "risks": [],
                   "recommendations": [], "verified": True, "guard": {}, "usage": {}, "latency_ms": 1.0},
    "data_sufficiency": {"sufficient": True, "reason": "", "row_basis": {}},
}

ANALYSIS_ORDER = {
    "analysis_type": "order",
    "analysis_version": "1.0",
    "org": {"scope": "self", "organization_id": 1},
    "organization_id": 1,
    "store_id": 101,
    "generated_at": GENERATED_AT,
    "data_as_of": LAST_SYNC,
    "data_source": "stats_api",
    "is_mock": False,
    "metrics": {"order.total": 5, "order.amount_by_currency": AMOUNT_BY_CURRENCY},
    "findings": [],
    "warnings": [],
    "evidence": {"source": "/api/v1/stats"},
    "limitations": ["真实平台数据核验 = NOT VERIFIED。"],
    "ai_insight": None,
    "data_sufficiency": {"sufficient": True, "reason": "", "row_basis": {}},
}

ANALYSIS_INVENTORY = {
    "analysis_type": "inventory",
    "analysis_version": "1.0",
    "org": {"scope": "self", "organization_id": 1},
    "organization_id": 1,
    "store_id": 101,
    "generated_at": GENERATED_AT,
    "data_as_of": LAST_SYNC,
    "data_source": "stats_api",
    "is_mock": False,
    "metrics": {"inventory.low_stock_count": 25, "inventory.evaluated_count": 30},
    "findings": [{"code": "inventory.low_stock", "severity": "warning", "title": "低库存",
                  "detail": "25 个低库存", "metric_refs": ["inventory.low_stock_count"],
                  "recommended_action": "补货"}],
    "warnings": [],
    "evidence": {"source": "/api/v1/stats"},
    "limitations": ["真实平台数据核验 = NOT VERIFIED。"],
    "ai_insight": None,
    "data_sufficiency": {"sufficient": True, "reason": "", "row_basis": {}},
}

STORE_PERF = {
    "analysis_type": "store",
    "analysis_version": "1.0",
    "organization_id": 1,
    "store_id": 101,
    "generated_at": GENERATED_AT,
    "data_as_of": LAST_SYNC,
    "data_source": "stats_api",
    "is_mock": False,
    "metrics": {
        "organization_id": 1,
        "products": {"total": 10, "active": 8},
        "orders": {"total": 5, "amount_by_currency": AMOUNT_BY_CURRENCY},
        "inventory": {"low_stock_count": 25},
        "sync": {"last_success_at": LAST_SYNC, "failure_count": 0},
    },
    "findings": [],
    "warnings": [],
    "limitations": ["真实平台数据核验 = NOT VERIFIED。"],
    "data_sufficiency": {"sufficient": True, "reason": "", "row_basis": {}},
    "evidence": {"stats_snapshot": {}},
}

SUGGESTIONS = {"items": [
    {"id": 11, "title": "补货 T-Shirt", "priority": "high", "status": "pending", "store_id": 101},
    {"id": 12, "title": "复核被禁商品", "priority": "medium", "status": "pending", "store_id": 101},
], "total": 2}

REPORTS = {"reports": [
    {"id": 7, "report_type": "daily", "status": "ready", "is_mock": False,
     "data_source": "stats_api", "data_cutoff": LAST_SYNC, "generated_at": GENERATED_AT,
     "store_id": 101, "summary": "日报"},
], "total": 1}

GENERATED_REPORT = {
    "id": 8, "report_type": "daily", "status": "ready", "trigger": "manual", "is_mock": False,
    "data_source": "stats_api", "data_cutoff": LAST_SYNC, "generated_at": GENERATED_AT,
    "store_id": 101, "summary": "日报 ...", "content": {}, "idempotent": False,
}


class FakeServer(BaseHTTPRequestHandler):
    server_version = "FakeAIServer/1.0"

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
        state.requests.append({
            "path": parsed.path,
            "query": {k: v for k, v in parse_qs(parsed.query).items()},
            "method": method,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        })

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
                self._json(200, {"access_token": token, "token_type": "Bearer", "expires_in": 900,
                                 "user": {"user_ref": "usr_fake", "email": "u@example.com"},
                                 "active_org": active_org, "orgs": orgs, "device_ref": "dev_fake_a"})
                return
            self._json(401, {"detail": "设备凭证无效", "code": "invalid_device_credential"})
            return

        if parsed.path == "/api/v1/operation-reports/generate":
            if self.headers.get("Authorization", "") not in (f"Bearer {FAKE_TOKEN}",):
                self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
                return
            store_id = body.get("store_id")
            if store_id == 403:
                self._json(403, {"detail": "forbidden", "code": "forbidden"})
                return
            report = dict(GENERATED_REPORT)
            if store_id is not None:
                report["store_id"] = store_id
            report["report_type"] = body.get("report_type", "daily")
            self._json(200, report)
            return

        self._json(404, {"detail": "not found", "code": "not_found"})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        self._record("GET", parsed)

        if parsed.path == "/health":
            self._json(200, {"status": "ok"})
            return

        token = self.headers.get("Authorization", "")
        if token not in (f"Bearer {FAKE_TOKEN}", f"Bearer {DISABLED_TOKEN}"):
            self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
            return

        if token == f"Bearer {DISABLED_TOKEN}":
            self._json(403, {"detail": "无有效组织成员关系", "code": "forbidden"})
            return

        def _store_echo():
            raw = query.get("store_id")
            return int(raw[0]) if raw else None

        if parsed.path == "/api/v1/stores":
            self._json(200, {"items": [
                {"id": 101, "organization_id": 1, "name": "S A", "status": "authorized"},
                {"id": 102, "organization_id": 1, "name": "S B", "status": "authorized"},
            ], "total": 2})
            return

        if parsed.path == "/api/v1/analytics/store":
            data = dict(STORE_PERF)
            data["store_id"] = _store_echo()
            self._json(200, data)
            return
        if parsed.path == "/api/v1/analytics/product":
            self._json(200, ANALYSIS_PRODUCT)
            return
        if parsed.path == "/api/v1/analytics/order":
            self._json(200, ANALYSIS_ORDER)
            return
        if parsed.path == "/api/v1/analytics/inventory":
            self._json(200, ANALYSIS_INVENTORY)
            return

        if parsed.path == "/api/v1/operation-suggestions":
            self._json(200, SUGGESTIONS)
            return
        if parsed.path == "/api/v1/operation-reports":
            self._json(200, REPORTS)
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
                if k in ("organization_id", "organizationId", "org_id", "user_id",
                         "device_id", "requested_by_user_id", "idempotency_key"):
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

    from server import ai_tools
    from server.identity import reset_identity_provider_for_tests

    reset_identity_provider_for_tests()

    ctx = ctx_with(VALID_CRED)
    try:
        # 1. analyze_store_performance
        r = await ai_tools.analyze_store_performance(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        check("analyze_store_performance ok + envelope",
              r.get("ok") is True and r.get("tool") == "analyze_store_performance"
              and r.get("source") == "internal-business-api" and r.get("request_id"),
              f"ok={r.get('ok')} req={r.get('request_id')}")
        check("analyze_store_performance carries data_source + as_of + is_mock + metrics",
              d.get("data_source") == "stats_api" and d.get("as_of") and d.get("is_mock") is False
              and (d.get("metrics") or {}).get("products", {}).get("total") == 10
              and not _contains_forbidden_key(r.get("data")),
              f"source={d.get('data_source')} as_of={d.get('as_of')} forbidden={_contains_forbidden_key(d)}")

        # 2. analyze_product_performance
        r = await ai_tools.analyze_product_performance(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        check("analyze_product_performance ok + data_source + is_mock + data_as_of",
              r.get("ok") is True and d.get("analysis_type") == "product"
              and d.get("data_source") == "stats_api" and d.get("is_mock") is True
              and d.get("data_as_of") == LAST_SYNC and d.get("as_of"),
              f"is_mock={d.get('is_mock')} data_as_of={d.get('data_as_of')}")
        check("analyze_product_performance returns findings + ai_insight (LLM explains only)",
              isinstance(d.get("findings"), list) and len(d.get("findings")) == 1
              and (d.get("ai_insight") or {}).get("is_mock") is True,
              f"findings={len(d.get('findings') or [])}")
        check("analyze_product_performance redacts internal ids (org/user/device)",
              not _contains_forbidden_key(d) and "organization_id" not in json.dumps(r),
              f"forbidden={_contains_forbidden_key(d)}")

        # 3. analyze_order_performance: currency isolation
        r = await ai_tools.analyze_order_performance(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        abc = (d.get("metrics") or {}).get("order.amount_by_currency") or []
        currencies = sorted(x.get("currency") for x in abc if isinstance(x, dict))
        check("analyze_order_performance ok + data_source/as_of/is_mock",
              r.get("ok") is True and d.get("analysis_type") == "order"
              and d.get("data_source") == "stats_api" and d.get("is_mock") is False and d.get("as_of"),
              f"source={d.get('data_source')} is_mock={d.get('is_mock')}")
        check("order amounts separated by currency (TWD & USD, never summed)",
              currencies == ["TWD", "USD"]
              and {x["currency"]: x["total_amount"] for x in abc} == {"TWD": 150.0, "USD": 10.0},
              f"currencies={currencies} abc={abc}")
        check("order analysis has no cross-currency total_amount key",
              "total_amount" not in (d.get("metrics") or {}), f"keys={sorted(d.get('metrics') or {})}")

        # 4. analyze_inventory_risk
        r = await ai_tools.analyze_inventory_risk(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        check("analyze_inventory_risk ok + low-stock metrics + findings + meta",
              r.get("ok") is True and d.get("analysis_type") == "inventory"
              and (d.get("metrics") or {}).get("inventory.low_stock_count") == 25
              and len(d.get("findings") or []) == 1 and d.get("data_source") == "stats_api",
              f"low_stock={(d.get('metrics') or {}).get('inventory.low_stock_count')}")

        # 5. get_operation_suggestions
        r = await ai_tools.get_operation_suggestions(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        check("get_operation_suggestions ok + items + data_source/as_of/is_mock",
              r.get("ok") is True and len(d.get("items") or []) == 2
              and d.get("data_source") == "operation_suggestions" and d.get("as_of")
              and d.get("is_mock") is False, f"n={len(d.get('items') or [])}")

        # 6. generate_operation_report -> POST body controlled, no org/user
        before = len(server.state.requests)
        r = await ai_tools.generate_operation_report(ctx=ctx, report_type="daily", store_id=101, force=False)
        post = [q for q in server.state.requests[before:]
                if q["method"] == "POST" and q["path"] == "/api/v1/operation-reports/generate"]
        body = post[-1]["body"] if post else {}
        d = r.get("data") or {}
        check("generate_operation_report ok + report view (data_source/is_mock/as_of)",
              r.get("ok") is True and d.get("data_source") == "stats_api"
              and d.get("is_mock") is False and d.get("as_of"),
              f"data_source={d.get('data_source')} as_of={d.get('as_of')}")
        check("generate_operation_report body controlled + no org/user",
              body.get("report_type") == "daily" and body.get("store_id") == 101
              and body.get("force") is False
              and not ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(body)),
              f"body={body}")

        # 7. list_operation_reports
        r = await ai_tools.list_operation_reports(ctx=ctx, store_id=101)
        d = r.get("data") or {}
        check("list_operation_reports ok + reports + data_source/as_of/is_mock",
              r.get("ok") is True and len(d.get("reports") or []) == 1
              and d.get("data_source") == "operation_reports" and d.get("as_of")
              and d.get("is_mock") is False, f"n={len(d.get('reports') or [])}")

        # 8. multi-org without active org -> org_required(409), no business call
        before = len(server.state.requests)
        r = await ai_tools.analyze_product_performance(ctx=ctx_with(MULTI_CRED), store_id=101)
        biz_calls = [q for q in server.state.requests[before:]
                     if q["path"].startswith("/api/v1/") and not q["path"].startswith("/api/v1/identity")]
        check("multi-org without active org -> org_required(409), no business call",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "org_required"
              and (r.get("error") or {}).get("http_status") == 409 and len(biz_calls) == 0,
              f"err={r.get('error')} biz_calls={len(biz_calls)}")

        # 9. disabled member -> forbidden 403
        r = await ai_tools.get_operation_suggestions(ctx=ctx_with(DISABLED_CRED))
        check("disabled member (no permission) -> forbidden 403",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "forbidden"
              and (r.get("error") or {}).get("http_status") == 403, f"err={r.get('error')}")

        # 10. cross-tenant store -> forbidden 403, no analytics query
        before = len(server.state.requests)
        r = await ai_tools.analyze_inventory_risk(ctx=ctx, store_id=999)
        analytics_calls = [q for q in server.state.requests[before:]
                           if q["path"].startswith("/api/v1/analytics")]
        check("cross-tenant store -> forbidden 403 (no cross-tenant analytics query)",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "forbidden"
              and (r.get("error") or {}).get("http_status") == 403 and len(analytics_calls) == 0,
              f"err={r.get('error')} analytics_calls={len(analytics_calls)}")

        # 11. no org/organization_id/user_id sent upstream
        def _no_org_query(state) -> bool:
            for q in state.requests:
                keys = {k.lower() for k in q.get("query", {})}
                if {"org", "organization_id", "org_id", "user_id"} & keys:
                    return False
            return True
        check("no org/organization_id/user_id sent upstream (org via user identity)",
              _no_org_query(server.state))

        # 12. tracing
        check("every upstream request carries X-Request-Id (tracing)",
              all("x-request-id" in q["headers"] for q in server.state.requests),
              f"n={len(server.state.requests)}")

        # 13. fail-closed: missing credential -> unauthorized, no upstream
        before = len(server.state.requests)
        r = await ai_tools.analyze_product_performance(ctx=ctx_with(None))
        after = len(server.state.requests)
        check("missing device credential -> unauthorized (fail-closed, no upstream call)",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "unauthorized"
              and after == before, f"err={r.get('error')} upstream={after - before}")

        # 14. credential/JWT not leaked
        blob = json.dumps(await ai_tools.analyze_product_performance(ctx=ctx), ensure_ascii=False)
        check("device credential & user JWT never leak into output",
              VALID_CRED not in blob and FAKE_TOKEN not in blob, "leak-check")

        # 15. registry: 7 AI tools + no write/execute/sql/http tools
        from server.app import mcp as mcp_app
        tools = {getattr(t, "name", "?"): t for t in _enumerate_tools(mcp_app)}
        need = {"analyze_store_performance", "analyze_product_performance",
                "analyze_order_performance", "analyze_inventory_risk",
                "get_operation_suggestions", "generate_operation_report", "list_operation_reports"}
        check("registry exposes 7 AI tools", need.issubset(set(tools)), f"names={sorted(tools)}")
        forbidden_tools = [n for n in tools if any(x in n.lower() for x in
                           ("write", "delete", "execute", "sql", "shell", "http_"))]
        check("no write/execute/sql/http tools registered (read-only, no bypass)",
              not forbidden_tools, f"forbidden={forbidden_tools}")

        # 16. AI tool schemas: no org/user/device + no free-form sql/http/url/body/query/scope
        leak = [n for n in need if n in tools
                and ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(_tool_props(tools[n])))]
        check("no AI tool schema exposes org/organization_id/user_id/device_id", not leak, f"leak={leak}")
        freeform = [n for n in need if n in tools
                    and ({"sql", "http", "url", "body", "query", "scope"} & set(_tool_props(tools[n])))]
        check("no AI tool exposes free-form sql/http/url/body/query/scope", not freeform,
              f"freeform={freeform}")

        # 17. limit bounds
        gs = tools.get("get_operation_suggestions")
        lim = _tool_props(gs).get("limit") or {} if gs else {}
        check("get_operation_suggestions.limit bounded 1..200",
              lim.get("minimum") == 1 and lim.get("maximum") == 200, f"limit={lim}")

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
