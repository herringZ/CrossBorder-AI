"""Authorization Code 一次性消费存储（防同码重放）。

Shopee 侧 code 本身一次性（官方：10 分钟、仅一次）；我们在**服务端**再加一道
「同码只处理一次」的幂等门，避免回调被重复提交导致重复兑换/重复落库。

- ``hash_code``：只存 SHA-256，不保存原始 code。
- ``InMemoryCodeConsumptionStore``：单进程/测试用（线程安全）。
- ``RedisCodeConsumptionStore``：生产多实例用（SET NX EX），**未在真实 Redis 上验证**。
"""
from __future__ import annotations

import threading
from typing import Protocol

from .common import sha256_hex


def hash_code(code: str) -> str:
    return sha256_hex(code)


class CodeConsumptionStore(Protocol):
    def try_consume(self, code_hash: str) -> bool:
        """首次消费返回 True；重复消费返回 False。"""
        ...


class InMemoryCodeConsumptionStore:
    """进程内去重（测试/单实例）。"""

    def __init__(self) -> None:
        self._seen: set[str] = set()
        self._lock = threading.Lock()

    def try_consume(self, code_hash: str) -> bool:
        with self._lock:
            if code_hash in self._seen:
                return False
            self._seen.add(code_hash)
            return True


class RedisCodeConsumptionStore:
    """Redis SETNX 去重（生产多实例，TTL 略大于 code 有效期）。未验证真实 Redis。"""

    def __init__(self, redis_client, ttl_seconds: int = 900) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds

    def try_consume(self, code_hash: str) -> bool:
        # SET key 1 NX EX ttl -> True 表示首次设置成功
        return bool(
            self._redis.set(f"oauth:code:{code_hash}", "1", nx=True, ex=self._ttl)
        )
