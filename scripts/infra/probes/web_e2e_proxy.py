"""Tiny static + /api reverse proxy for the P2.9 Web browser E2E.

Serves the REAL built SPA ('' → same-origin relative ``/api``) and proxies any ``/api/*``
request to the REAL FastAPI backend (``app.main:app``) running on a local MySQL 8 + Redis.
This lets a real browser (ego-browser) exercise the production frontend bundle against the
production backend code path (auth middleware, JWT, tenant context, stats APIs) without
needing the vite dev server or a Docker gateway.

Usage: python web_e2e_proxy.py --port 5188 --backend http://127.0.0.1:8020 --dist <frontend/dist>
"""
from __future__ import annotations

import argparse
import os
import posixpath
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_handler(dist_dir: str, backend: str):
    backend = backend.rstrip("/")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _proxy(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            url = backend + self.path
            req = urllib.request.Request(url, data=body, method=self.command)
            for h in ("Content-Type", "Authorization", "Accept", "Accept-Language"):
                v = self.headers.get(h)
                if v:
                    req.add_header(h, v)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    payload = resp.read()
                    self.send_response(resp.status)
                    ctype = resp.headers.get("Content-Type", "application/json")
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
            except urllib.error.HTTPError as e:
                payload = e.read()
                self.send_response(e.code)
                self.send_header("Content-Type", e.headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except Exception as exc:  # noqa: BLE001
                msg = f'{{"detail":"proxy_error: {exc}"}}'.encode()
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)

        def _static(self):
            rel = self.path.split("?", 1)[0].split("#", 1)[0]
            rel = posixpath.normpath(rel).lstrip("/")
            full = os.path.join(dist_dir, rel)
            if rel == "" or rel == "." or not os.path.isfile(full):
                # SPA fallback: unknown non-/api path -> index.html
                full = os.path.join(dist_dir, "index.html")
            try:
                with open(full, "rb") as fh:
                    payload = fh.read()
            except FileNotFoundError:
                self.send_error(404)
                return
            ext = os.path.splitext(full)[1].lower()
            ctype = {
                ".html": "text/html; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".json": "application/json",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".ico": "image/x-icon",
            }.get(ext, "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if self.path.startswith("/api"):
                self._proxy()
            else:
                self._static()

        def do_POST(self):
            self._proxy()

        def do_PUT(self):
            self._proxy()

        def do_PATCH(self):
            self._proxy()

        def do_DELETE(self):
            self._proxy()

        def log_message(self, fmt, *args):  # quiet
            return

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5188)
    ap.add_argument("--backend", default="http://127.0.0.1:8020")
    ap.add_argument("--dist", required=True)
    args = ap.parse_args()
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.dist, args.backend))
    print(f"[web_e2e_proxy] serving {args.dist} + /api -> {args.backend} on http://127.0.0.1:{args.port}")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
