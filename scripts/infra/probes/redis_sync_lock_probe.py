"""P2.9 TASK-09 real Redis distributed lock probe (drives the ACTUAL app lock store).

Exercises ``app.services.sync_lock.RedisSyncLockStore`` + ``acquire_sync_lock`` /
``release_sync_lock`` against a REAL redis-server:

  basic  : acquire (SET NX PX) mutual exclusion; multi-instance second client blocked;
           duplicate delivery blocked; TTL expiry -> lock auto-recoverable;
           safe release (wrong token cannot delete; owner token deletes); reacquire after release.
  down   : with the server stopped, acquire must RAISE (surface failure, not silently pass).
  ping   : after restart, PING + acquire succeed again (recovery).

Env: REDIS_URL (redis://127.0.0.1:PORT/0). Exit 0 = PASS, 1 = FAIL.
"""
from __future__ import annotations

import os
import sys
import time

import redis

# Make app importable when run from the repo (orchestrator sets PYTHONPATH too).
_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_BACKEND = os.path.join(_REPO, "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.services.sync_lock import (  # noqa: E402
    RedisSyncLockStore,
    acquire_sync_lock,
    release_sync_lock,
    sync_lock_key,
)

_RESULTS: list[tuple[str, bool, str]] = []


def check(name, cond, detail=""):
    _RESULTS.append((name, bool(cond), detail))
    print(f"[redis_lock] {'PASS' if cond else 'FAIL'} :: {name}" + (f" :: {detail}" if detail else ""))


def _client(url, timeout=2.0):
    return redis.Redis.from_url(url, decode_responses=True,
                                socket_connect_timeout=timeout, socket_timeout=timeout)


def mode_basic(url):
    r = _client(url)
    r.flushdb()
    store = RedisSyncLockStore(r)
    key = sync_lock_key(424242, 7)

    # mutual exclusion (single lock holder)
    tok_a = "tokenA"
    check("acquire (SET NX PX) succeeds", store.acquire(key, tok_a, 60) is True)
    check("second acquire blocked (mutual exclusion / duplicate delivery)",
          store.acquire(key, "tokenB", 60) is False)

    # multi-instance: a SECOND, independent client sees the same lock
    r2 = _client(url)
    store2 = RedisSyncLockStore(r2)
    check("multi-instance: second client blocked (shared lock)", store2.acquire(key, "tokenC", 60) is False)

    # safe release: wrong token must not delete
    check("safe release: wrong token cannot delete", store.release(key, "tokenB") is False)
    check("still locked after wrong-token release", store.is_locked(key) is True)
    # owner token releases
    check("safe release: owner token deletes", store.release(key, tok_a) is True)
    check("unlocked after owner release", store.is_locked(key) is False)
    # reacquire after release
    check("reacquire after release succeeds", store.acquire(key, "tokenD", 60) is True)
    store.release(key, "tokenD")

    # TTL expiry -> recoverable (worker crash / SIGKILL)
    key2 = sync_lock_key(424242, 8)
    check("acquire short TTL", store.acquire(key2, "tokTtl", 1) is True)
    ttl_ms = r.pttl(key2)
    check("PX TTL applied (~1000ms)", 0 < ttl_ms <= 1000, f"pttl={ttl_ms}ms")
    time.sleep(1.25)
    check("lock auto-expires after TTL (crash recoverable)", store.is_locked(key2) is False)
    check("re-acquire after expiry succeeds (lock recoverable)", store.acquire(key2, "tokNew", 60) is True)
    store.release(key2, "tokNew")

    # module-level helpers with injected store
    tok = acquire_sync_lock(424242, 9, ttl_seconds=30, store=store)
    check("acquire_sync_lock helper returns token", isinstance(tok, str) and len(tok) > 0)
    check("release_sync_lock helper releases own token", release_sync_lock(424242, 9, tok, store=store) is True)


def mode_down(url):
    r = _client(url, timeout=1.0)
    store = RedisSyncLockStore(r)
    key = sync_lock_key(424242, 10)
    raised = False
    err = ""
    try:
        store.acquire(key, "tok", 30)
    except Exception as exc:  # noqa: BLE001 - any connection error is a surfaced failure
        raised = True
        err = type(exc).__name__
    check("broker-down: acquire RAISES (failure surfaced, not silent success)", raised, err)
    sys.exit(0 if raised else 1)


def mode_ping(url):
    r = _client(url, timeout=3.0)
    pong = r.ping()
    check("PING after restart", pong is True)
    store = RedisSyncLockStore(r)
    check("acquire works after recovery", store.acquire(sync_lock_key(424242, 11), "tokRecover", 30) is True)
    store.release(sync_lock_key(424242, 11), "tokRecover")


def main():
    if len(sys.argv) < 2:
        print("usage: redis_sync_lock_probe.py <basic|down|ping>")
        sys.exit(2)
    url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")
    mode = sys.argv[1]
    if mode == "basic":
        mode_basic(url)
    elif mode == "down":
        mode_down(url)
    elif mode == "ping":
        mode_ping(url)
    else:
        print(f"unknown mode {mode}")
        sys.exit(2)

    if mode in ("basic", "ping"):
        passed = sum(1 for _, ok, _ in _RESULTS if ok)
        failed = len(_RESULTS) - passed
        print(f"\n[redis_lock] checks: {passed} passed, {failed} failed")
        if failed:
            print("[redis_lock] RESULT: FAIL")
            sys.exit(1)
        print("[redis_lock] RESULT: PASS")
        sys.exit(0)


if __name__ == "__main__":
    main()
