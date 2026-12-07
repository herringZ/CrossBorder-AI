"""P2.7-001 MCP 身份解析器单元测试（无需真实后端/DB/凭证）。

运行（mcp venv，工作目录 mcp/）：
    .venv\\Scripts\\python.exe tests\\verify_identity_resolver.py

用一个标准库 http.server 起的 **Fake 身份端点**（忠实模拟后端 ``POST /api/v1/identity/mcp/token``
契约：``Device`` 认证、``{access_token,expires_in,active_org,orgs,device_ref,user}``、
``{detail,code}`` 错误体）驱动 ``server.identity.IdentityTokenProvider``，验证：

  1. 有效设备凭证 -> 换到用户 JWT（active_org/orgs 解析）
  2. 缓存命中：二次 resolve 不再发起 HTTP
  3. 提前刷新：剩余 <20% TTL 时重新换 token
  4. 无效凭证 -> IdentityError(invalid_device_credential)
  5. 已撤销 -> IdentityError(device_revoked)
  6. 缺凭证 -> IdentityError(unauthorized)，且不发起 HTTP
  7. 身份服务不可达 -> IdentityError(identity_unavailable/identity_timeout)
  8. 缓存键为 sha256（不保存明文凭证）；extract_credential_from_headers 解析正确

退出码 0 仅当全部通过。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
MCP_DIR = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(MCP_DIR, ".."))
if MCP_DIR not in sys.path:
    sys.path.insert(0, MCP_DIR)

VALID = "valid-device-credential-0123456789ABCDEF"
REVOKED = "revoked-device-credential-0123456789ABCDEF"
JWT = "header.payload.signature-fake-user-jwt"

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, evidence: str = "") -> None:
    _results.append((name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


class FakeIdentityApi(BaseHTTPRequestHandler):
    server_version = "FakeIdentityApi/1.0"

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
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_POST(self) -> None:  # noqa: N802
        state = self.server.state  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        state.calls += 1
        state.last_auth = self.headers.get("Authorization")
        if self.path != "/api/v1/identity/mcp/token":
            self._json(404, {"detail": "not found", "code": "not_found"})
            return
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Device "):
            self._json(401, {"detail": "需要设备凭证", "code": "invalid_device_credential"})
            return
        cred = auth[len("Device "):].strip()
        if cred == VALID:
            self._json(200, {
                "access_token": JWT,
                "token_type": "Bearer",
                "expires_in": 100,
                "user": {"user_ref": "usr_fake", "email": "u@example.com"},
                "active_org": {"org_ref": "org-a", "name": "Org A", "role": "owner"},
                "orgs": [{"org_ref": "org-a", "name": "Org A", "role": "owner", "status": "active"}],
                "device_ref": "dev_fake_a",
            })
            return
        if cred == REVOKED:
            self._json(401, {"detail": "设备已撤销", "code": "device_revoked"})
            return
        self._json(401, {"detail": "设备凭证无效", "code": "invalid_device_credential"})


def _free_port() -> int:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def main() -> None:
    from server.identity import (
        IdentityError,
        IdentityTokenProvider,
        extract_credential_from_headers,
        cache_key,
    )

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeIdentityApi)
    httpd.state = SimpleNamespace(calls=0, last_auth=None)  # type: ignore[attr-defined]
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    clock = {"t": 1000.0}

    def now() -> float:
        return clock["t"]

    provider = IdentityTokenProvider(base_url=base, timeout=3.0, refresh_ratio=0.2, time_fn=now)

    try:
        # 1. valid -> token + active_org
        ident = await provider.resolve(VALID)
        check("valid credential -> user JWT + active_org",
              ident.access_token == JWT and (ident.active_org or {}).get("org_ref") == "org-a"
              and ident.device_ref == "dev_fake_a",
              f"org={(ident.active_org or {}).get('org_ref')} dev={ident.device_ref}")
        check("device scheme sent to backend (Authorization: Device ...)",
              httpd.state.last_auth == f"Device {VALID}", f"auth={httpd.state.last_auth}")

        # 2. cache hit: second resolve no HTTP
        calls_before = httpd.state.calls
        ident2 = await provider.resolve(VALID)
        check("cache hit: second resolve does not call backend",
              httpd.state.calls == calls_before and ident2.access_token == JWT,
              f"calls_before={calls_before} calls_after={httpd.state.calls}")

        # 3. refresh when remaining <20% TTL (ttl=100; advance to t+85 -> remaining 15)
        clock["t"] = 1000.0 + 85.0
        ident3 = await provider.resolve(VALID)
        check("refresh when remaining <20% TTL (re-exchange)",
              httpd.state.calls == calls_before + 1 and ident3.access_token == JWT,
              f"calls_after_refresh={httpd.state.calls}")

        # 4. invalid credential
        try:
            await provider.resolve("bogus-but-long-enough-xxxxxxxxxxxxxxxx")
            check("invalid credential -> IdentityError", False, "no error raised")
        except IdentityError as exc:
            check("invalid credential -> IdentityError(invalid_device_credential)",
                  exc.code == "invalid_device_credential" and exc.http_status == 401, f"code={exc.code}")

        # 5. revoked credential
        try:
            await provider.resolve(REVOKED)
            check("revoked credential -> IdentityError", False, "no error raised")
        except IdentityError as exc:
            check("revoked credential -> IdentityError(device_revoked)",
                  exc.code == "device_revoked" and exc.http_status == 401, f"code={exc.code}")

        # 6. missing credential -> no HTTP
        calls_before = httpd.state.calls
        try:
            await provider.resolve("")
            check("missing credential -> IdentityError", False, "no error raised")
        except IdentityError as exc:
            check("missing credential -> IdentityError(unauthorized), no HTTP",
                  exc.code == "unauthorized" and httpd.state.calls == calls_before, f"code={exc.code}")

        # 7. unreachable identity service
        bad = IdentityTokenProvider(base_url="http://127.0.0.1:1", timeout=0.5, time_fn=now)
        try:
            await bad.resolve(VALID)
            check("unreachable identity service -> IdentityError", False, "no error raised")
        except IdentityError as exc:
            check("unreachable identity service -> IdentityError(fail-closed)",
                  exc.code in ("identity_unavailable", "identity_timeout"), f"code={exc.code}")

        # 8. cache key is sha256 (no plaintext credential); header parsing
        key = cache_key(VALID)
        check("cache key is sha256 hex (no plaintext credential)",
              len(key) == 64 and all(c in "0123456789abcdef" for c in key) and VALID not in key,
              f"key_len={len(key)}")
        hdr_bearer = extract_credential_from_headers({"Authorization": f"Bearer {VALID}"})
        hdr_device = extract_credential_from_headers({"authorization": f"Device {VALID}"})
        hdr_none = extract_credential_from_headers({"X-Other": "x"})
        hdr_malformed = extract_credential_from_headers({"Authorization": "Bearer"})
        check("header parsing bearer/device/case + malformed->None",
              hdr_bearer == VALID and hdr_device == VALID and hdr_none is None and hdr_malformed is None,
              f"bearer_ok={hdr_bearer==VALID} device_ok={hdr_device==VALID} none={hdr_none} malformed={hdr_malformed}")

    finally:
        httpd.shutdown()
        httpd.server_close()

    passed = sum(1 for _, ok, _ in _results if ok)
    total = len(_results)
    print(f"\nSUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    asyncio.run(main())
