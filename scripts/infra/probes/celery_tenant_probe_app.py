"""Probe Celery app proving TENANT ISOLATION under a REAL worker + REAL MySQL.

It imports the REAL application layer (``app.db.session.SessionLocal`` and
``app.security.tenant.TenantScopedRepository`` via ``app.repositories.store``), so the
isolation proof exercises the SAME code path the running app uses - not a reimplementation.

Tasks (dedicated queue ``infra_tenant`` so the main app worker never consumes them):
  infra_tenant.ping               -> {"pong": True}
  infra_tenant.list_stores(org)   -> store ids visible inside TenantContext(org)
  infra_tenant.cross_tenant_get   -> does get_scoped()/get() leak a foreign-tenant row?

Broker/backend from REDIS_URL (fallback CELERY_BROKER_URL). DB from DATABASE_URL.
"""
from __future__ import annotations

import os

from celery import Celery

BROKER = os.environ.get("CELERY_BROKER_URL") or os.environ.get("REDIS_URL") or "redis://127.0.0.1:6380/0"

app = Celery("infra_tenant", broker=BROKER, backend=BROKER)
app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    result_expires=600,
    broker_connection_retry_on_startup=True,
    task_default_queue="infra_tenant",
)


@app.task(name="infra_tenant.ping")
def ping() -> dict:
    return {"pong": True}


@app.task(name="infra_tenant.list_stores")
def list_stores(org_id: int) -> dict:
    from app.db.session import SessionLocal
    from app.repositories.store import StoreRepository
    from app.security.tenant import TenantContext

    with SessionLocal() as session:
        repo = StoreRepository(session, TenantContext(organization_id=org_id))
        rows = repo.list()
        return {
            "org_id": int(org_id),
            "store_ids": sorted(int(r.id) for r in rows),
            "org_ids": sorted({int(r.organization_id) for r in rows}),
        }


@app.task(name="infra_tenant.cross_tenant_get")
def cross_tenant_get(org_id: int, store_id: int) -> dict:
    from app.db.session import SessionLocal
    from app.repositories.store import StoreRepository
    from app.security.tenant import TenantAccessError, TenantContext

    with SessionLocal() as session:
        repo = StoreRepository(session, TenantContext(organization_id=org_id))
        scoped = repo.get_scoped(store_id)
        try:
            repo.get(store_id)
            strict = "visible"
        except TenantAccessError:
            strict = "tenant_access_denied"
        return {
            "org_id": int(org_id),
            "store_id": int(store_id),
            "get_scoped_visible": scoped is not None,
            "get_strict": strict,
        }
