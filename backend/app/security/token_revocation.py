"""P2.9-05 L4 登出令牌策略：访问令牌 **jti 撤销黑名单**（无状态 JWT 的即时失效补充）。

背景（P2.8 Review L4）：无状态 JWT 登出后访问令牌仍在自身 ``exp``（≤900s）内可用。本模块提供
**jti 黑名单**：登出时把当前访问令牌的 ``jti`` 写入撤销存储（TTL = 令牌剩余寿命，到期自动清理），
后续请求在认证阶段命中黑名单即 401。改密/重置仍经 ``auth_epoch`` 使**全部**访问令牌即时失效。

后端选择 ``TOKEN_REVOCATION_BACKEND``：``memory``（默认，单实例）/ ``redis``（多实例共享）。
- memory：进程内 dict + TTL（线程安全）。
- redis：``SET key 1 EX ttl`` / ``EXISTS``（多实例一致，进程重启后仍生效直到 TTL）。
fail-open 语义：撤销存储故障时**不阻断**请求（登出本身不是安全前置）；但会记录/由 TTL 兜底。
真实 Redis = NOT VERIFIED（本机无 Redis）；单测覆盖 memory 与伪 Redis 命令契约。
"""
from __future__ import annotations

import threading
import time
from typing import Protocol

from app.core.config import get_settings

_prefix = "revoked_jti:"


class TokenRevocationStore(Protocol):
    def revoke(self, jti: str, ttl_seconds: int) -> None: ...

    def is_revoked(self, jti: str) -> bool: ...


class InMemoryTokenRevocationStore:
    """进程内 jti 黑名单（dict + TTL，线程安全）。"""

    def __init__(self) -> None:
        self._data: dict[str, float] = {}
        self._lock = threading.Lock()

    def revoke(self, jti: str, ttl_seconds: int) -> None:
        if not jti:
            return
        expires_at = time.monotonic() + max(1, int(ttl_seconds))
        with self._lock:
            self._data[jti] = expires_at

    def is_revoked(self, jti: str) -> bool:
        if not jti:
            return False
        now = time.monotonic()
        with self._lock:
            exp = self._data.get(jti)
            if exp is None:
                return False
            if now >= exp:
                self._data.pop(jti, None)
                return False
            return True

    def reset(self) -> None:
        with self._lock:
            self._data.clear()


class RedisTokenRevocationStore:
    """Redis jti 黑名单：``SET key 1 EX ttl`` / ``EXISTS``。真实 Redis 未验证（NOT VERIFIED）。"""

    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def revoke(self, jti: str, ttl_seconds: int) -> None:
        if not jti:
            return
        self.redis.set(f"{_prefix}{jti}", "1", ex=max(1, int(ttl_seconds)))

    def is_revoked(self, jti: str) -> bool:
        if not jti:
            return False
        return bool(self.redis.exists(f"{_prefix}{jti}"))


_store: TokenRevocationStore | None = None
_default_memory_store = InMemoryTokenRevocationStore()


def get_token_revocation_store() -> TokenRevocationStore:
    global _store
    settings = get_settings()
    backend = (settings.token_revocation_backend or "memory").strip().lower()
    if backend == "redis":
        if _store is None or not isinstance(_store, RedisTokenRevocationStore):
            try:
                from app.redis_client import get_redis

                _store = RedisTokenRevocationStore(get_redis())
            except Exception:  # noqa: BLE001 - Redis 不可用回退进程内（不阻断登出）
                _store = _default_memory_store
        return _store
    return _default_memory_store


def reset_token_revocation_store_for_tests(store: TokenRevocationStore | None = None) -> None:
    global _store
    _store = store
    _default_memory_store.reset()


def revoke_access_token(jti: str | None, ttl_seconds: int) -> None:
    """撤销某个访问令牌（jti），直到其剩余寿命耗尽（TTL）。"""
    if not jti:
        return
    try:
        get_token_revocation_store().revoke(jti, ttl_seconds)
    except Exception:  # noqa: BLE001 - 撤销失败不阻断登出主流程（epoch/TTL 兜底）
        pass


def is_token_revoked(jti: str | None) -> bool:
    """查询 jti 是否已被撤销（黑名单命中即应拒绝请求）。"""
    if not jti:
        return False
    try:
        return bool(get_token_revocation_store().is_revoked(jti))
    except Exception:  # noqa: BLE001 - 存储故障放行（不阻断合法请求）
        return False


__all__ = [
    "TokenRevocationStore",
    "InMemoryTokenRevocationStore",
    "RedisTokenRevocationStore",
    "get_token_revocation_store",
    "reset_token_revocation_store_for_tests",
    "revoke_access_token",
    "is_token_revoked",
]
