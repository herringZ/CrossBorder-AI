"""P2.11-02 分布式限流测试。

覆盖：
- 滑动窗口 / 固定窗口（内存后端）语义（remaining / retry_after / reset）；
- RedisRateLimitBackend 命令契约（FakeRedis 模拟 Lua 原子脚本；**真实 Redis = NOT VERIFIED**）；
- RateLimiter 失败模式：fail-closed（敏感/生产）与 fail-open 降级（非生产，记录指标）；
- org/user/api/llm 分级策略装配与 enforce_rate_limit 429 + Retry-After；
- 命中指标（allowed/denied/degraded）；
- 429/503 响应头 Retry-After（异常处理器）；
- 多线程并发共享后端，limit 内精确放行（模拟多实例共享存储；真实多实例真跑 = NOT VERIFIED）。
"""
from __future__ import annotations

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.exception_handlers import register_exception_handlers
from app.core.config import get_settings
from app.services import rate_limit as rl
from app.services.rate_limit import (
    InMemoryRateLimitBackend,
    InMemoryRateLimitStore,
    RateLimitedError,
    RateLimitPolicy,
    RateLimiter,
    RateLimitTier,
    RateLimitUnavailableError,
    RedisRateLimitBackend,
    build_tier_policy,
    enforce_rate_limit,
    get_rate_limit_metrics,
)
from tests._fake_redis import FakeRedis


# ---------------------------------------------------------------------------
# 内存后端：滑动窗口 / 固定窗口
# ---------------------------------------------------------------------------
def test_inmemory_sliding_window_semantics():
    limiter = RateLimiter(InMemoryRateLimitBackend(), tier="api")
    policy = RateLimitPolicy(tier="api", limit=3, window_seconds=60, algorithm="sliding_window", fail_mode="fail_closed")
    t = 1_000_000.0
    r1 = limiter.check(policy, "k1", now=t)
    r2 = limiter.check(policy, "k1", now=t)
    r3 = limiter.check(policy, "k1", now=t)
    r4 = limiter.check(policy, "k1", now=t)
    assert r1.allowed and r2.allowed and r3.allowed
    assert (r1.remaining, r2.remaining, r3.remaining) == (2, 1, 0)
    assert not r4.allowed
    assert r4.remaining == 0
    assert r4.retry_after == 60  # 最早请求 + window
    # 窗口过后恢复
    r5 = limiter.check(policy, "k1", now=t + 61)
    assert r5.allowed


def test_inmemory_fixed_window_semantics():
    limiter = RateLimiter(InMemoryRateLimitBackend(), tier="api")
    policy = RateLimitPolicy(tier="api", limit=2, window_seconds=30, algorithm="fixed_window", fail_mode="fail_closed")
    t = 500.0
    assert limiter.check(policy, "k", now=t).allowed
    assert limiter.check(policy, "k", now=t).allowed
    denied = limiter.check(policy, "k", now=t)
    assert not denied.allowed
    assert denied.retry_after == 30
    # 跨窗口重置
    assert limiter.check(policy, "k", now=t + 31).allowed


# ---------------------------------------------------------------------------
# Redis 后端（FakeRedis 契约）
# ---------------------------------------------------------------------------
def test_redis_sliding_window_contract():
    be = RedisRateLimitBackend(FakeRedis())
    limiter = RateLimiter(be, tier="llm")
    policy = RateLimitPolicy(tier="llm", limit=3, window_seconds=60, algorithm="sliding_window", fail_mode="fail_closed")
    t = 2_000_000.0
    results = [limiter.check(policy, "r1", now=t) for _ in range(4)]
    assert [x.allowed for x in results] == [True, True, True, False]
    assert results[-1].retry_after >= 1


def test_redis_fixed_window_contract():
    be = RedisRateLimitBackend(FakeRedis())
    limiter = RateLimiter(be, tier="api")
    policy = RateLimitPolicy(tier="api", limit=2, window_seconds=60, algorithm="fixed_window", fail_mode="fail_closed")
    t = 3_000_000.0
    assert limiter.check(policy, "f", now=t).allowed
    assert limiter.check(policy, "f", now=t).allowed
    assert not limiter.check(policy, "f", now=t).allowed


def test_redis_concurrency_shared_backend_exact_limit():
    """多线程共享同一后端（模拟多实例共享 Redis），limit=5 -> 恰好放行 5 次。"""
    be = RedisRateLimitBackend(FakeRedis())
    limiter = RateLimiter(be, tier="api")
    policy = RateLimitPolicy(tier="api", limit=5, window_seconds=60, algorithm="sliding_window", fail_mode="fail_closed")
    allowed = []
    lock = threading.Lock()

    def worker():
        res = limiter.check(policy, "shared", now=4_000_000.0)
        if res.allowed:
            with lock:
                allowed.append(1)

    threads = [threading.Thread(target=worker) for _ in range(50)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(allowed) == 5


# ---------------------------------------------------------------------------
# 失败模式：fail-closed（敏感/生产）/ fail-open（非生产降级，记录指标）
# ---------------------------------------------------------------------------
class _BrokenBackend:
    def hit(self, *a, **k):
        raise RuntimeError("redis down")

    def reset(self):
        return None


def test_rate_limiter_fail_closed_raises():
    rl.reset_rate_limit_store_for_tests(None)
    limiter = RateLimiter(_BrokenBackend(), tier="auth")
    policy = RateLimitPolicy(tier="auth", limit=10, window_seconds=60, fail_mode="fail_closed")
    with pytest.raises(RateLimitUnavailableError):
        limiter.check(policy, "x")
    assert get_rate_limit_metrics().snapshot()["degraded_total"] >= 1


def test_rate_limiter_fail_open_degrades_and_records(monkeypatch):
    rl.reset_rate_limit_store_for_tests(None)
    monkeypatch.setattr(get_settings(), "app_env", "development")
    limiter = RateLimiter(_BrokenBackend(), tier="llm")
    policy = RateLimitPolicy(tier="llm", limit=10, window_seconds=60, fail_mode="fail_open")
    res = limiter.check(policy, "y")
    assert res.allowed is True and res.degraded is True
    snap = get_rate_limit_metrics().snapshot()
    assert snap["degraded_total"] >= 1


def test_production_forbids_silent_degrade(monkeypatch):
    """生产环境即便策略配置 fail_open，也强制 fail-closed（禁静默退化）。"""
    rl.reset_rate_limit_store_for_tests(None)
    monkeypatch.setattr(get_settings(), "app_env", "production")
    limiter = RateLimiter(_BrokenBackend(), tier="llm")
    policy = RateLimitPolicy(tier="llm", limit=10, window_seconds=60, fail_mode="fail_open")
    with pytest.raises(RateLimitUnavailableError):
        limiter.check(policy, "z")


# ---------------------------------------------------------------------------
# 分级（org/user/api/llm）+ enforce_rate_limit -> 429 + Retry-After
# ---------------------------------------------------------------------------
def test_build_tier_policy_all_tiers(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ORG_PER_WINDOW", "100")
    monkeypatch.setenv("RATE_LIMIT_USER_PER_WINDOW", "50")
    monkeypatch.setenv("RATE_LIMIT_API_PER_WINDOW", "20")
    p_org = build_tier_policy(RateLimitTier.ORG)
    p_user = build_tier_policy(RateLimitTier.USER)
    p_api = build_tier_policy(RateLimitTier.API)
    p_llm = build_tier_policy(RateLimitTier.LLM)
    assert (p_org.tier, p_org.limit) == ("org", 100)
    assert (p_user.tier, p_user.limit) == ("user", 50)
    assert (p_api.tier, p_api.limit) == ("api", 20)
    assert p_llm.tier == "llm" and p_llm.limit > 0  # 复用 AI 限流配置


def test_enforce_rate_limit_org_tier_429(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ORG_PER_WINDOW", "2")
    monkeypatch.setenv("RATE_LIMIT_ORG_WINDOW_SECONDS", "60")
    rl.reset_rate_limiter_for_tests(InMemoryRateLimitBackend())
    enforce_rate_limit(RateLimitTier.ORG, organization_id=1)
    enforce_rate_limit(RateLimitTier.ORG, organization_id=1)
    with pytest.raises(RateLimitedError) as ei:
        enforce_rate_limit(RateLimitTier.ORG, organization_id=1)
    assert ei.value.retry_after and ei.value.retry_after >= 1
    assert ei.value.limit == 2
    # 其它组织独立
    enforce_rate_limit(RateLimitTier.ORG, organization_id=2)


def test_enforce_rate_limit_user_tier_isolated(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_USER_PER_WINDOW", "1")
    monkeypatch.setenv("RATE_LIMIT_USER_WINDOW_SECONDS", "60")
    rl.reset_rate_limiter_for_tests(InMemoryRateLimitBackend())
    enforce_rate_limit(RateLimitTier.USER, organization_id=1, user_id=7)
    enforce_rate_limit(RateLimitTier.USER, organization_id=1, user_id=8)  # 不同用户独立
    with pytest.raises(RateLimitedError):
        enforce_rate_limit(RateLimitTier.USER, organization_id=1, user_id=7)


# ---------------------------------------------------------------------------
# 命中指标
# ---------------------------------------------------------------------------
def test_metrics_snapshot_counts():
    rl.reset_rate_limit_store_for_tests(None)
    limiter = RateLimiter(InMemoryRateLimitBackend(), tier="api")
    policy = RateLimitPolicy(tier="api", limit=1, window_seconds=60, fail_mode="fail_closed")
    limiter.check(policy, "m1")
    limiter.check(policy, "m1")  # denied
    snap = get_rate_limit_metrics().snapshot()
    assert snap["allowed_total"] >= 1
    assert snap["denied_total"] >= 1
    assert "api" in snap["by_tier"]


# ---------------------------------------------------------------------------
# 向后兼容门面：ai_rate_limit 带 Retry-After；生产 fail-closed
# ---------------------------------------------------------------------------
def test_ai_rate_limit_retry_after(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_rate_limit_per_window", 1)
    monkeypatch.setattr(get_settings(), "ai_rate_limit_window_seconds", 30)
    rl.reset_rate_limit_store_for_tests(InMemoryRateLimitStore())
    try:
        rl.ai_rate_limit(organization_id=1, user_id=7)
        with pytest.raises(RateLimitedError) as ei:
            rl.ai_rate_limit(organization_id=1, user_id=7)
        assert ei.value.retry_after == 30
        assert ei.value.limit == 1
    finally:
        rl.reset_rate_limit_store_for_tests(None)


def test_ai_rate_limit_fail_closed_in_production(monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "production")
    monkeypatch.setattr(get_settings(), "ai_rate_limit_per_window", 10)
    monkeypatch.setattr(get_settings(), "ai_rate_limit_window_seconds", 60)

    class _Broken:
        def incr(self, key, window):  # noqa: ANN001
            raise RuntimeError("store down")

    with pytest.raises(RateLimitUnavailableError):
        rl.ai_rate_limit(organization_id=1, user_id=7, store=_Broken())


# ---------------------------------------------------------------------------
# 429 / 503 响应头（异常处理器）
# ---------------------------------------------------------------------------
def test_exception_handler_retry_after_headers():
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/rl429")
    def _r429():
        raise RateLimitedError("too many", retry_after=42, limit=5)

    @app.get("/rl503")
    def _r503():
        raise RateLimitUnavailableError()

    client = TestClient(app)
    r = client.get("/rl429")
    assert r.status_code == 429
    assert r.headers.get("Retry-After") == "42"
    assert r.json()["code"] == "rate_limited"
    r2 = client.get("/rl503")
    assert r2.status_code == 503
    assert r2.headers.get("Retry-After") is not None
    assert r2.json()["code"] == "rate_limit_unavailable"
