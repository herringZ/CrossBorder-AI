"""核对 docs/API_SPEC.md 与实际 FastAPI 路由一致性（轻量静态校验）。

用法：python scripts/ci/check_api_spec.py
"""
from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

EXPECTED = {
    ("GET", "/"),
    ("GET", "/health/live"),
    ("GET", "/health"),
    ("GET", "/api/v1/whoami"),
    ("GET", "/api/v1/stores"),
    ("GET", "/api/v1/stores/{store_id}"),
    ("POST", "/api/v1/stores/{store_id}/unbind"),
    ("POST", "/api/v1/stores/{store_id}/reauth"),
    ("GET", "/api/v1/stores/{store_id}/authorization"),
    ("GET", "/api/v1/approvals"),
    ("POST", "/api/v1/approvals"),
    ("GET", "/api/v1/approvals/{request_id}"),
    ("POST", "/api/v1/approvals/{request_id}/approve"),
    ("POST", "/api/v1/approvals/{request_id}/reject"),
    ("GET", "/api/v1/oauth/authorize"),
    ("GET", "/api/v1/oauth/callback"),
    ("GET", "/api/v1/oauth/status"),
}


def main() -> None:
    import app.main as m  # noqa: PLC0415

    actual = {
        (method, route.path)
        for route in m.app.routes
        for method in (getattr(route, "methods", None) or set())
        if getattr(route, "path", "") in {p for _, p in EXPECTED}
    }
    missing_routes = EXPECTED - actual
    if missing_routes:
        sys.exit(f"[check_api_spec] routes missing in app: {sorted(missing_routes)}")

    doc = (REPO / "docs" / "API_SPEC.md").read_text(encoding="utf-8")
    missing_doc = [p for _, p in EXPECTED if p not in doc]
    if missing_doc:
        sys.exit(f"[check_api_spec] paths missing in API_SPEC.md: {sorted(set(missing_doc))}")

    print(f"[check_api_spec] OK: {len(EXPECTED)} endpoints present in app.routes and API_SPEC.md")


if __name__ == "__main__":
    main()
