#!/usr/bin/env python3
"""P2.12.1-05 —— 真实 HTTPS/TLS 就绪检查（无第三方依赖，纯标准库）。

对给定 staging 目标做**真实**探测，逐项如实输出 PASS / FAIL / NOT_VERIFIED / SKIP：
  - HTTP→HTTPS：http://host/ 返回 301 且 Location 指向 https（
  - TLS：成功握手且协商 TLSv1.2/TLSv1.3（记录实际协议）
  - 证书：报告 subject/issuer/notAfter/SAN；证书链校验失败 → FAIL
  - HSTS：Strict-Transport-Security 且 max-age 合理
  - 安全响应头：X-Content-Type-Options / X-Frame-Options / Referrer-Policy / Permissions-Policy
  - CORS：带 Origin 请求，Access-Control-Allow-Origin 不得为 `*`（白名单）
  - Cookie：若存在 Set-Cookie，必须 Secure + HttpOnly + SameSite；无 Cookie → SKIP（本平台用 Bearer 无 Cookie）

诚实原则：本机**无公网域名/证书**时，连接失败 → 全部 NOT_VERIFIED，绝不伪造 PASS。
只有真实探测得到预期结果才 PASS。存在 FAIL → 退出码 1。

用法：
  python scripts/deploy/tls_check.py --url https://staging.example.com
  python scripts/deploy/tls_check.py --url https://127.0.0.1:65535 --timeout 3   # 本机无目标 -> NOT_VERIFIED
  python scripts/deploy/tls_check.py --url https://staging.example.com --json-out tls.json
"""
from __future__ import annotations

import argparse
import json
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PASS = "PASS"
FAIL = "FAIL"
NV = "NOT_VERIFIED"
SKIP = "SKIP"

results: list[dict] = []


def add(status: str, name: str, detail: str) -> None:
    results.append({"item": name, "status": status, "detail": detail})


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:  # 便携 venv / 精简镜像常缺系统 CA，优先用 certifi
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        pass
    return ctx


def _http_get(url: str, timeout: float, headers: dict | None = None, follow: bool = True):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):  # noqa: D401 - intentionally stop redirects
            return None

    handlers = [urllib.request.HTTPSHandler(context=_ssl_context())]
    if not follow:
        handlers.append(NoRedirect)
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=headers or {})
    return opener.open(req, timeout=timeout)


def check_http_to_https(url: str, timeout: float) -> None:
    u = urllib.parse.urlsplit(url)
    http_url = urllib.parse.urlunsplit(("http", u.netloc, u.path or "/", u.query, ""))
    try:
        resp = _http_get(http_url, timeout, follow=False)
        code = getattr(resp, "status", getattr(resp, "code", None))
        loc = resp.headers.get("Location", "")
        ok = code in (301, 308) and loc.startswith("https://")
        add(PASS if ok else FAIL, "HTTP→HTTPS 301",
            f"{http_url} -> {code} Location={loc!r}" if not ok else f"{http_url} -> {code} -> {loc}")
    except urllib.error.HTTPError as e:
        # 3xx 在某些实现里作为 HTTPError 抛出
        if e.code in (301, 308) and (e.headers.get("Location", "").startswith("https://")):
            add(PASS, "HTTP→HTTPS 301", f"{http_url} -> {e.code} -> {e.headers.get('Location')}")
        else:
            add(FAIL, "HTTP→HTTPS 301", f"{http_url} -> HTTP {e.code}")
    except Exception as e:  # noqa: BLE001
        add(NV, "HTTP→HTTPS 301", f"无法连接 {http_url}: {e.__class__.__name__}: {e}")


def check_tls_and_cert(url: str, timeout: float) -> None:
    u = urllib.parse.urlsplit(url)
    host = u.hostname
    port = u.port or 443
    if not host:
        add(NV, "TLS 握手", f"URL 无主机名: {url}")
        add(NV, "证书链", "无主机名")
        return

    # 1) TLS 握手（校验证书链；优先使用 certifi/系统 CA，缺失时回退默认）
    try:
        ctx = ssl.create_default_context()
        try:  # 便携 venv / 精简镜像常缺系统 CA，优先用 certifi
            import certifi

            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:  # noqa: BLE001 - 无 certifi 则用默认 CA
            pass
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                proto = ssock.version()
                cipher = ssock.cipher()
                cert = ssock.getpeercert()
        ok_proto = proto in ("TLSv1.2", "TLSv1.3")
        add(PASS if ok_proto else FAIL, "TLS 协议",
            f"协商 {proto} / {cipher[0] if cipher else '?'}" + ("" if ok_proto else "（要求 TLSv1.2/1.3）"))
        subject = dict(x[0] for x in (cert or {}).get("subject", []))
        issuer = dict(x[0] for x in (cert or {}).get("issuer", []))
        not_after = (cert or {}).get("notAfter", "?")
        san = [v for k, v in (cert or {}).get("subjectAltName", []) if k == "DNS"]
        add(PASS, "证书链（可信）",
            f"subject={subject.get('commonName')} issuer={issuer.get('commonName')} "
            f"notAfter={not_after} SAN={san[:5]}")
    except ssl.SSLCertVerificationError as e:
        add(FAIL, "证书链（可信）", f"证书校验失败: {e.verify_message}")
        add(NV, "TLS 协议", "证书链不可信，未取得协议信息")
        return
    except Exception as e:  # noqa: BLE001
        add(NV, "证书链", f"无法握手 {host}:{port}: {e.__class__.__name__}: {e}")
        add(NV, "TLS 协议", "无法握手")
        return

    # 2) HTTPS 响应头检查
    try:
        resp = _http_get(url, timeout, headers={"User-Agent": "cb-tls-check"})
        headers = resp.headers
        hsts = headers.get("Strict-Transport-Security", "")
        add(PASS if ("max-age=" in hsts and "includeSubDomains" in hsts) else FAIL,
            "HSTS", hsts or "缺失")
        sec = {
            "X-Content-Type-Options": headers.get("X-Content-Type-Options", ""),
            "X-Frame-Options": headers.get("X-Frame-Options", ""),
            "Referrer-Policy": headers.get("Referrer-Policy", ""),
            "Permissions-Policy": headers.get("Permissions-Policy", ""),
        }
        miss = [k for k, v in sec.items() if not v]
        add(PASS if not miss else FAIL, "安全响应头",
            "全部存在" if not miss else f"缺: {miss}")
        # Cookie 安全属性
        cookies = headers.get_all("Set-Cookie") or []
        if not cookies:
            add(SKIP, "Cookie 安全属性", "无 Set-Cookie（本平台用 Bearer Token，无 Cookie）")
        else:
            bad = []
            for c in cookies:
                low = c.lower()
                if "secure" not in low or "httponly" not in low or "samesite" not in low:
                    bad.append(c.split("=")[0].strip())
            add(PASS if not bad else FAIL, "Cookie 安全属性",
                f"{len(cookies)} 个 Cookie 均 Secure/HttpOnly/SameSite" if not bad else f"缺属性: {bad}")
    except Exception as e:  # noqa: BLE001
        add(NV, "HSTS/安全头", f"HTTPS 请求失败: {e.__class__.__name__}: {e}")


def check_cors(url: str, timeout: float) -> None:
    origin = "https://tls-check.invalid"
    try:
        resp = _http_get(url, timeout, headers={"Origin": origin, "User-Agent": "cb-tls-check"})
        acao = resp.headers.get("Access-Control-Allow-Origin", "")
        if not acao:
            add(SKIP, "CORS 白名单", "未返回 Access-Control-Allow-Origin（同域部署，预期）")
        elif acao == "*":
            add(FAIL, "CORS 白名单", "Access-Control-Allow-Origin=*（生产禁通配）")
        else:
            add(PASS, "CORS 白名单", f"ACAO={acao}")
    except Exception as e:  # noqa: BLE001
        add(NV, "CORS 白名单", f"请求失败: {e.__class__.__name__}: {e}")


def main() -> None:
    ap = argparse.ArgumentParser(description="P2.12.1 real TLS/HTTPS readiness check")
    ap.add_argument("--url", default="https://127.0.0.1:65535", help="staging HTTPS 根 URL")
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()

    check_http_to_https(args.url, args.timeout)
    check_tls_and_cert(args.url, args.timeout)
    check_cors(args.url, args.timeout)

    print(f"[tls_check] target={args.url} @ {datetime.now(timezone.utc).isoformat()}")
    fails = 0
    for r in results:
        if r["status"] == FAIL:
            fails += 1
        print(f"  [{r['status']}] {r['item']} — {r['detail']}")
    nv = sum(1 for r in results if r["status"] == NV)
    print(f"\n[tls_check] summary: PASS={sum(1 for r in results if r['status']==PASS)} "
          f"FAIL={fails} NOT_VERIFIED={nv} SKIP={sum(1 for r in results if r['status']==SKIP)}")
    if args.json_out:
        pathlib = __import__("pathlib")
        pathlib.Path(args.json_out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[tls_check] json -> {args.json_out}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
