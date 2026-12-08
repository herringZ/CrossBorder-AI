#!/usr/bin/env python
"""Celery 真实可靠性验证脚本（P2.11-05）。

对**真实 broker + 真实 Worker**执行端到端核验，并以退出码诚实表达结果：
  0 = VERIFIED（broker 可达 + Worker 存活 + 探针任务真实消费并返回 + 状态可查 + 幂等占位生效）
  2 = NOT VERIFIED（无 broker / 无 Worker —— 本机无 Redis/Docker 时的预期结果，绝不伪造）
  1 = FAILED（链路存在但某步断言失败）

用法：
    # 在 backend 目录、已激活 backend venv、且 Redis/Worker 已就绪时：
    python scripts/celery/verify_celery.py --broker redis://127.0.0.1:6379/0
    # 或依赖环境变量 CELERY_BROKER_URL / REDIS_URL
    python scripts/celery/verify_celery.py

说明：
- 探针任务 ``app.tasks.reliability_probe`` 无副作用；Worker 需消费 default 队列（默认全消费）。
- 本脚本不写业务库、不改业务数据，仅校验调度/消费/状态/幂等基础设施。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid

# Make ``app`` importable regardless of CWD: add <repo>/backend to sys.path.
_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "backend")
if os.path.isdir(_BACKEND) and _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Celery broker/worker reliability end-to-end.")
    parser.add_argument("--broker", default=None, help="broker URL; default from CELERY_BROKER_URL/REDIS_URL")
    parser.add_argument("--backend", default=None, help="result backend URL; default from CELERY_RESULT_BACKEND/REDIS_URL")
    parser.add_argument("--timeout", type=float, default=15.0, help="per-step timeout seconds")
    parser.add_argument("--skip-idempotency", action="store_true", help="skip redis idempotency check")
    args = parser.parse_args()

    broker = args.broker or os.environ.get("CELERY_BROKER_URL") or os.environ.get("REDIS_URL")
    steps: list[dict] = []
    summary = {"script": "verify_celery", "broker": broker, "steps": steps, "verified": False}

    def not_verified(reason: str, code: int = 2) -> int:
        summary["status"] = "NOT_VERIFIED"
        summary["reason"] = reason
        _emit(summary)
        return code

    def failed(reason: str) -> int:
        summary["status"] = "FAILED"
        summary["reason"] = reason
        _emit(summary)
        return 1

    # import app (does not connect until used)
    try:
        from app.celery_app import celery_app
    except Exception as exc:  # noqa: BLE001
        return failed(f"import app.celery_app failed: {type(exc).__name__}: {exc}")

    if broker:
        celery_app.conf.broker_url = broker
    if args.backend:
        celery_app.conf.result_backend = args.backend

    effective_broker = celery_app.conf.broker_url
    summary["broker"] = effective_broker
    summary["result_backend"] = celery_app.conf.result_backend

    # [1] broker reachable
    try:
        with celery_app.connection_for_write() as conn:
            conn.ensure_connection(max_retries=1, timeout=min(args.timeout, 5.0))
        steps.append({"step": "broker_connection", "status": "passed"})
    except Exception as exc:  # noqa: BLE001
        steps.append({"step": "broker_connection", "status": "not_verified",
                      "error": f"{type(exc).__name__}: {exc}"})
        return not_verified("broker not reachable (no Redis / broker). Real chain NOT VERIFIED.")

    # [2] live workers
    try:
        pings = celery_app.control.inspect(timeout=args.timeout).ping() or {}
    except Exception as exc:  # noqa: BLE001
        pings = {}
        steps.append({"step": "worker_ping", "status": "not_verified", "error": str(exc)})
    if not pings:
        if not any(s.get("step") == "worker_ping" for s in steps):
            steps.append({"step": "worker_ping", "status": "not_verified", "workers": []})
        return not_verified("no live Celery worker responded to ping. Real chain NOT VERIFIED.")
    steps.append({"step": "worker_ping", "status": "passed", "workers": sorted(pings.keys())})

    # [3] send probe task and wait result
    try:
        from app.tasks.reliability_tasks import reliability_probe

        async_result = reliability_probe.apply_async(args=["verify"], queue="default")
        result = async_result.get(timeout=args.timeout)
        steps.append({"step": "probe_execute", "status": "passed",
                      "task_id": async_result.id, "result": result})
    except Exception as exc:  # noqa: BLE001
        steps.append({"step": "probe_execute", "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        return failed("probe task did not complete on a real worker")

    # [4] status query
    try:
        from app.tasks.reliability import task_status

        st = task_status(celery_app, async_result.id, include_result=True)
        ok = st.get("state") == "SUCCESS"
        steps.append({"step": "task_status", "status": "passed" if ok else "failed", "state": st.get("state")})
        if not ok:
            return failed("task_status did not report SUCCESS after completion")
    except Exception as exc:  # noqa: BLE001
        steps.append({"step": "task_status", "status": "failed", "error": str(exc)})
        return failed("task_status query failed")

    # [5] distributed idempotency (Redis SET NX) — duplicate delivery should be blocked
    if not args.skip_idempotency and str(effective_broker).startswith("redis"):
        try:
            import redis

            from app.tasks.reliability import RedisIdempotencyStore

            client = redis.Redis.from_url(effective_broker)
            store = RedisIdempotencyStore(client, prefix="celery:verify:")
            key = f"probe:{uuid.uuid4().hex}"
            first = store.acquire(key, ttl_seconds=60)
            second = store.acquire(key, ttl_seconds=60)
            store.release(key)
            ok = bool(first) and not bool(second)
            steps.append({"step": "idempotency_redis", "status": "passed" if ok else "failed",
                          "first_acquire": bool(first), "second_acquire": bool(second)})
            if not ok:
                return failed("redis idempotency store did not block duplicate acquire")
        except Exception as exc:  # noqa: BLE001
            steps.append({"step": "idempotency_redis", "status": "failed", "error": str(exc)})
            return failed("redis idempotency check failed")

    summary["verified"] = True
    summary["status"] = "VERIFIED"
    _emit(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
