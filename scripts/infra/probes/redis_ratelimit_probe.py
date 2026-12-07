"""P2.8-05 真实 Redis 限流探针。

验证（真实 redis-server）：
  store   : app 的 RedisRateLimitStore（INCR+EXPIRE）真实计数/阈值/多实例共享/窗口过期。
  outage  : Redis 不可达时 RedisRateLimitStore.incr 必须**抛错**（基础设施把故障暴露出来，
            上层才能 fail-closed；不得静默放行）。
  policy  : 实测当前应用限流策略 —— 当限流存储故障时 check_rate_limit 是 fail-open 还是 fail-closed。
            （输出 POLICY=FAIL_OPEN / POLICY=FAIL_CLOSED；供报告如实记录。）

环境：REDIS_URL=redis://127.0.0.1:6380/0；需 PYTHONPATH 指向 backend（import app.*）。
exit 0 = 探针执行成功（policy 分类本身不改变退出码）。
"""
from __future__ import annotations

import os
import sys
import time
import uuid

import redis

# 需要 backend 在 sys.path（verify 脚本会设置 PYTHONPATH=backend）
from app.services.rate_limit import RedisRateLimitStore, check_rate_limit, RateLimitedError  # noqa: E402


def _client(url: str, timeout: float = 3.0) -> redis.Redis:
    return redis.Redis.from_url(url, socket_connect_timeout=timeout, socket_timeout=timeout,
                                decode_responses=True)


def _url() -> str:
    return os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")


def run_store() -> None:
    url = _url()
    r = _client(url)
    assert r.ping() is True
    store = RedisRateLimitStore(r)

    key = f"ratelimit:probe:{uuid.uuid4().hex}"
    counts = [store.incr(key, 60) for _ in range(5)]
    assert counts == [1, 2, 3, 4, 5], f"incr sequence unexpected: {counts}"
    ttl = r.ttl(key)
    assert ttl and ttl > 0, f"expected positive TTL on first incr, got {ttl}"
    print(f"[ratelimit_probe] RedisRateLimitStore INCR+EXPIRE OK: {counts} ttl={ttl}")
    r.delete(key)

    # 多实例共享计数（两个独立连接 = 两个 worker 实例）
    c1, c2 = _client(url), _client(url)
    s1, s2 = RedisRateLimitStore(c1), RedisRateLimitStore(c2)
    key2 = f"ratelimit:multi:{uuid.uuid4().hex}"
    seq = [s1.incr(key2, 60), s2.incr(key2, 60), s1.incr(key2, 60), s2.incr(key2, 60)]
    assert seq == [1, 2, 3, 4], f"multi-instance shared counter unexpected: {seq}"
    print(f"[ratelimit_probe] multi-instance shared counter OK: {seq}")
    c1.delete(key2)

    # 窗口过期：小窗口后计数重置
    key3 = f"ratelimit:window:{uuid.uuid4().hex}"
    first = store.incr(key3, 1)
    time.sleep(1.3)
    second = store.incr(key3, 1)
    assert first == 1 and second == 1, f"window reset unexpected: first={first} second={second}"
    print("[ratelimit_probe] fixed-window expiry OK (count reset after window)")
    r.delete(key3)

    # 阈值：>limit 触发
    key4 = f"ratelimit:limit:{uuid.uuid4().hex}"
    limit = 3
    over = [store.incr(key4, 60) for _ in range(limit + 1)]
    assert over[-1] > limit, f"threshold not exceeded: {over}"
    print(f"[ratelimit_probe] threshold OK: {over} (>{limit} detected)")
    r.delete(key4)


def run_outage() -> None:
    # 指向一个没有服务监听的端口：incr 必须抛错（基础设施暴露故障）
    dead = "redis://127.0.0.1:6390/0"
    client = _client(dead, timeout=1.0)
    store = RedisRateLimitStore(client)
    try:
        store.incr(f"ratelimit:dead:{uuid.uuid4().hex}", 60)
    except Exception as exc:  # noqa: BLE001
        print(f"[ratelimit_probe] outage surfaced OK ({type(exc).__name__}: {exc}) "
              f"-> infra raises so caller can fail-closed")
        return
    print("[ratelimit_probe] FAIL: store did not raise when Redis unreachable (silent pass)")
    sys.exit(1)


def run_policy() -> None:
    """实测应用限流策略：限流存储故障时是 fail-open 还是 fail-closed。

    A) 身份敏感接口（登录/邀请/配对）使用 auth_rate_limit：必须 **fail-closed**（拒绝/503）。
    B) PII DSR 使用 check_rate_limit：历史设计为 fail-open（非强安全闸门，如实记录）。
    """
    # A) 身份敏感接口 fail-closed 实测（若 identity 尚未提供则如实标注 UNKNOWN）
    rl = None
    try:
        from app.services import rate_limit as rl
        from app.security.identity_errors import IdentityError
    except Exception as exc:  # noqa: BLE001
        print(f"[ratelimit_probe] AUTH_POLICY=UNKNOWN (auth_rate_limit not importable: {exc})")

    if rl is not None:
        class _DownStore:
            def incr(self, key: str, window_seconds: int) -> int:  # noqa: ARG002
                raise RuntimeError("simulated rate-limit store outage")

        orig = rl.get_auth_rate_limit_store
        rl.get_auth_rate_limit_store = lambda: _DownStore()  # type: ignore[assignment]
        try:
            try:
                rl.auth_rate_limit("login", "user-probe")
                verdict = "FAIL_OPEN (allowed on outage -> GAP)"
            except IdentityError as exc:
                verdict = f"FAIL_CLOSED ({getattr(exc, 'code', 'identity_error')})"
            except rl.RateLimitedError:
                verdict = "FAIL_CLOSED (rate_limited)"
            except Exception as exc:  # noqa: BLE001
                verdict = f"FAIL_CLOSED ({type(exc).__name__})"
            print(f"[ratelimit_probe] AUTH_POLICY={verdict}")
        finally:
            rl.get_auth_rate_limit_store = orig

    # B) PII DSR check_rate_limit 现状（fail-open by design，如实记录，不视为敏感闸门）
    class _DownStore2:
        def incr(self, key: str, window_seconds: int) -> int:  # noqa: ARG002
            raise RuntimeError("simulated outage")

    try:
        check_rate_limit(organization_id=1, user_id=1, scope="probe", store=_DownStore2())
        print("[ratelimit_probe] PII_DSR_POLICY=FAIL_OPEN (documented design; not the sensitive gate)")
    except RateLimitedError:
        print("[ratelimit_probe] PII_DSR_POLICY=FAIL_CLOSED")
    except Exception as exc:  # noqa: BLE001
        print(f"[ratelimit_probe] PII_DSR_POLICY=FAIL_CLOSED ({type(exc).__name__})")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "store"
    if mode == "store":
        run_store()
        print("[ratelimit_probe] STORE RESULT: PASS")
    elif mode == "outage":
        run_outage()
        print("[ratelimit_probe] OUTAGE RESULT: PASS")
    elif mode == "policy":
        run_policy()
    else:
        sys.exit(f"[ratelimit_probe] unknown mode: {mode}")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print(f"[ratelimit_probe] FAIL: {exc}")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        print(f"[ratelimit_probe] ERROR: {type(exc).__name__}: {exc}")
        sys.exit(2)
