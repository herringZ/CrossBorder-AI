"""Redis 客户端封装。"""
from __future__ import annotations

from functools import lru_cache

import redis

from app.core.config import get_settings


@lru_cache
def get_redis() -> redis.Redis:
    """返回进程级 Redis 客户端（解码为字符串）。"""
    settings = get_settings()
    return redis.Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=settings.health_check_timeout,
        socket_timeout=settings.health_check_timeout,
    )
