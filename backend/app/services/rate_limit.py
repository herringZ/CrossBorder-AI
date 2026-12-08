"""PII DSR 最小限流（按 (organization_id, user_id) 计数，超限 429）。

设计（契约 F6）：
- 窗口内请求计数超过阈值即拒绝（HTTP 429 `rate_limited`）。
- 存储抽象 ``RateLimitStore``：默认进程内 ``InMemoryRateLimitStore``（无 Redis 也可用，
  单实例语义）；生产多实例可切换 ``RedisRateLimitStore``（Redis INCR + EXPIRE）。
- 计数失败（Redis 不可用）时 **fail-open**（放行）——限流是防护性而非安全前置条件，
  不因限流器故障阻断合法敏感操作；真正强制的安全边界是审批/审计/租户隔离。
- 真实 Redis 限流 = NOT VERIFIED（本机无 Redis）。
"""
from __future__ import annotations

import threading
import time
from typing import Protocol

from app.core.config import get_settings


class RateLimitedError(RuntimeError):
    """触发限流（统一映射 HTTP 429 `rate_limited`）。"""


class RateLimitStore(Protocol):
    def incr(self, key: str, window_seconds: int) -> int: ...


class InMemoryRateLimitStore:
    """进程内固定窗口计数（线程安全）。"""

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
    """FastAPI/服务默认存储：进程内实现（无 Redis 也可用）。"""
    global _store
    if _store is None:
        _store = _default_memory_store
    return _store


def reset_rate_limit_store_for_tests(store: RateLimitStore | None) -> None:
    global _store
    _store = store


def check_rate_limit(
    *,
    organization_id: int,
    user_id: int | None,
    scope: str = "pii_dsr",
    store: RateLimitStore | None = None,
) -> None:
    """对 (org,user,scope) 计数；超过 ``PII_DSR_RATE_LIMIT_PER_WINDOW`` 抛 RateLimitedError。"""
    settings = get_settings()
    limit = int(settings.pii_dsr_rate_limit_per_window)
    window = int(settings.pii_dsr_rate_limit_window_seconds)
    if limit <= 0:  # 0/负数 = 关闭限流
        return
    store = store or get_rate_limit_store()
    key = f"ratelimit:{scope}:{organization_id}:{user_id}"
    try:
        count = store.incr(key, window)
    except Exception:  # noqa: BLE001 - 限流器故障 fail-open（不阻断合法敏感操作）
        return
    if count > limit:
        raise RateLimitedError("请求过于频繁，请稍后重试")


# --------------------------------------------------------------------------- #
# P2.10-11 AI 端点频率限制（按 (org,user,scope) 计数，超限 429）
# --------------------------------------------------------------------------- #
def ai_rate_limit(
    *,
    organization_id: int,
    user_id: int | None,
    scope: str = "ai",
    store: RateLimitStore | None = None,
) -> None:
    """AI 端点频率限制（Agent/分析/报告/建议生成）。

    - 超限抛 ``RateLimitedError``（统一映射 HTTP 429）。
    - 限流器故障 **fail-open**（放行）：限流是防护性而非安全前置条件，不因限流器
      故障阻断合法只读分析；真正的强制边界是租户隔离/只读/预算上限。
    - 计数键含 organization_id，天然按组织隔离，避免跨租户共享额度。
    """
    settings = get_settings()
    limit = int(getattr(settings, "ai_rate_limit_per_window", 0) or 0)
    window = int(getattr(settings, "ai_rate_limit_window_seconds", 60) or 60)
    if limit <= 0:  # 0/负数 = 关闭限流
        return
    store = store or get_rate_limit_store()
    key = f"ratelimit:ai:{scope}:{int(organization_id)}:{user_id}"
    try:
        count = store.incr(key, max(1, window))
    except Exception:  # noqa: BLE001 - 限流器故障 fail-open
        return
    if count > limit:
        raise RateLimitedError("AI 请求过于频繁，请稍后重试")


# --------------------------------------------------------------------------- #
# P2.8-01 Web 身份：登录/邀请/配对限流（fail-closed）
# --------------------------------------------------------------------------- #
def get_auth_rate_limit_store() -> RateLimitStore:
    """身份类限流存储：Redis（配置时）或进程内；Redis 故障由调用方 fail-closed。

    注意：memory 后端复用 ``get_rate_limit_store()`` 管理的单例，
    从而 ``reset_rate_limit_store_for_tests`` 能在测试间重置计数。
    """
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
    """身份类限流（fail-closed）：超限抛 RateLimitedError(429)；限流器故障即拒绝(503)。

    与 infra Redis 对接：``AUTH_RATE_LIMIT_BACKEND=redis`` 时使用 Redis INCR+EXPIRE；
    连接/命令异常时**拒绝请求**（fail-closed），而不是放行。
    """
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
        from app.security.identity_errors import IdentityError

        raise IdentityError(
            "限流服务不可用，已拒绝请求",
            code="rate_limit_unavailable",
            status_code=503,
        ) from exc
    if count > limit:
        raise RateLimitedError("请求过于频繁，请稍后重试")
