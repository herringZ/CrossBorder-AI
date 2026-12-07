"""Seed + verify TENANT ISOLATION for the real Celery worker (real MySQL 8).

Subcommands:
  seed   Create TWO organizations (A, B) with 2 stores each via DATABASE_URL (run with the
         MIGRATOR account: ``organizations`` is read-only for the runtime account). Writes a
         small JSON state file (path from TENANT_PROBE_STATE) with both org ids and their
         store ids so ``run`` can assert on them. Idempotent (cleans prior probe rows).
  run    Read the state file and drive the probe Celery worker through the real Redis broker:
           - list_stores(A) returns exactly A's stores, all organization_id == A
           - list_stores(B) returns exactly B's stores, all organization_id == B
           - A's and B's store id sets are DISJOINT (no cross-tenant leakage)
           - cross_tenant_get(A, B_store): get_scoped -> not visible; get -> TenantAccessError
           - cross_tenant_get(A, A_store): get_scoped -> visible
         Exit 0 = PASS, 1 = FAIL.

Env: DATABASE_URL, REDIS_URL, TENANT_PROBE_STATE.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid

STATE_PATH = os.environ.get("TENANT_PROBE_STATE", os.path.join(os.path.dirname(__file__), "_tenant_probe_state.json"))
SLUG_PREFIX = "infra-tenant-probe"


def cmd_seed() -> None:
    from sqlalchemy import delete, select

    from app.db.session import SessionLocal
    from app.models.organization import Organization
    from app.models.store import Store

    with SessionLocal() as s:
        # idempotent cleanup of prior probe tenants
        old_orgs = s.execute(
            select(Organization).where(Organization.slug.like(f"{SLUG_PREFIX}%"))
        ).scalars().all()
        for o in old_orgs:
            s.execute(delete(Store).where(Store.organization_id == o.id))
            s.delete(o)
        s.flush()

        result = {}
        for label in ("A", "B"):
            org = Organization(name=f"infra-tenant-{label}", slug=f"{SLUG_PREFIX}-{label}-{uuid.uuid4().hex[:8]}")
            s.add(org)
            s.flush()
            store_ids = []
            for n in range(2):
                st = Store(
                    organization_id=org.id,
                    name=f"infra-tenant-{label}-store-{n}",
                    external_store_id=f"ext-{label}-{uuid.uuid4().hex[:8]}",
                )
                s.add(st)
                s.flush()
                store_ids.append(int(st.id))
            result[label] = {"org_id": int(org.id), "store_ids": sorted(store_ids)}
        s.commit()

    with open(STATE_PATH, "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    print(f"[tenant_probe] seeded: A={result['A']} B={result['B']} state={STATE_PATH}")


def _wait_for_worker(ping, timeout: int = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if ping.delay().get(timeout=5).get("pong"):
                return
        except Exception:  # noqa: BLE001
            time.sleep(2)
    sys.exit("[tenant_probe] probe worker not reachable")


def cmd_run() -> None:
    from celery_tenant_probe_app import cross_tenant_get, list_stores, ping

    with open(STATE_PATH, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    a, b = state["A"], state["B"]

    _wait_for_worker(ping)

    ra = list_stores.delay(a["org_id"]).get(timeout=30)
    rb = list_stores.delay(b["org_id"]).get(timeout=30)
    assert ra["store_ids"] == a["store_ids"], f"A expected {a['store_ids']} got {ra}"
    assert ra["org_ids"] == [a["org_id"]], f"A must only see org {a['org_id']}: {ra}"
    assert rb["store_ids"] == b["store_ids"], f"B expected {b['store_ids']} got {rb}"
    assert rb["org_ids"] == [b["org_id"]], f"B must only see org {b['org_id']}: {rb}"
    assert set(ra["store_ids"]).isdisjoint(rb["store_ids"]), "cross-tenant store leak!"
    print(f"[tenant_probe] list_stores isolation OK: A={ra['store_ids']} B={rb['store_ids']} (disjoint)")

    # cross-tenant access attempts: A trying to read a B store
    leak = cross_tenant_get.delay(a["org_id"], b["store_ids"][0]).get(timeout=30)
    assert leak["get_scoped_visible"] is False, f"cross-tenant get_scoped leaked: {leak}"
    assert leak["get_strict"] == "tenant_access_denied", f"strict get must be denied: {leak}"
    print(f"[tenant_probe] cross-tenant read DENIED OK: get_scoped_visible=False, get={leak['get_strict']}")

    # same-tenant access still works
    own = cross_tenant_get.delay(a["org_id"], a["store_ids"][0]).get(timeout=30)
    assert own["get_scoped_visible"] is True, f"own-tenant read should be visible: {own}"
    print(f"[tenant_probe] own-tenant read OK: get_scoped_visible=True, get={own['get_strict']}")

    print("[tenant_probe] RESULT: PASS - tenant isolation enforced under real Celery worker + real MySQL")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "seed":
        cmd_seed()
    elif cmd == "run":
        cmd_run()
    else:
        sys.exit("usage: celery_tenant_probe_client.py {seed|run}")


if __name__ == "__main__":
    main()
