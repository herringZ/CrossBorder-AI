"""写操作幂等（Idempotency-Key）辅助（Redis SET/GET，测试可用内存实现）。"""
from __future__ import annotations

import json
import time
from typing import Protocol


class IdempotencyStore(Protocol):
    def get(self, key: str) -> dict | None: ...
    def set(self, key: str, value: dict, ttl_seconds: int) -> None: ...


class InMemoryIdempotencyStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[dict, float]] = {}

    def get(self, key: str) -> dict | None:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires = item
        if expires <= time.monotonic():
            self._data.pop(key, None)
            return None
        return value

    def set(self, key: str, value: dict, ttl_seconds: int) -> None:
        self._data[key] = (dict(value), time.monotonic() + ttl_seconds)


class RedisIdempotencyStore:
    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def get(self, key: str) -> dict | None:
        raw = self.redis.get(key)
        return json.loads(raw) if raw else None

    def set(self, key: str, value: dict, ttl_seconds: int) -> None:
        self.redis.set(key, json.dumps(value), ex=ttl_seconds)


_store: IdempotencyStore | None = None


def get_idempotency_store() -> IdempotencyStore:
    """FastAPI 依赖：默认 Redis 实现（懒加载）；测试可 override。"""
    global _store
    if _store is None:
        from app.redis_client import get_redis

        _store = RedisIdempotencyStore(get_redis())
    return _store


def reset_idempotency_store_for_tests(store: IdempotencyStore | None) -> None:
    global _store
    _store = store
