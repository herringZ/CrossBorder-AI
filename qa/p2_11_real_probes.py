"""P2.11 QA - REAL-INFRASTRUCTURE evidence probes (TASK-14 real-evidence compilation).

Runs against a REAL Redis (default redis://127.0.0.1:6380/0) and a REAL MySQL 8
(default root@127.0.0.1:3307/crossborder) to turn previously NOT VERIFIED distributed
claims into measured evidence:

  1. ratelimit-multi-instance : N OS processes, each its own redis client/backend, race
     the SAME key with sliding-window limit L -> exactly L allowed (atomic Lua).
  2. ratelimit-failclosed     : dead Redis -> RateLimiter(fail_closed) raises
     RateLimitUnavailableError (503 path); fail_open yields degraded=True (non-prod).
  3. costledger-redis-concurrency : N processes reserve concurrently against a Redis
     day quota -> total reserved never exceeds the cap (atomic).
  4. costledger-mysql-persist-dedupe : CostLedger writes llm_usage_ledger on real MySQL,
     request_id dedupe on re-settle, rollback frees quota + writes no row; row survives
     a NEW session (durability).

Env:
  REDIS_URL     default redis://127.0.0.1:6380/0
  DATABASE_URL  default mysql+pymysql://root:@127.0.0.1:3307/crossborder?charset=utf8mb4
  PYTHONPATH must include backend/ (this script inserts it automatically).

Exit 0 = all PASS, 1 = any FAIL, 2 = infra unreachable (NOT VERIFIED).
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
import multiprocessing as mp

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", "backend"))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "mysql+pymysql://root:@127.0.0.1:3307/crossborder?charset=utf8mb4"
)
os.environ.setdefault("APP_ENV", "development")  # so fail_open is not force-flipped

RESULTS: list[dict] = []


def _record(name: str, passed: bool, detail: str) -> None:
    RESULTS.append({"scenario": name, "status": "PASS" if passed else "FAIL", "detail": detail})
    print(f"RESULT {name}: {'PASS' if passed else 'FAIL'} - {detail}")


def _infra_reachable() -> tuple[bool, str]:
    try:
        import redis  # noqa
        r = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=1)
        r.ping()
    except Exception as exc:  # noqa: BLE001
        return False, f"redis unreachable: {exc}"
    try:
        import pymysql
        pymysql.connect(host="127.0.0.1", port=3307, user="root", password="", database="crossborder")
    except Exception as exc:  # noqa: BLE001
        return False, f"mysql unreachable: {exc}"
    return True, "redis+mysql reachable"


# ---------------- multiprocessing workers (top-level for spawn) ---------------- #

def _rl_worker(key: str, limit: int, window: int, attempts: int, q, procidx: int) -> None:
    import redis
    from app.services.rate_limit import RedisRateLimitBackend
    be = RedisRateLimitBackend(redis.Redis.from_url(REDIS_URL))
    allowed = 0
    for _ in range(attempts):
        ok, _count, _ra = be.hit(key, limit=limit, window_seconds=window, algorithm="sliding_window")
        if ok:
            allowed += 1
    q.put((procidx, allowed))


def _quota_worker(org, prefix, est_micro, day_limit, month_limit, day_key, month_key, attempts, q, procidx) -> None:
    import redis
    from app.ai.cost_ledger import RedisQuotaStore
    qs = RedisQuotaStore(redis.Redis.from_url(REDIS_URL))
    allowed = 0
    for i in range(attempts):
        res = qs.reserve(org, f"{prefix}-{procidx}-{i}", est_micro, day_limit, month_limit,
                         day_key=day_key, month_key=month_key)
        if res.allowed:
            allowed += 1
    q.put((procidx, allowed))


# ---------------- scenarios ---------------- #

def ratelimit_multi_instance() -> None:
    import redis
    from app.services.rate_limit import RedisRateLimitBackend
    nprocs, attempts, limit, window = 4, 20, 5, 60
    key = f"qa:p211:rl:{uuid.uuid4().hex}"
    r = redis.Redis.from_url(REDIS_URL)
    r.delete(key)
    q = mp.Queue()
    procs = [mp.Process(target=_rl_worker, args=(key, limit, window, attempts, q, i)) for i in range(nprocs)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    total_allowed = 0
    while not q.empty():
        _i, a = q.get()
        total_allowed += a
    zcard = int(r.zcard(key))
    r.expire(key, 5)
    ok = total_allowed == limit and zcard == limit
    _record("ratelimit-multi-instance", ok,
            f"{nprocs} procs x {attempts} hits={nprocs*attempts}, limit={limit} -> allowed={total_allowed}, zcard={zcard} (expected exactly {limit})")


def ratelimit_failclosed() -> None:
    import redis
    from app.services.rate_limit import (
        RedisRateLimitBackend, RateLimiter, RateLimitPolicy, RateLimitUnavailableError,
    )
    dead = redis.Redis.from_url("redis://127.0.0.1:6399/0", socket_connect_timeout=0.3, socket_timeout=0.3)
    lim = RateLimiter(RedisRateLimitBackend(dead), tier="api")
    pol_closed = RateLimitPolicy(tier="api", limit=5, window_seconds=60, fail_mode="fail_closed")
    raised = False
    try:
        lim.check(pol_closed, "qa:p211:dead:1")
    except RateLimitUnavailableError:
        raised = True
    pol_open = RateLimitPolicy(tier="api", limit=5, window_seconds=60, fail_mode="fail_open")
    degraded = None
    try:
        degraded = lim.check(pol_open, "qa:p211:dead:2")
    except Exception as exc:  # noqa: BLE001
        degraded = exc
    open_ok = bool(getattr(degraded, "degraded", False) and getattr(degraded, "allowed", False))
    ok = raised and open_ok
    _record("ratelimit-failclosed", ok,
            f"dead-redis fail_closed raised={raised}; fail_open degraded_allowed={open_ok} "
            f"(reason={getattr(degraded,'reason',degraded)})")


def costledger_redis_concurrency() -> None:
    import redis
    from app.ai.cost_ledger import RedisQuotaStore
    nprocs, attempts = 4, 10
    est_micro = 1000            # 0.001 USD
    day_limit = 10 * est_micro  # 0.010 USD -> max 10 reservations
    month_limit = 100 * est_micro
    ts = uuid.uuid4().hex[:10]
    org = 990000000 + int(ts[:6], 16) % 1000000
    day_key, month_key = f"QA{ts}", f"QA{ts[:4]}"
    prefix = f"qa-p211-quota-{ts}"
    q = mp.Queue()
    procs = [mp.Process(target=_quota_worker,
                        args=(org, prefix, est_micro, day_limit, month_limit, day_key, month_key, attempts, q, i))
             for i in range(nprocs)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    total_allowed = 0
    while not q.empty():
        _i, a = q.get()
        total_allowed += a
    qs = RedisQuotaStore(redis.Redis.from_url(REDIS_URL))
    used_day, used_month = qs.usage(org, day_key=day_key, month_key=month_key)
    ok = total_allowed == 10 and used_day == day_limit
    _record("costledger-redis-concurrency", ok,
            f"{nprocs} procs x {attempts} reserves={nprocs*attempts}, est={est_micro}micro, "
            f"day_limit={day_limit}micro -> allowed={total_allowed}, used_day={used_day} (expected allowed=10 used_day={day_limit})")


def costledger_mysql_persist_dedupe() -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from app.ai.cost_ledger import CostLedger, InMemoryQuotaStore
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    ts = uuid.uuid4().hex[:12]
    rid_dup = f"qa-p211-dup-{ts}"
    rid_rb = f"qa-p211-rollback-{ts}"
    org = 1  # existing org id
    detail_bits = []
    ok = True
    try:
        with Session(engine) as s:
            led = CostLedger(s, quota_store=InMemoryQuotaStore(), day_limit_usd=5.0, month_limit_usd=100.0)
            res = led.reserve(org, rid_dup, 0.01)
            if not res.allowed:
                raise RuntimeError(f"reserve denied: {res.reason}")
            led.settle(res, actual_cost_usd=0.008, provider="fake", model="m1",
                       prompt_tokens=10, completion_tokens=5, total_tokens=15, usage_source="provider")
            cnt1 = s.execute(text("select count(*) from llm_usage_ledger where request_id=:r"), {"r": rid_dup}).scalar()
            # second reservation+settle with SAME request_id -> must dedupe (no 2nd row)
            res2 = led.reserve(org, rid_dup, 0.01)
            led.settle(res2, actual_cost_usd=0.009, provider="fake", model="m1", usage_source="provider")
            cnt2 = s.execute(text("select count(*) from llm_usage_ledger where request_id=:r"), {"r": rid_dup}).scalar()
            # rollback path (default record_error_entry=True): quota freed AND a zero-cost
            # status='error' ledger row is recorded (documented "失败调用不计费" traceability).
            rid_rb2 = f"qa-p211-rollback2-{ts}"
            before = led.quota.usage(org, day_key=res.day_key, month_key=res.month_key)
            res3 = led.reserve(org, rid_rb, 0.02)
            mid = led.quota.usage(org, day_key=res.day_key, month_key=res.month_key)
            led.rollback(res3)
            after = led.quota.usage(org, day_key=res.day_key, month_key=res.month_key)
            rb_row = s.execute(text("select cost_micro_usd,status from llm_usage_ledger where request_id=:r"), {"r": rid_rb}).fetchone()
            # rollback with record_error_entry=False -> NO ledger row at all
            res4 = led.reserve(org, rid_rb2, 0.02)
            led.rollback(res4, record_error_entry=False)
            cnt_rb2 = s.execute(text("select count(*) from llm_usage_ledger where request_id=:r"), {"r": rid_rb2}).scalar()
            s.commit()
        # durability: fresh session sees the committed row
        with Session(engine) as s2:
            row = s2.execute(text("select provider,model,cost_micro_usd,total_tokens from llm_usage_ledger where request_id=:r"), {"r": rid_dup}).fetchone()
        error_row_ok = rb_row is not None and int(rb_row[0]) == 0 and str(rb_row[1]) == "error"
        detail_bits.append(f"row_after_settle={cnt1}, row_after_resettle_dedupe={cnt2}")
        detail_bits.append(f"rollback_error_row={rb_row} (expect (0,'error')); rollback_no_record_row={cnt_rb2} (expect 0)")
        detail_bits.append(f"rollback_quota before={before[0]} mid={mid[0]} after={after[0]} (mid>before and after==before)")
        detail_bits.append(f"fresh_session_row={row}")
        ok = (cnt1 == 1 and cnt2 == 1 and error_row_ok and cnt_rb2 == 0 and row is not None
              and mid[0] > before[0] and after[0] == before[0])
    finally:
        # cleanup QA rows
        try:
            with Session(engine) as s3:
                s3.execute(text("delete from llm_usage_ledger where request_id like 'qa-p211-%'"))
                s3.commit()
        except Exception:  # noqa: BLE001
            pass
    _record("costledger-mysql-persist-dedupe", ok, "; ".join(detail_bits))


def main() -> int:
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    reach, why = _infra_reachable()
    if not reach:
        print(f"NOT VERIFIED: {why}")
        print(json.dumps({"status": "NOT_VERIFIED", "reason": why}, ensure_ascii=False))
        return 2
    print(f"infra: {why}")
    scenarios = {
        "ratelimit": [ratelimit_multi_instance, ratelimit_failclosed],
        "costledger": [costledger_redis_concurrency, costledger_mysql_persist_dedupe],
        "all": [ratelimit_multi_instance, ratelimit_failclosed,
                costledger_redis_concurrency, costledger_mysql_persist_dedupe],
    }[which]
    for fn in scenarios:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            _record(fn.__name__, False, f"exception: {type(exc).__name__}: {exc}")
    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    total = len(RESULTS)
    summary = {"status": "PASS" if passed == total else "FAIL",
               "passed": passed, "total": total, "results": RESULTS,
               "redis_url": REDIS_URL, "database_url": DATABASE_URL.replace("root:@", "root:***@")}
    out = os.path.join(HERE, "_p211_real_probes_result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"SUMMARY {passed}/{total} PASS -> {out}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    mp.set_start_method("spawn", force=True)
    raise SystemExit(main())
