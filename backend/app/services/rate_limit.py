"""P2.11-02 分布式限流（Redis 原子）+ 分级策略 + 429/Retry-After + 命中指标。

本模块同时保留 P2.6/P2.8/P2.10 的**向后兼容**入口（``InMemoryRateLimitStore`` /
``RedisRateLimitStore`` / ``check_rate_limit`` / ``ai_rate_limit`` / ``auth_rate_limit`` /
``get_auth_rate_limit_store``），并在其上提供 P2.11 的**分布式限流 v2**：

- ``RateLimitPolicy``：一条限流策略（tier / limit / window / algorithm / fail_mode）。
- ``RateLimitResult``：一次判定结果（allowed / remaining / reset_at / retry_after / degraded）。
- ``RateLimitTier``：分级维度 ``org`` / ``user`` / ``api`` / ``llm``。
- ``RateLimitBackend``（协议）+ ``InMemoryRateLimitBackend`` + ``RedisRateLimitBackend``：
  原子计数后端（固定窗口 / 滑动窗口）。
- ``RateLimiter``：策略执行器（原子判定 + 失败模式 + 命中指标 + 告警）。
- ``RateLimitMetrics``：命中/拒绝/降级计数（供 ``/metrics`` 端点，TASK-07 接线）。

## 窗口算法（明确记录理由）

- **滑动窗口（默认，``sliding_window``）**：Redis 用 **ZSET 日志 + Lua 原子脚本**
  （``ZREMRANGEBYSCORE`` 清理过期成员 + ``ZCARD`` 计数 + ``ZADD`` 追加 + ``PEXPIRE`` 兜底到期）。
  理由：**无固定窗口的边界突刺**（两个相邻窗口交界处可瞬间放过 2×limit），对 LLM/敏感端
  更精确、更公平；代价是每窗口存 N 个成员（N≤limit，内存可控）。
- **固定窗口（可选，``fixed_window``）**：Redis 用 **Lua 原子脚本**（``INCR`` + 首次 ``EXPIRE`` +
  ``TTL``）。理由：高吞吐、低内存（每键一个计数器），适合粗粒度/api 级或高 QPS 的上游配额；
  精度较低，允许窗口边界短时突刺。

两种算法均以 Lua 在 **Redis 端单次原子执行**，多实例（多 backend 进程共享同一 Redis）下
计数一致、无先查后写的竞态。**真实 Redis 未在本机验证（无 Redis 实例）→ 分布式真跑 NOT VERIFIED**；
单测覆盖两种后端的命令契约（伪 Redis）+ 内存后端的多线程并发语义。

## 失败模式（Redis 故障时）

- **敏感端 fail-closed**：``auth``（登录/邀请/配对/刷新）、``pii_dsr``（数据主体导出/删除）、
  以及**生产环境**下所有 tier —— 限流器不可用即拒绝（503 ``rate_limit_unavailable``），
  **绝不静默放行**（"生产禁静默退化"）。
- **非关键只读端可配置降级**：非生产环境下 ``ai``/``llm`` 等只读分析端点，可
  ``RATE_LIMIT_FAIL_CLOSED_SCOPES`` 未强制时降级放行，但**记录降级指标 + 结构化告警**
  （``rate_limiter_degraded``），不静默。
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from app.core.alerting import emit_alert
from app.core.config import get_settings

logger = logging.getLogger("security.rate_limit")


# --------------------------------------------------------------------------- #
# 错误类型
# --------------------------------------------------------------------------- #
class RateLimitedError(RuntimeError):
    """触发限流（统一映射 HTTP 429 ``rate_limited``）。

    携带 ``retry_after``（秒）供响应头 ``Retry-After`` 提示客户端退避。
    """

    def __init__(
        self,
        message: str = "请求过于频繁，请稍后重试",
        *,
        retry_after: int | None = None,
        limit: int | None = None,
        reset_at: float | None = None,
        scope: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_after = None if retry_after is None else max(0, int(retry_after))
        self.limit = limit
        self.reset_at = reset_at
        self.scope = scope
        self.code = "rate_limited"


class RateLimitUnavailableError(RuntimeError):
    """限流后端不可用且策略为 fail-closed（统一映射 HTTP 503）。"""

    def __init__(self, message: str = "限流服务不可用，已拒绝请求") -> None:
        super().__init__(message)
        self.code = "rate_limit_unavailable"


# --------------------------------------------------------------------------- #
# 配置读取（不依赖 core/config 字段，未声明时回退环境变量，避免跨归属文件冲突）
# --------------------------------------------------------------------------- #
def _setting(name: str, default):
    """读取配置：优先 Settings 已声明字段，否则回退同名环境变量（大写）。

    P2.11 的新增键由 TASK-01（config/check_config 归属）统一纳入 core/config；
    本模块在字段未声明前用环境变量兜底，避免与 core/config.py 归属冲突。
    """
    s = get_settings()
    if hasattr(s, name):
        return getattr(s, name)
    return os.environ.get(name.upper(), default)


def is_production() -> bool:
    env = str(getattr(get_settings(), "app_env", "") or "").strip().lower()
    return env in ("production", "prod")


def _csv_set(raw: str | None) -> set[str]:
    return {x.strip().lower() for x in (raw or "").replace(";", ",").split(",") if x.strip()}


def resolve_fail_mode(scope: str) -> str:
    """解析失败模式：生产恒 fail-closed；非生产可降级（除非 scope 被强制 fail-closed）。"""
    if is_production():
        return "fail_closed"
    forced = _csv_set(_setting("rate_limit_fail_closed_scopes", ""))
    if scope.strip().lower() in forced:
        return "fail_closed"
    # 敏感端即使非生产也 fail-closed
    if scope.strip().lower() in ("auth", "identity", "pii_dsr"):
        return "fail_closed"
    return "fail_open"


# --------------------------------------------------------------------------- #
# 命中指标（进程级；TASK-07 接入 /metrics）
# --------------------------------------------------------------------------- #
class RateLimitMetrics:
    """限流命中指标（线程安全）。``*_total`` 计数器。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.allowed_total = 0
        self.denied_total = 0
        self.degraded_total = 0
        self.by_tier: dict[str, dict[str, int]] = {}
        self.by_scope: dict[str, dict[str, int]] = {}

    def _bump(self, bucket: dict[str, dict[str, int]], key: str, field_name: str) -> None:
        row = bucket.setdefault(key, {"allowed": 0, "denied": 0, "degraded": 0})
        row[field_name] += 1

    def record_allowed(self, tier: str, scope: str | None = None) -> None:
        with self._lock:
            self.allowed_total += 1
            self._bump(self.by_tier, str(tier), "allowed")
            if scope:
                self._bump(self.by_scope, str(scope), "allowed")

    def record_denied(self, tier: str, scope: str | None = None) -> None:
        with self._lock:
            self.denied_total += 1
            self._bump(self.by_tier, str(tier), "denied")
            if scope:
                self._bump(self.by_scope, str(scope), "denied")

    def record_degraded(self, tier: str, scope: str | None = None) -> None:
        with self._lock:
            self.degraded_total += 1
            self._bump(self.by_tier, str(tier), "degraded")
            if scope:
                self._bump(self.by_scope, str(scope), "degraded")

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "allowed_total": self.allowed_total,
                "denied_total": self.denied_total,
                "degraded_total": self.degraded_total,
                "by_tier": {k: dict(v) for k, v in self.by_tier.items()},
                "by_scope": {k: dict(v) for k, v in self.by_scope.items()},
            }

    def reset(self) -> None:
        with self._lock:
            self.allowed_total = 0
            self.denied_total = 0
            self.degraded_total = 0
            self.by_tier.clear()
            self.by_scope.clear()


_metrics = RateLimitMetrics()


def get_rate_limit_metrics() -> RateLimitMetrics:
    return _metrics


# --------------------------------------------------------------------------- #
# v2：策略 / 结果 / 分级
# --------------------------------------------------------------------------- #
class RateLimitTier(str, Enum):
    ORG = "org"
    USER = "user"
    API = "api"
    LLM = "llm"


@dataclass(frozen=True)
class RateLimitPolicy:
    """一条限流策略。``algorithm``: sliding_window|fixed_window；``fail_mode``: fail_closed|fail_open。"""

    tier: str
    limit: int
    window_seconds: int
    algorithm: str = "sliding_window"
    fail_mode: str = "fail_closed"
    scope: str | None = None


@dataclass(frozen=True)
class RateLimitResult:
    """一次限流判定结果。``reset_at`` 为 epoch 秒；``retry_after`` 为建议退避秒数。"""

    allowed: bool
    limit: int
    remaining: int
    reset_at: float
    retry_after: int
    policy_tier: str
    key: str
    degraded: bool = False
    reason: str | None = None


# --------------------------------------------------------------------------- #
# v2：后端协议与实现
# --------------------------------------------------------------------------- #
class RateLimitBackend(Protocol):
    """限流后端协议：``hit`` 原子计数并返回 ``(allowed, current_count, reset_at_epoch)``。"""

    def hit(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        algorithm: str = "sliding_window",
        now: float | None = None,
    ) -> tuple[bool, int, float]: ...

    def reset(self) -> None: ...


class InMemoryRateLimitBackend:
    """进程内后端（线程安全；支持滑动/固定窗口）。仅单实例有效，多实例请用 Redis。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sliding: dict[str, list[float]] = {}
        self._fixed: dict[str, tuple[int, float]] = {}

    def _sliding_hit(self, key: str, limit: int, window: int, now: float) -> tuple[bool, int, float]:
        cutoff = now - window
        bucket = self._sliding.setdefault(key, [])
        # 清理过期
        if bucket and bucket[0] <= cutoff:
            self._sliding[key] = bucket = [t for t in bucket if t > cutoff]
        count = len(bucket)
        if count < limit:
            bucket.append(now)
            count += 1
            allowed = True
        else:
            allowed = False
        reset_at = (bucket[0] + window) if bucket else (now + window)
        return allowed, count, reset_at

    def _fixed_hit(self, key: str, limit: int, window: int, now: float) -> tuple[bool, int, float]:
        count, reset_at = self._fixed.get(key, (0, now + window))
        if now >= reset_at:
            count, reset_at = 0, now + window
        count += 1
        self._fixed[key] = (count, reset_at)
        return count <= limit, count, reset_at

    def hit(self, key, *, limit, window_seconds, algorithm="sliding_window", now=None):
        now = time.time() if now is None else float(now)
        window = max(1, int(window_seconds))
        with self._lock:
            if algorithm == "fixed_window":
                return self._fixed_hit(key, int(limit), window, now)
            return self._sliding_hit(key, int(limit), window, now)

    def reset(self) -> None:
        with self._lock:
            self._sliding.clear()
            self._fixed.clear()


#: 滑动窗口 Lua（ZSET 日志；原子）。
_SLIDING_LUA = """
-- REA:sliding_window
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
local allowed = 0
if count < limit then
  redis.call('ZADD', key, now, member)
  count = count + 1
  allowed = 1
end
redis.call('PEXPIRE', key, window)
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local oldest_ms = now
if oldest[2] then oldest_ms = tonumber(oldest[2]) end
return {allowed, count, oldest_ms}
"""

#: 固定窗口 Lua（INCR + 首次 EXPIRE；原子）。
_FIXED_LUA = """
-- REA:fixed_window
local key = KEYS[1]
local window = tonumber(ARGV[1])
local current = redis.call('INCR', key)
if current == 1 then
  redis.call('EXPIRE', key, window)
end
local ttl = redis.call('TTL', key)
return {current, ttl}
"""


class RedisRateLimitBackend:
    """Redis 原子限流后端（滑动窗口 ZSET / 固定窗口 INCR，均用 Lua 原子执行）。

    真实 Redis 未在本机验证 → 分布式真跑 NOT VERIFIED；命令契约与官方语义一致。
    """

    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def hit(self, key, *, limit, window_seconds, algorithm="sliding_window", now=None):
        now = time.time() if now is None else float(now)
        window = max(1, int(window_seconds))
        if algorithm == "fixed_window":
            raw = self.redis.eval(_FIXED_LUA, 1, key, window)
            current = int(raw[0])
            ttl = int(raw[1])
            reset_at = now + (ttl if ttl and ttl > 0 else window)
            return current <= int(limit), current, reset_at
        now_ms = int(now * 1000)
        window_ms = window * 1000
        member = f"{now_ms}-{uuid.uuid4().hex}"
        raw = self.redis.eval(
            _SLIDING_LUA, 1, key, now_ms, window_ms, int(limit), member
        )
        allowed = bool(int(raw[0]))
        count = int(raw[1])
        oldest_ms = int(raw[2])
        reset_at = oldest_ms / 1000.0 + window
        return allowed, count, reset_at

    def reset(self) -> None:  # pragma: no cover - 生产不整库清理
        return None


class _LegacyStoreBackend:
    """把旧 ``RateLimitStore``（incr）适配成 v2 后端（固定窗口语义）。"""

    def __init__(self, store: "RateLimitStore") -> None:
        self.store = store

    def hit(self, key, *, limit, window_seconds, algorithm="fixed_window", now=None):
        now = time.time() if now is None else float(now)
        count = int(self.store.incr(key, max(1, int(window_seconds))))
        reset_at = now + max(1, int(window_seconds))
        return count <= int(limit), count, reset_at

    def reset(self) -> None:
        reset = getattr(self.store, "reset", None)
        if callable(reset):
            reset()


# --------------------------------------------------------------------------- #
# v2：策略执行器
# --------------------------------------------------------------------------- #
class RateLimiter:
    """按策略原子判定 + 失败模式 + 命中指标 + 结构化告警。"""

    def __init__(self, backend: RateLimitBackend, *, tier: str = "api") -> None:
        self.backend = backend
        self.tier = tier

    def check(self, policy: RateLimitPolicy, key: str, *, now: float | None = None) -> RateLimitResult:
        now = time.time() if now is None else float(now)
        tier = str(policy.tier or self.tier)
        if policy.limit <= 0:  # 0/负 = 关闭该策略
            return RateLimitResult(
                allowed=True, limit=0, remaining=0, reset_at=now,
                retry_after=0, policy_tier=tier, key=key, reason="disabled",
            )
        effective_fail_mode = policy.fail_mode
        if is_production() and policy.fail_mode == "fail_open":
            # 生产禁静默退化：强制 fail-closed 并告警配置错误
            effective_fail_mode = "fail_closed"
            emit_alert(
                "rate_limiter_misconfig_fail_open_in_prod",
                severity="error",
                detail={"tier": tier, "scope": policy.scope},
            )
        try:
            allowed, count, reset_at = self.backend.hit(
                key,
                limit=policy.limit,
                window_seconds=policy.window_seconds,
                algorithm=policy.algorithm,
                now=now,
            )
        except Exception as exc:  # noqa: BLE001 - 后端故障按失败模式处理
            _metrics.record_degraded(tier, policy.scope)
            emit_alert(
                "rate_limiter_store_error",
                severity="error" if effective_fail_mode == "fail_closed" else "warning",
                detail={"tier": tier, "scope": policy.scope, "fail_mode": effective_fail_mode},
            )
            if effective_fail_mode == "fail_closed":
                raise RateLimitUnavailableError() from exc
            return RateLimitResult(
                allowed=True, limit=policy.limit, remaining=policy.limit,
                reset_at=now + max(1, int(policy.window_seconds)), retry_after=0,
                policy_tier=tier, key=key, degraded=True, reason="store_unavailable",
            )
        remaining = max(0, int(policy.limit) - int(count))
        retry_after = 0 if allowed else max(1, int(round(reset_at - now)))
        result = RateLimitResult(
            allowed=bool(allowed),
            limit=int(policy.limit),
            remaining=remaining,
            reset_at=float(reset_at),
            retry_after=retry_after,
            policy_tier=tier,
            key=key,
            degraded=False,
        )
        if allowed:
            _metrics.record_allowed(tier, policy.scope)
        else:
            _metrics.record_denied(tier, policy.scope)
        return result

    def check_many(
        self, policies: list[RateLimitPolicy], key_parts: dict[str, str], *, now: float | None = None
    ) -> RateLimitResult:
        """依次执行多条策略，返回**首个拒绝**结果；全部通过则返回最后一条（allowed）。"""
        now = time.time() if now is None else float(now)
        last: RateLimitResult | None = None
        for policy in policies:
            if policy.limit <= 0:
                continue
            key = f"rl:{policy.tier}:{policy.scope or 'default'}:{key_parts.get(policy.tier, '')}"
            result = self.check(policy, key, now=now)
            if not result.allowed or result.degraded:
                return result
            last = result
        if last is None:
            return RateLimitResult(
                allowed=True, limit=0, remaining=0, reset_at=now,
                retry_after=0, policy_tier=self.tier, key="", reason="no_policy",
            )
        return last


def _build_backend_from_settings() -> RateLimitBackend:
    backend = str(_setting("rate_limit_backend", "memory") or "memory").strip().lower()
    if backend == "redis":
        from app.redis_client import get_redis

        return RedisRateLimitBackend(get_redis())
    return _default_memory_backend


_default_memory_backend = InMemoryRateLimitBackend()
_limiter_backend: RateLimitBackend | None = None


def get_rate_limiter() -> RateLimiter:
    """进程级 v2 限流器（``RATE_LIMIT_BACKEND`` 驱动；默认内存）。"""
    global _limiter_backend
    if _limiter_backend is None:
        _limiter_backend = _build_backend_from_settings()
    return RateLimiter(_limiter_backend, tier="api")


def reset_rate_limiter_for_tests(backend: RateLimitBackend | None = None) -> None:
    global _limiter_backend
    _limiter_backend = backend
    _default_memory_backend.reset()


# --------------------------------------------------------------------------- #
# v2：分级策略装配 + 便捷执行（供 API/中间件按 org/user/api/llm 组合命中）
# --------------------------------------------------------------------------- #
def build_tier_policy(
    tier: "RateLimitTier | str",
    *,
    scope: str | None = None,
    limit: int | None = None,
    window_seconds: int | None = None,
    algorithm: str | None = None,
    fail_mode: str | None = None,
) -> RateLimitPolicy:
    """按 tier 从配置构造策略（limit/window 可覆盖）。0/负 limit = 关闭。"""
    tier_key = tier.value if isinstance(tier, RateLimitTier) else str(tier)
    algorithm = algorithm or str(_setting("rate_limit_algorithm", "sliding_window") or "sliding_window")
    if limit is None or window_seconds is None:
        if tier_key == "org":
            limit = int(_setting("rate_limit_org_per_window", 0) or 0) if limit is None else limit
            window_seconds = int(_setting("rate_limit_org_window_seconds", 60) or 60) if window_seconds is None else window_seconds
        elif tier_key == "user":
            limit = int(_setting("rate_limit_user_per_window", 0) or 0) if limit is None else limit
            window_seconds = int(_setting("rate_limit_user_window_seconds", 60) or 60) if window_seconds is None else window_seconds
        elif tier_key == "api":
            limit = int(_setting("rate_limit_api_per_window", 0) or 0) if limit is None else limit
            window_seconds = int(_setting("rate_limit_api_window_seconds", 60) or 60) if window_seconds is None else window_seconds
        else:  # llm —— 复用既有 AI 限流配置（ai_rate_limit_per_window / _window_seconds）
            s = get_settings()
            default_limit = int(getattr(s, "ai_rate_limit_per_window", 0) or 0)
            default_window = int(getattr(s, "ai_rate_limit_window_seconds", 60) or 60)
            limit = default_limit if limit is None else limit
            window_seconds = default_window if window_seconds is None else window_seconds
    if fail_mode is None:
        fail_mode = resolve_fail_mode(scope or tier_key)
    return RateLimitPolicy(
        tier=tier_key,
        limit=int(limit),
        window_seconds=max(1, int(window_seconds)),
        algorithm=algorithm,
        fail_mode=fail_mode,
        scope=scope,
    )


def enforce_rate_limit(
    tier: "RateLimitTier | str",
    *,
    organization_id: int | None,
    user_id: int | None = None,
    scope: str | None = None,
    endpoint: str | None = None,
    store: "RateLimitStore | None" = None,
    backend: RateLimitBackend | None = None,
    now: float | None = None,
) -> RateLimitResult:
    """执行单条分级限流；超限抛 ``RateLimitedError``（带 Retry-After），故障按策略 fail 模式处理。"""
    tier_key = tier.value if isinstance(tier, RateLimitTier) else str(tier)
    policy = build_tier_policy(tier_key, scope=scope)
    if policy.limit <= 0:
        return RateLimitResult(
            allowed=True, limit=0, remaining=0, reset_at=time.time(),
            retry_after=0, policy_tier=tier_key, key="", reason="disabled",
        )
    be = backend
    if be is None:
        be = _LegacyStoreBackend(store) if store is not None else _resolve_enforce_backend()
    if tier_key == "org":
        key = f"rl:org:{int(organization_id)}"
    elif tier_key == "user":
        key = f"rl:user:{int(organization_id)}:{user_id}"
    elif tier_key == "api":
        key = f"rl:api:{endpoint or scope or 'default'}:{int(organization_id)}:{user_id}"
    else:  # llm
        key = f"rl:llm:{scope or 'ai'}:{int(organization_id)}:{user_id}"
    result = RateLimiter(be, tier=tier_key).check(policy, key, now=now)
    if not result.allowed:
        raise RateLimitedError(
            "请求过于频繁，请稍后重试",
            retry_after=result.retry_after,
            limit=result.limit,
            reset_at=result.reset_at,
            scope=scope,
        )
    return result


def _resolve_enforce_backend() -> RateLimitBackend:
    global _limiter_backend
    if _limiter_backend is not None:
        return _limiter_backend
    _limiter_backend = _build_backend_from_settings()
    return _limiter_backend


# =========================================================================== #
# 向后兼容：旧 store 抽象（incr）与门面函数
# =========================================================================== #
class RateLimitStore(Protocol):
    def incr(self, key: str, window_seconds: int) -> int: ...


class InMemoryRateLimitStore:
    """进程内固定窗口计数（线程安全）。保留以兼容既有调用/测试。"""

    def __init__(self) -> None:
        self._data: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def incr(self, key: str, window_seconds: int) -> int:
        now = time.monotonic()
        with self._lock:
            count, reset_at = self._data.get(key, (0, now + window_seconds))
            if now >= reset_at:
                count, reset_at = 0, now + window_seconds
            count += 1
            self._data[key] = (count, reset_at)
            return count

    def reset(self) -> None:
        with self._lock:
            self._data.clear()


class RedisRateLimitStore:
    """Redis 固定窗口计数（INCR + 首次 EXPIRE）。真实 Redis 未验证。"""

    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def incr(self, key: str, window_seconds: int) -> int:
        count = int(self.redis.incr(key))
        if count == 1:
            self.redis.expire(key, window_seconds)
        return count


_store: RateLimitStore | None = None
_default_memory_store = InMemoryRateLimitStore()


def get_rate_limit_store() -> RateLimitStore:
    """默认存储：``RATE_LIMIT_BACKEND=redis`` 时返回 Redis 存储，否则进程内实现。"""
    global _store
    if _store is not None:
        return _store
    backend = str(_setting("rate_limit_backend", "memory") or "memory").strip().lower()
    if backend == "redis":
        from app.redis_client import get_redis

        return RedisRateLimitStore(get_redis())
    _store = _default_memory_store
    return _store


def reset_rate_limit_store_for_tests(store: RateLimitStore | None) -> None:
    global _store, _limiter_backend
    _store = store
    _limiter_backend = None
    if store is None:
        _default_memory_store.reset()
        _default_memory_backend.reset()
    _metrics.reset()


def _raise_limited(
    message: str,
    *,
    retry_after: int | None,
    limit: int | None,
    scope: str,
) -> None:
    raise RateLimitedError(
        message, retry_after=retry_after, limit=limit, scope=scope
    )


def check_rate_limit(
    *,
    organization_id: int,
    user_id: int | None,
    scope: str = "pii_dsr",
    store: RateLimitStore | None = None,
) -> None:
    """PII DSR 限流（(org,user,scope) 固定窗口）。超限 429 带 Retry-After。

    失败模式：生产 fail-closed；非生产降级放行但记录降级指标/告警（非静默）。
    """
    settings = get_settings()
    limit = int(settings.pii_dsr_rate_limit_per_window)
    window = int(settings.pii_dsr_rate_limit_window_seconds)
    if limit <= 0:  # 0/负数 = 关闭限流
        return
    store = store or get_rate_limit_store()
    key = f"ratelimit:{scope}:{organization_id}:{user_id}"
    fail_mode = resolve_fail_mode(scope)
    try:
        count = store.incr(key, window)
    except Exception:  # noqa: BLE001 - 按失败模式处理
        _metrics.record_degraded("pii_dsr", scope)
        emit_alert(
            "rate_limiter_store_error",
            severity="error" if fail_mode == "fail_closed" else "warning",
            detail={"scope": scope, "fail_mode": fail_mode},
        )
        if fail_mode == "fail_closed":
            raise RateLimitUnavailableError() from None
        return
    if count > limit:
        _metrics.record_denied("pii_dsr", scope)
        _raise_limited("请求过于频繁，请稍后重试", retry_after=window, limit=limit, scope=scope)
    _metrics.record_allowed("pii_dsr", scope)


def ai_rate_limit(
    *,
    organization_id: int,
    user_id: int | None,
    scope: str = "ai",
    store: RateLimitStore | None = None,
) -> None:
    """AI 端点频率限制（按 (org,user,scope) 固定窗口；超限 429 带 Retry-After）。

    - 失败模式：生产 fail-closed（禁静默退化）；非生产可降级放行（记录指标/告警）。
    - 计数键含 organization_id，天然按组织隔离。
    """
    settings = get_settings()
    limit = int(getattr(settings, "ai_rate_limit_per_window", 0) or 0)
    window = int(getattr(settings, "ai_rate_limit_window_seconds", 60) or 60)
    if limit <= 0:  # 0/负数 = 关闭限流
        return
    store = store or get_rate_limit_store()
    key = f"ratelimit:ai:{scope}:{int(organization_id)}:{user_id}"
    fail_mode = resolve_fail_mode("llm")
    try:
        count = store.incr(key, max(1, window))
    except Exception:  # noqa: BLE001 - 按失败模式处理
        _metrics.record_degraded("llm", scope)
        emit_alert(
            "rate_limiter_store_error",
            severity="error" if fail_mode == "fail_closed" else "warning",
            detail={"scope": scope, "fail_mode": fail_mode},
        )
        if fail_mode == "fail_closed":
            raise RateLimitUnavailableError() from None
        return
    if count > limit:
        _metrics.record_denied("llm", scope)
        _raise_limited("AI 请求过于频繁，请稍后重试", retry_after=window, limit=limit, scope=scope)
    _metrics.record_allowed("llm", scope)


def get_auth_rate_limit_store() -> RateLimitStore:
    """身份类限流存储：Redis（配置时）或进程内；Redis 故障由调用方 fail-closed。"""
    settings = get_settings()
    backend = (settings.auth_rate_limit_backend or "memory").strip().lower()
    if backend == "redis":
        from app.redis_client import get_redis

        return RedisRateLimitStore(get_redis())
    return get_rate_limit_store()


def auth_rate_limit(
    scope: str,
    identifier,  # noqa: ANN001
    *,
    limit: int | None = None,
    window: int | None = None,
) -> None:
    """身份类限流（fail-closed）：超限抛 RateLimitedError(429，带 Retry-After)；故障即拒绝(503)。"""
    settings = get_settings()
    limit = int(settings.auth_rate_limit_per_window) if limit is None else int(limit)
    window = int(settings.auth_rate_limit_window_seconds) if window is None else int(window)
    if limit <= 0:  # 关闭限流（显式配置）
        return
    store = get_auth_rate_limit_store()
    key = f"ratelimit:auth:{scope}:{identifier}"
    try:
        count = store.incr(key, max(1, window))
    except Exception as exc:  # noqa: BLE001 - fail-closed：限流器不可用即拒绝
        _metrics.record_degraded("auth", scope)
        from app.security.identity_errors import IdentityError

        raise IdentityError(
            "限流服务不可用，已拒绝请求",
            code="rate_limit_unavailable",
            status_code=503,
        ) from exc
    if count > limit:
        _metrics.record_denied("auth", scope)
        _raise_limited("请求过于频繁，请稍后重试", retry_after=window, limit=limit, scope=scope)
    _metrics.record_allowed("auth", scope)


__all__ = [
    # errors
    "RateLimitedError",
    "RateLimitUnavailableError",
    # v2 policy/result/tier
    "RateLimitPolicy",
    "RateLimitResult",
    "RateLimitTier",
    "RateLimitBackend",
    "InMemoryRateLimitBackend",
    "RedisRateLimitBackend",
    "RateLimiter",
    "RateLimitMetrics",
    "get_rate_limit_metrics",
    "build_tier_policy",
    "enforce_rate_limit",
    "get_rate_limiter",
    "reset_rate_limiter_for_tests",
    "resolve_fail_mode",
    "is_production",
    # legacy store/facade
    "RateLimitStore",
    "InMemoryRateLimitStore",
    "RedisRateLimitStore",
    "get_rate_limit_store",
    "reset_rate_limit_store_for_tests",
    "check_rate_limit",
    "ai_rate_limit",
    "get_auth_rate_limit_store",
    "auth_rate_limit",
]
