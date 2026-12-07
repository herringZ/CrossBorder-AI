"""Standalone probe Celery app (real Redis broker) to prove retry + idempotency mechanics.

Tasks:
  infra_probe.ping      -> {"pong": True}
  infra_probe.flaky     -> retries twice (max_retries 3), then succeeds with retries=2
  infra_probe.idem      -> idempotent via Redis SET NX per job_id: first=True, duplicate=False

Broker/backend from REDIS_URL (default redis://127.0.0.1:6380/0).
"""
from __future__ import annotations

import os

import redis
from celery import Celery

BROKER = os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")

app = Celery("infra_probe", broker=BROKER, backend=BROKER)
app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    result_expires=600,
    broker_connection_retry_on_startup=True,
    # Dedicated queue so the main app worker (default 'celery' queue) never consumes
    # probe tasks it cannot route (would raise NotRegistered).
    task_default_queue="infra_probe",
)


@app.task(name="infra_probe.ping")
def ping() -> dict:
    return {"pong": True}


@app.task(name="infra_probe.flaky", bind=True, max_retries=3, default_retry_delay=1)
def flaky(self) -> dict:  # noqa: ANN001
    # Fail the first two attempts (via Celery Retry), succeed on the third.
    if self.request.retries < 2:
        raise self.retry(exc=RuntimeError(f"transient failure at attempt {self.request.retries}"))
    return {"ok": True, "retries": self.request.retries}


@app.task(name="infra_probe.idem")
def idem(job_id: str) -> dict:
    r = redis.Redis.from_url(BROKER, decode_responses=True)
    first = bool(r.set(f"infra_probe:idem:{job_id}", "1", nx=True, ex=300))
    return {"job_id": job_id, "first": first}
