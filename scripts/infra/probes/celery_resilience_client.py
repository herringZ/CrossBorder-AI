"""P2.8-05 Celery 韧性探针 client：并发 / 重启后可用 / 断连即报错。

用法：
  python celery_resilience_client.py wait-workers <N> [timeout]   # 等待 N 个 worker 上线
  python celery_resilience_client.py concurrency                  # 8 个 echo，断言多 worker 分摊(>=2 pid)
  python celery_resilience_client.py ping                         # 单个 ping 断言 pong
  python celery_resilience_client.py expect-broker-down           # broker 不可达时提交必须抛错
"""
from __future__ import annotations

import sys
import time

from celery_resilience_app import echo, ping, app

QUEUE = "resilience"


def wait_workers(n: int, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            pong = app.control.inspect(timeout=3).ping() or {}
            if len(pong) >= n:
                print(f"[resilience] workers online ({len(pong)}): {sorted(pong)}")
                return
        except Exception as exc:  # noqa: BLE001
            print(f"[resilience] waiting workers: {exc}")
        time.sleep(3)
    print(f"[resilience] FAIL: expected >= {n} workers online", file=sys.stderr)
    sys.exit(1)


def run_concurrency() -> None:
    n = 8
    results = [echo.apply_async(queue=QUEUE) for _ in range(n)]
    data = [r.get(timeout=90) for r in results]
    if not all(d and d.get("ok") for d in data):
        print(f"[resilience] FAIL: not all echo tasks ok: {data}", file=sys.stderr)
        sys.exit(1)
    pids = {d["pid"] for d in data}
    print(f"[resilience] {n} echo tasks completed; distinct worker pids={sorted(pids)}")
    if len(pids) < 2:
        print("[resilience] FAIL: expected tasks served by >=2 workers (concurrency)", file=sys.stderr)
        sys.exit(1)
    print("[resilience] concurrency OK: tasks distributed across >=2 workers")


def run_ping() -> None:
    r = ping.apply_async(queue=QUEUE)
    d = r.get(timeout=60)
    if not (d and d.get("pong") is True):
        print(f"[resilience] FAIL: ping result unexpected: {d}", file=sys.stderr)
        sys.exit(1)
    print(f"[resilience] ping OK: pid={d.get('pid')} host={d.get('hostname')}")


def run_expect_broker_down() -> None:
    try:
        ping.apply_async(queue=QUEUE)
    except Exception as exc:  # noqa: BLE001
        print(f"[resilience] broker-down surfaced OK ({type(exc).__name__}: {exc})")
        return
    print("[resilience] FAIL: publish to down broker did not raise (would silently lose task)", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "ping"
    if mode == "wait-workers":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 2
        t = int(sys.argv[3]) if len(sys.argv) > 3 else 120
        wait_workers(n, t)
    elif mode == "concurrency":
        run_concurrency()
    elif mode == "ping":
        run_ping()
    elif mode == "expect-broker-down":
        run_expect_broker_down()
    else:
        sys.exit(f"[resilience] unknown mode: {mode}")


if __name__ == "__main__":
    main()
