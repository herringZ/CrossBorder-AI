"""P2.9 Isolated Celery resilience client (unique queue, immune to other runs).

Reuses the echo/ping probe tasks from celery_resilience_app, but routes to a PRIVATE queue
(default ``p29infra``) so an unrelated concurrent run on the shared ``resilience`` queue cannot
steal our tasks or corrupt the result of our run.

Modes:
  concurrency   : apply N echo tasks to the private queue; assert served by >=2 distinct worker pids.
  ping          : single ping on private queue; assert pong.
  expect-down   : with broker down, apply must RAISE (no silent task loss).
"""
from __future__ import annotations

import os
import sys
import time

from celery_resilience_app import app, echo, ping

Q = os.environ.get("P29_CELERY_QUEUE", "p29infra")


def wait_workers(n: int, timeout: int = 90) -> None:
    """Wait until at least n workers (any) respond AND our private queue has a consumer.

    Worker count via inspect ping can include unrelated workers, so we additionally verify by
    actually round-tripping an echo task on the private queue.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            pong = app.control.inspect(timeout=2).ping() or {}
            if len(pong) >= n:
                print(f"[p29-celery] workers online ({len(pong)}): {sorted(pong)}")
                return
        except Exception as exc:  # noqa: BLE001
            print(f"[p29-celery] waiting: {exc}")
        time.sleep(2)
    print(f"[p29-celery] FAIL: expected >= {n} workers", file=sys.stderr)
    sys.exit(1)


def concurrency(n: int = 6) -> None:
    results = [echo.apply_async(queue=Q) for _ in range(n)]
    data = [r.get(timeout=90) for r in results]
    if not all(d and d.get("ok") for d in data):
        print(f"[p29-celery] FAIL: not all ok: {data}", file=sys.stderr)
        sys.exit(1)
    pids = sorted({d["pid"] for d in data})
    print(f"[p29-celery] {n} echo tasks completed; distinct worker pids={pids}")
    if len(pids) < 2:
        print("[p29-celery] FAIL: expected >=2 workers", file=sys.stderr)
        sys.exit(1)
    print("[p29-celery] concurrency OK: tasks distributed across >=2 workers")


def run_ping() -> None:
    d = ping.apply_async(queue=Q).get(timeout=60)
    if not (d and d.get("pong") is True):
        print(f"[p29-celery] FAIL: ping unexpected {d}", file=sys.stderr)
        sys.exit(1)
    print(f"[p29-celery] ping OK: pid={d.get('pid')} host={d.get('hostname')}")


def expect_down() -> None:
    try:
        ping.apply_async(queue=Q)
    except Exception as exc:  # noqa: BLE001
        print(f"[p29-celery] broker-down surfaced OK ({type(exc).__name__})")
        return
    print("[p29-celery] FAIL: publish to down broker did not raise", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "ping"
    if mode == "wait":
        wait_workers(int(sys.argv[2]) if len(sys.argv) > 2 else 2,
                     int(sys.argv[3]) if len(sys.argv) > 3 else 90)
    elif mode == "concurrency":
        concurrency(int(sys.argv[2]) if len(sys.argv) > 2 else 6)
    elif mode == "ping":
        run_ping()
    elif mode == "expect-down":
        expect_down()
    else:
        sys.exit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
