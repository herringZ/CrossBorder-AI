"""P2.9-05 同步任务**分布式互斥锁**（Redis SET NX PX / 进程内回退），支持多 worker。

设计目标（任务书「Redis 锁 TTL / 安全释放 / 多 worker」）：

- **互斥**：同一 ``(org, job)`` 同一时刻只允许一个 worker 执行；其余 worker 获取锁失败即跳过
  （避免重复拉取/重复写库；配合引擎幂等 upsert 双保险）。
- **TTL**：锁带过期时间（``sync_lock_ttl_seconds``，须 > 单次同步 wall-clock timeout）。
  worker 进程崩溃/被 SIGKILL 时锁到期自动释放，下一次执行可重新获取 —— **锁可恢复**。
- **安全释放**：释放时**比较持有者 token**，只删除自己持有的锁（Lua compare-and-del / 进程内 token 比对），
  绝不误删他人（或已过期后被他人重新获取）的锁。

后端选择 ``SYNC_LOCK_BACKEND``：``memory``（默认，单实例）/ ``redis``（多实例共享）。
真实 Redis = NOT VERIFIED（本机无 Redis）；单测覆盖 memory 语义与 Redis 命令契约（伪客户端）。
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Protocol

from app.core.config import get_settings

#: 安全释放 Lua：仅当值等于持有者 token 时删除（compare-and-delete，原子）。
_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""


class SyncLockStore(Protocol):
    """同步锁存储接口。"""

    def acquire(self, key: str, token: str, ttl_seconds: int) -> bool: ...

    def release(self, key: str, token: str) -> bool: ...

    def is_locked(self, key: str) -> bool: ...


class InMemorySyncLockStore:
    """进程内锁（线程安全 + TTL）。仅单实例有效；多实例请用 Redis。"""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str, token: str, ttl_seconds: int) -> bool:
        now = time.monotonic()
        with self._lock:
            existing = self._data.get(key)
            if existing is not None:
                _tok, expires_at = existing
                if now < expires_at:
                    return False  # 被他人持有且未过期
                # 已过期 -> 可抢占（锁可恢复）
            self._data[key] = (token, now + max(1, int(ttl_seconds)))
            return True

    def release(self, key: str, token: str) -> bool:
        with self._lock:
            existing = self._data.get(key)
            if existing is not None and existing[0] == token:
                del self._data[key]
                return True
            return False

    def is_locked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            existing = self._data.get(key)
            return bool(existing is not None and now < existing[1])

    def reset(self) -> None:
        with self._lock:
            self._data.clear()


class RedisSyncLockStore:
    """Redis 锁：``SET key token NX PX ttl`` 获取；Lua compare-and-del 安全释放。

    真实 Redis 未验证（NOT VERIFIED）；本类命令契约与官方语义一致。
    """

    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def acquire(self, key: str, token: str, ttl_seconds: int) -> bool:
        # NX：仅当不存在时设置；PX：毫秒级过期（TTL，锁可恢复）。
        ok = self.redis.set(key, token, nx=True, px=max(1, int(ttl_seconds)) * 1000)
        return bool(ok)

    def release(self, key: str, token: str) -> bool:
        try:
            return bool(self.redis.eval(_RELEASE_LUA, 1, key, token))
        except Exception:  # noqa: BLE001 - 释放失败不影响主流程（TTL 兜底）
            return False

    def is_locked(self, key: str) -> bool:
        try:
            return bool(self.redis.exists(key))
        except Exception:  # noqa: BLE001
            return False


_store: SyncLockStore | None = None
_default_memory_store = InMemorySyncLockStore()


def get_sync_lock_store() -> SyncLockStore:
    """按 ``SYNC_LOCK_BACKEND`` 返回锁存储（redis 时惰性构造，失败回退进程内）。"""
    global _store
    settings = get_settings()
    backend = (settings.sync_lock_backend or "memory").strip().lower()
    if backend == "redis":
        if _store is None or not isinstance(_store, RedisSyncLockStore):
            try:
                from app.redis_client import get_redis

                _store = RedisSyncLockStore(get_redis())
            except Exception:  # noqa: BLE001 - Redis 不可用回退进程内（不阻断同步）
                _store = _default_memory_store
        return _store
    return _default_memory_store


def reset_sync_lock_store_for_tests(store: SyncLockStore | None = None) -> None:
    """测试用：重置锁存储单例（并清空默认进程内锁）。"""
    global _store
    _store = store
    _default_memory_store.reset()


def sync_lock_key(organization_id: int, job_id: int) -> str:
    """锁键：按 (org, job) 维度（org 前缀隔离不同租户，避免键冲突）。"""
    return f"synclock:{int(organization_id)}:{int(job_id)}"


def acquire_sync_lock(
    organization_id: int, job_id: int, *, ttl_seconds: int | None = None,
    store: SyncLockStore | None = None,
) -> str | None:
    """尝试获取锁；成功返回持有者 token（用于安全释放），失败返回 None。"""
    settings = get_settings()
    ttl = int(ttl_seconds if ttl_seconds is not None else settings.sync_lock_ttl_seconds)
    token = uuid.uuid4().hex
    store = store or get_sync_lock_store()
    if store.acquire(sync_lock_key(organization_id, job_id), token, ttl):
        return token
    return None


def release_sync_lock(
    organization_id: int, job_id: int, token: str, *, store: SyncLockStore | None = None
) -> bool:
    """安全释放：仅当自己仍持有锁才删除。"""
    store = store or get_sync_lock_store()
    return store.release(sync_lock_key(organization_id, job_id), token)


__all__ = [
    "SyncLockStore",
    "InMemorySyncLockStore",
    "RedisSyncLockStore",
    "get_sync_lock_store",
    "reset_sync_lock_store_for_tests",
    "sync_lock_key",
    "acquire_sync_lock",
    "release_sync_lock",
]
