"""P2.11 QA - REAL Celery broker -> worker -> result evidence (TASK-14).

Starts a REAL standalone Celery worker process (solo pool) backed by a REAL Redis broker,
sends tasks over the broker, and retrieves results through the Redis result backend. Also
proves distributed idempotency via RedisIdempotencyStore (SET NX EX) against the same Redis.

Proves: real broker round-trip, real worker execution (hostname/pid in result), queue
routing, and cross-instance idempotency acquire/release semantics.

Exit 0 = PASS, 1 = FAIL, 2 = Redis unreachable (NOT VERIFIED).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", "backend"))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")
RESULT_URL = os.environ.get("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6380/1")
LOG = os.path.join(HERE, "_p211_celery_worker.log")

RESULTS: list[dict] = []


def _record(name, passed, detail):
    RESULTS.append({"scenario": name, "status": "PASS" if passed else "FAIL", "detail": detail})
    print(f"RESULT {name}: {'PASS' if passed else 'FAIL'} - {detail}")


def main() -> int:
    try:
        import redis
        redis.Redis.from_url(REDIS_URL, socket_connect_timeout=1).ping()
    except Exception as exc:  # noqa: BLE001
        print(f"NOT VERIFIED: redis unreachable: {exc}")
        return 2

    # Fresh broker state for a deterministic run.
    try:
        redis.Redis.from_url(REDIS_URL).flushdb()
        redis.Redis.from_url(RESULT_URL).flushdb()
    except Exception:  # noqa: BLE001
        pass

    from app.celery_app import celery_app

    # ---- start a REAL standalone worker (solo pool; Windows-friendly) ----
    workerlog = open(LOG, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "celery", "-A", "app.celery_app.celery_app", "worker",
         "--loglevel=info", "--pool=solo", "--concurrency=1",
         "-Q", "default,reports,sync,maintenance", "-n", f"qa_p211@{socket.gethostname()}"],
        cwd=BACKEND, stdout=workerlog, stderr=subprocess.STDOUT,
    )
    try:
        # wait for the worker to answer inspect ping (real heartbeat over broker)
        ready = False
        for _ in range(60):
            try:
                pong = celery_app.control.inspect(timeout=1.0).ping()
                if pong:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1)
        _record("celery-worker-online", ready,
                f"worker process pid={proc.pid}; inspect.ping answered={ready}")
        if not ready:
            tail = open(LOG, encoding="utf-8", errors="replace").read()[-1500:]
            print(tail)
            return 1

        # ---- ping task round-trip (broker -> worker -> result backend) ----
        r1 = celery_app.send_task("app.tasks.ping", queue="default")
        res1 = r1.get(timeout=30)
        ok1 = bool(res1 and res1.get("pong") is True and res1.get("pid"))
        _record("celery-broker-worker-result", ok1,
                f"app.tasks.ping -> {res1} (worker hostname/pid prove real remote execution)")

        # ---- reliability_probe with marker, verify routing/queue ----
        marker = f"qa-p211-{uuid.uuid4().hex[:8]}"
        r2 = celery_app.send_task("app.tasks.reliability_probe", args=[marker], queue="default")
        res2 = r2.get(timeout=30)
        ok2 = bool(res2 and res2.get("marker") == marker and res2.get("queue") == "default" and res2.get("pid"))
        _record("celery-probe-routing", ok2,
                f"reliability_probe(marker={marker}) -> {res2}")

        # ---- distributed idempotency via Redis SET NX (cross-instance semantics) ----
        from app.tasks.reliability import RedisIdempotencyStore
        store_a = RedisIdempotencyStore(redis.Redis.from_url(REDIS_URL), prefix="celery:idem:qa:")
        store_b = RedisIdempotencyStore(redis.Redis.from_url(REDIS_URL), prefix="celery:idem:qa:")
        ikey = f"probe:{uuid.uuid4().hex}"
        first = store_a.acquire(ikey, ttl_seconds=30)
        second = store_b.acquire(ikey, ttl_seconds=30)   # different client = different 'instance'
        seen = store_b.seen(ikey)
        store_a.release(ikey)
        third = store_b.acquire(ikey, ttl_seconds=30)
        ok3 = (first is True and second is False and seen is True and third is True)
        _record("celery-idempotency-redis", ok3,
                f"acquire#1={first} acquire#2={second} seen={seen} after-release={third} (expect T,F,T,F->after release T)")

        # ---- worker introspection: registered tasks include app.tasks.ping ----
        stats = celery_app.control.inspect(timeout=3).stats() or {}
        names = []
        for _w, s in stats.items():
            names = list((s or {}).get("total", {}).keys())
        ok4 = any("app.tasks.ping" in n for n in names)
        _record("celery-worker-registered-tasks", ok4,
                f"worker registered {len(names)} tasks incl app.tasks.ping={ok4}")
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=15)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        workerlog.close()

    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    total = len(RESULTS)
    summary = {"status": "PASS" if passed == total else "FAIL", "passed": passed, "total": total,
               "redis_broker": REDIS_URL, "result_backend": RESULT_URL, "results": RESULTS}
    out = os.path.join(HERE, "_p211_celery_real_result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"SUMMARY {passed}/{total} PASS -> {out}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
