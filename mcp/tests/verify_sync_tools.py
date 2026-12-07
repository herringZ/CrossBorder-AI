"""P2.8-06 只读同步工具 — 契约测试（Fake 内部 API + Fake 身份端点，无需真实后端/DB）。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_sync_tools.py

用进程内标准库 ``http.server`` 起的 **Fake 内部服务**（既是 Fake 身份端点
``POST /api/v1/identity/mcp/token``，也是 Fake 同步 REST 后端）驱动
``server.biz_tools`` 的三个同步工具，验证（P2.8-06）：

  1. ``list_sync_tasks`` 成功结构化返回；按 org 后端过滤（工具不发送 org/user_id）；
     输出剔除 ``organization_id`` / ``requested_by_user_id`` / ``idempotency_key`` 内部字段。
  2. ``get_sync_task`` 成功；跨租户/不存在 -> ``not_found``（404，fail-closed）。
  3. ``trigger_sync`` 受控触发：只发送 ``{store_id, resources:[resource], job_type, run_immediately}``，
     **绝不** 发送 org/user_id；跨租户店铺 -> ``forbidden``（403）。
  4. **仅只读资源**：``trigger_sync`` 输入 schema 的 ``resource`` 为枚举 products/orders/inventory
     （无写/新增类资源），``job_type`` 枚举 incremental/full。
  5. **无 org/user_id 参数**：三个同步工具输入 schema 均不含 org/organization_id/user_id/device_id。
  6. **不暴露任意 SQL/HTTP**：注册表无 execute/sql/shell/任意 http 类工具。
  7. **fail-closed**：无设备凭证 -> ``unauthorized``（不发起任何上游）；无效凭证 -> 拒绝（无业务调用）。
  8. **凭证/JWT 不泄露**：输出不含设备凭证 / 用户 JWT；请求追踪：每次上游调用带 ``X-Request-Id``。

退出码 0 仅当全部通过。真实后端集成见 ``verify_identity_integration.py``。
真实 Shopee / MySQL8 / Redis = NOT VERIFIED（Fake/Fake）。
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
VALID_CRED = "fake-device-credential-0123456789ABCDEF"
INVALID_CRED = "invalid-device-credential-0123456789ABCDEF"

# A sync job projection that intentionally contains internal identifiers the MCP layer
# MUST strip (organization_id / requested_by_user_id / idempotency_key).
JOB = {
    "id": 77,
    "job_id": 77,
    "store_id": 101,
    "organization_id": 1,
    "platform": "shopee",
    "resource": "products",
    "job_type": "incremental",
    "sync_type": "incremental",
    "status": "SUCCESS",
    "attempts": 1,
    "idempotency_key": "1:101:products:deadbeef",
    "requested_by_user_id": 7,
    "scope": {},
    "started_at": "2026-12-08T00:00:00",
    "finished_at": "2026-12-08T00:00:01",
    "stats": {"resource": "products", "created": 2, "updated": 0, "errors": []},
    "error": None,
}


class FakeServer(BaseHTTPRequestHandler):
    server_version = "FakeSyncServer/1.0"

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

        if parsed.path == "/api/v1/sync/jobs":
            if self.headers.get("Authorization", "") != f"Bearer {FAKE_TOKEN}":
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
            self._json(201, {"items": [job]})
            return

        self._json(404, {"detail": "not found", "code": "not_found"})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        self._record("GET", parsed)

        if parsed.path == "/health":
            self._json(200, {"status": "ok"})
            return

        if self.headers.get("Authorization", "") != f"Bearer {FAKE_TOKEN}":
            self._json(401, {"detail": "unauthorized", "code": "unauthorized"})
            return

        if parts[:4] == ["api", "v1", "sync", "jobs"]:
            rest = parts[4:]
            if not rest:  # list
                self._json(200, {"items": [JOB]})
                return
            jid = rest[0]
            if jid == "404":
                self._json(404, {"detail": "同步任务不存在", "code": "not_found"})
                return
            job = dict(JOB)
            job["id"] = int(jid)
            job["job_id"] = int(jid)
            self._json(200, job)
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
        # 1. list_sync_tasks ok + redaction
        r = await biz_tools.list_sync_tasks(ctx=ctx)
        items = (r.get("data") or {}).get("items") or []
        check("list_sync_tasks ok (items returned)",
              r.get("ok") is True and len(items) == 1 and items[0].get("id") == 77,
              f"ok={r.get('ok')} n={len(items)}")
        check("list_sync_tasks redacts organization_id/requested_by_user_id/idempotency_key",
              not _contains_forbidden_key(r.get("data"))
              and "organization_id" not in json.dumps(r)
              and "idempotency_key" not in json.dumps(r)
              and "requested_by_user_id" not in json.dumps(r),
              f"forbidden={_contains_forbidden_key(r.get('data'))}")

        # 2. list_sync_tasks store_id filter forwarded as query (not org)
        r = await biz_tools.list_sync_tasks(ctx=ctx, store_id=101, limit=10)
        last = server.state.requests[-1]
        check("list_sync_tasks forwards store_id filter in query, no org/user_id",
              r.get("ok") is True
              and last["query"].get("store_id") == ["101"]
              and not ({"org", "organization_id", "org_id", "user_id"} & set(last["query"])),
              f"query={last['query']}")

        # 3. get_sync_task ok + redaction
        r = await biz_tools.get_sync_task(ctx=ctx, job_id=88)
        data = r.get("data") or {}
        check("get_sync_task ok (id matches) + redaction",
              r.get("ok") is True and data.get("id") == 88
              and not _contains_forbidden_key(data)
              and "organization_id" not in json.dumps(r),
              f"id={data.get('id')} forbidden={_contains_forbidden_key(data)}")

        # 4. get_sync_task 404 -> not_found (cross-tenant/absent)
        r = await biz_tools.get_sync_task(ctx=ctx, job_id=404)
        check("get_sync_task 404 -> not_found (fail-closed)",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "not_found"
              and (r.get("error") or {}).get("http_status") == 404, f"err={r.get('error')}")

        # 5. trigger_sync ok: POST body correct, no org/user_id, redaction
        # P2.9-08: default 不等待（run_immediately=false），立即返回 task_id。
        before = len(server.state.requests)
        r = await biz_tools.trigger_sync(ctx=ctx, store_id=101, resource="products", job_type="incremental")
        post = [q for q in server.state.requests[before:] if q["method"] == "POST" and q["path"] == "/api/v1/sync/jobs"]
        body = post[-1]["body"] if post else {}
        items = (r.get("data") or {}).get("items") or []
        check("trigger_sync ok (job returned)",
              r.get("ok") is True and len(items) == 1 and items[0].get("id") == 77,
              f"ok={r.get('ok')} n={len(items)}")
        check("trigger_sync default non-waiting (run_immediately=false) + controlled body + no org/user_id",
              body.get("store_id") == 101
              and body.get("resources") == ["products"]
              and body.get("job_type") == "incremental"
              and body.get("run_immediately") is False
              and not ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(body)),
              f"body={body}")
        check("trigger_sync output redacts internal ids",
              not _contains_forbidden_key(r.get("data")) and "idempotency_key" not in json.dumps(r),
              f"forbidden={_contains_forbidden_key(r.get('data'))}")

        # 5b. trigger_sync wait=true -> synchronous execution (run_immediately=true)
        before = len(server.state.requests)
        r = await biz_tools.trigger_sync(ctx=ctx, store_id=101, resource="orders", wait=True)
        post = [q for q in server.state.requests[before:] if q["method"] == "POST" and q["path"] == "/api/v1/sync/jobs"]
        body = post[-1]["body"] if post else {}
        check("trigger_sync wait=true -> run_immediately=true (legacy sync)",
              r.get("ok") is True and body.get("run_immediately") is True
              and body.get("resources") == ["orders"], f"body={body}")

        # 6. trigger_sync cross-tenant store -> 403 forbidden (backend enforced)
        r = await biz_tools.trigger_sync(ctx=ctx, store_id=403, resource="products")
        check("trigger_sync cross-tenant store -> 403 forbidden",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "forbidden"
              and (r.get("error") or {}).get("http_status") == 403, f"err={r.get('error')}")

        # 7. every upstream request carries X-Request-Id (tracing)
        check("every upstream request carries X-Request-Id (tracing)",
              all("x-request-id" in q["headers"] for q in server.state.requests),
              f"n={len(server.state.requests)}")

        # 8. fail-closed: missing device credential -> unauthorized, no upstream
        before = len(server.state.requests)
        r = await biz_tools.list_sync_tasks(ctx=ctx_with(None))
        after = len(server.state.requests)
        check("missing device credential -> unauthorized (no upstream call)",
              r.get("ok") is False and (r.get("error") or {}).get("code") == "unauthorized" and after == before,
              f"err={r.get('error')} upstream_calls={after - before}")

        # 9. invalid device credential -> rejected (no business call)
        before = len(server.state.requests)
        r = await biz_tools.trigger_sync(ctx=ctx_with(INVALID_CRED), store_id=101, resource="products")
        biz_calls = [q for q in server.state.requests[before:] if q["path"].startswith("/api/v1/sync")]
        check("invalid device credential -> rejected (no business call)",
              r.get("ok") is False and (r.get("error") or {}).get("code") in ("invalid_device_credential", "unauthorized")
              and len(biz_calls) == 0, f"err={r.get('error')} biz_calls={len(biz_calls)}")

        # 10. device credential / JWT never leak into output
        blob = json.dumps(await biz_tools.list_sync_tasks(ctx=ctx))
        check("device credential & user JWT never leak into output",
              VALID_CRED not in blob and FAKE_TOKEN not in blob, "leak-check")

        # 11. tool registry + schema constraints (via server.app)
        from server.app import mcp

        tools = {getattr(t, "name", "?"): t for t in _enumerate_tools(mcp)}
        need = {"list_sync_tasks", "get_sync_task", "trigger_sync"}
        check("registry exposes sync tools", need.issubset(set(tools)), f"names={sorted(tools)}")

        # no org/user_id/device_id in any sync tool input schema
        leak = [n for n in need if n in tools and
                ({"org", "organization_id", "org_id", "user_id", "device_id"} & set(_tool_props(tools[n])))]
        check("no sync tool input schema exposes org/organization_id/user_id/device_id", not leak, f"leak={leak}")

        # trigger_sync resource/job_type enums (only read-only sync resources)
        tp = _tool_props(tools["trigger_sync"]) if "trigger_sync" in tools else {}
        res_schema = tp.get("resource") or {}
        jt_schema = tp.get("job_type") or {}
        res_enum = res_schema.get("enum") or (res_schema.get("allOf") or [{}])[0].get("enum")
        jt_enum = jt_schema.get("enum") or (jt_schema.get("allOf") or [{}])[0].get("enum")
        check("trigger_sync resource enum limited to products/orders/inventory",
              set(res_enum or []) == {"products", "orders", "inventory"}, f"resource_enum={res_enum}")
        check("trigger_sync job_type enum limited to incremental/full",
              set(jt_enum or []) == {"incremental", "full"}, f"job_type_enum={jt_enum}")
        check("trigger_sync has no free-form scope/body/query/url parameter",
              not ({"scope", "body", "query", "url", "sql", "http"} & set(tp)), f"props={sorted(tp)}")

        # registry: no write/execute/sql/http bypass tools
        names = list(tools)
        forbidden_tools = [n for n in names if any(x in n.lower() for x in
                           ("write", "delete", "execute", "sql", "shell", "http_"))]
        check("no write/execute/sql/http tools registered", not forbidden_tools, f"forbidden={forbidden_tools}")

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
