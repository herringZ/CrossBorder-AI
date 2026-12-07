"""Real Redis probe (uses redis-py). Proves connection, cache read/write, distributed lock,
and multi-instance SET NX dedup against a REAL redis-server.

Usage:
  python redis_probe.py basic          # run all functional checks (exit 0 = pass)
  python redis_probe.py ping           # only PING
  python redis_probe.py expect-down    # assert server is unreachable (disconnect test)

Env:
  REDIS_URL  e.g. redis://127.0.0.1:6380/0
"""
from __future__ import annotations

import os
import sys
import uuid

import redis


def url() -> str:
    return os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")


def _client() -> "redis.Redis":
    return redis.Redis.from_url(
        url(), socket_connect_timeout=3, socket_timeout=3, decode_responses=True
    )


def run_ping() -> None:
    r = _client()
    assert r.ping() is True
    print("[redis_probe] PING -> PONG OK")


def run_expect_down() -> None:
    r = _client()
    try:
        r.ping()
    except Exception as exc:  # noqa: BLE001
        print(f"[redis_probe] expected-down OK ({type(exc).__name__}: {exc})")
        return
    print("[redis_probe] FAIL: server still reachable while expected down")
    sys.exit(1)


def run_basic() -> None:
    r = _client()
    assert r.ping() is True
    info = r.info()
    ver = info.get("redis_version")
    print(f"[redis_probe] connected: redis_version={ver} mode={info.get('redis_mode')}")

    # 1) cache read/write
    k = f"cache:probe:{uuid.uuid4().hex}"
    r.set(k, "v1", ex=30)
    v = r.get(k)
    r.delete(k)
    assert v == "v1", f"cache get mismatch: {v!r}"
    print("[redis_probe] cache SET/GET/DELETE OK")

    # 2) distributed lock (SET NX EX) mutual exclusion
    lk = f"lock:probe:{uuid.uuid4().hex}"
    ok1 = r.set(lk, "owner1", nx=True, ex=60)
    ok2 = r.set(lk, "owner2", nx=True, ex=60)
    assert ok1 is True, "first lock acquire should succeed"
    assert not ok2, "second lock acquire must fail (mutual exclusion)"
    r.delete(lk)
    print(f"[redis_probe] distributed lock mutual exclusion OK (first={ok1!r} second={ok2!r})")

    # 3) multi-instance dedup (two independent connections race on same key)
    c1 = _client()
    c2 = _client()
    dk = f"dedup:probe:{uuid.uuid4().hex}"
    first = c1.set(dk, "1", nx=True, ex=120)
    second = c2.set(dk, "1", nx=True, ex=120)
    assert first is True, "first instance should win SET NX"
    assert not second, "second instance must lose SET NX (dedup)"
    c1.delete(dk)
    print(f"[redis_probe] multi-instance SET NX dedup OK (first={first!r} second={second!r})")

    # 4) reconnection via a fresh client (client lifecycle recovery)
    r.close()
    r2 = _client()
    assert r2.ping() is True
    print("[redis_probe] fresh-client reconnect OK")

    print("[redis_probe] BASIC RESULT: PASS")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "basic"
    if mode == "ping":
        run_ping()
    elif mode == "expect-down":
        run_expect_down()
    elif mode == "basic":
        run_basic()
    else:
        sys.exit(f"[redis_probe] unknown mode: {mode}")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print(f"[redis_probe] FAIL: {exc}")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        print(f"[redis_probe] ERROR: {type(exc).__name__}: {exc}")
        sys.exit(2)
