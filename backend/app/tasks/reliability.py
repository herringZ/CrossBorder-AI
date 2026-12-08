"""Celery 可靠性支撑工具（P2.11-05）：幂等键 / 幂等存储 / 失败记录 / 状态查询 / 重试退避。

设计原则：
- **纯基础设施**：本模块不改动任何业务任务逻辑，业务任务照常实现；幂等键与失败记录通过
  ``app.tasks.reliability_tasks`` 中挂载的 Celery 信号横向完成。
- **诚实降级**：Redis 不可用时幂等存储回落到进程内实现（仅单实例有效，生产必须 Redis）；
  本机无 Redis/Docker 时真实分布式语义 **NOT VERIFIED**。
- **不泄密**：失败记录中的参数/异常文本统一经 ``app.core.redaction`` 脱敏后再落盘/入内存。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Deque, Protocol, runtime_checkable

logger = logging.getLogger("celery.reliability")


# ---------------------------------------------------------------------------
# 1) 重试退避
# ---------------------------------------------------------------------------
def compute_retry_countdown(
    retries: int,
    base_seconds: int = 60,
    max_seconds: int = 1800,
    jitter: float = 0.0,
    rng: Callable[[], float] | None = None,
) -> int:
    """指数退避：``base * 2**retries``，封顶 ``max_seconds``。

    ``jitter`` 为 0..1 的"等量抖动"比例（delay/2 + rand*delay/2），仅 >0 时引入随机，
    便于测试用 ``jitter=0`` 得到确定值。
    """
    retries = max(0, int(retries))
    delay = float(base_seconds) * (2 ** retries)
    delay = min(float(max_seconds), delay)
    if jitter and jitter > 0:
        import random

        r = (rng or random.random)()
        half = delay / 2.0
        delay = half + half * float(r)
    return max(1, int(delay))


# ---------------------------------------------------------------------------
# 2) 幂等键
# ---------------------------------------------------------------------------
def make_idempotency_key(task_name: str, *parts: Any) -> str:
    """生成稳定幂等键：``<task_name>:<sha256(parts)[:40]>``。

    相同 (task_name, parts) 恒定产生相同键；不同 parts 产生不同键；不直接暴露原始参数
    （避免把 org/report_id 等明文写进键值存储的可读键位）。
    """
    raw = "|".join([str(task_name), *[str(p) for p in parts]])
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]
    return f"{task_name}:{digest}"


@runtime_checkable
class IdempotencyStore(Protocol):
    """幂等存储协议：``acquire`` 首次返回 True，重复返回 False。"""

    def acquire(self, key: str, ttl_seconds: int) -> bool:  # pragma: no cover - protocol
        ...

    def seen(self, key: str) -> bool:  # pragma: no cover - protocol
        ...

    def release(self, key: str) -> None:  # pragma: no cover - protocol
        ...


class InMemoryIdempotencyStore:
    """进程内幂等存储（单实例 / 测试）。带 TTL 过期。线程安全。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._data: dict[str, float] = {}

    def _purge(self, now: float) -> None:
        expired = [k for k, exp in self._data.items() if exp <= now]
        for k in expired:
            self._data.pop(k, None)

    def acquire(self, key: str, ttl_seconds: int) -> bool:
        now = self._clock()
        with self._lock:
            self._purge(now)
            if key in self._data:
                return False
            self._data[key] = now + max(1, int(ttl_seconds))
            return True

    def seen(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            self._purge(now)
            return key in self._data

    def release(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)


class RedisIdempotencyStore:
    """Redis 幂等存储：``SET key 1 NX EX ttl`` 原子占位（多实例共享）。

    契约级实现；真实 Redis 行为需在具备 Redis 的环境验证（本机 NOT VERIFIED）。
    """

    def __init__(self, client: Any, prefix: str = "celery:idem:") -> None:
        self._client = client
        self._prefix = prefix

    def _k(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def acquire(self, key: str, ttl_seconds: int) -> bool:
        result = self._client.set(self._k(key), "1", nx=True, ex=max(1, int(ttl_seconds)))
        return bool(result)

    def seen(self, key: str) -> bool:
        return bool(self._client.exists(self._k(key)))

    def release(self, key: str) -> None:
        self._client.delete(self._k(key))


def build_idempotency_store(
    backend: str | None = None,
    redis_url: str | None = None,
    prefix: str = "celery:idem:",
) -> IdempotencyStore:
    """按后端构造幂等存储：``redis`` -> RedisIdempotencyStore，否则 InMemory。"""
    backend = (backend or os.environ.get("CELERY_IDEMPOTENCY_BACKEND") or "memory").strip().lower()
    if backend == "redis":
        import redis  # 延迟导入，避免无 redis 依赖场景导入失败

        url = redis_url or os.environ.get("CELERY_BROKER_URL") or os.environ.get("REDIS_URL")
        client = redis.Redis.from_url(url) if url else redis.Redis()
        return RedisIdempotencyStore(client, prefix=prefix)
    return InMemoryIdempotencyStore()


# ---------------------------------------------------------------------------
# 3) 失败记录
# ---------------------------------------------------------------------------
def _redact_text(text: str | None) -> str | None:
    """用已知密钥明文做脱敏（不打印密钥；缺失配置时无操作）。"""
    if text is None:
        return None
    try:
        from app.core.redaction import known_secret_values

        for secret in known_secret_values():
            if secret:
                text = text.replace(secret, "***REDACTED***")
    except Exception:  # noqa: BLE001 - 脱敏失败绝不阻断记录
        pass
    return text


@dataclass
class FailureRecord:
    """一次失败/撤销的结构化记录（脱敏后）。"""

    task_name: str
    task_id: str | None
    state: str
    exception_type: str | None = None
    exception_message: str | None = None
    queue: str | None = None
    hostname: str | None = None
    pid: int | None = None
    retries: int = 0
    args_repr: str | None = None
    kwargs_repr: str | None = None
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FailureRecorder:
    """失败记录器：内存保留最近 N 条 + 可选 JSONL 落盘（追加写）。

    ``path`` 为空则仅内存（测试/无持久卷场景）。生产建议 ``CELERY_FAILURE_LOG=/var/log/...``。
    """

    def __init__(self, path: str | None = None, max_memory: int = 1000) -> None:
        self._path = path or os.environ.get("CELERY_FAILURE_LOG") or None
        self._lock = threading.Lock()
        self._recent: Deque[dict[str, Any]] = deque(maxlen=max_memory)

    def record(self, record: FailureRecord) -> dict[str, Any]:
        data = record.to_dict()
        data["exception_message"] = _redact_text(data.get("exception_message"))
        data["args_repr"] = _redact_text(data.get("args_repr"))
        data["kwargs_repr"] = _redact_text(data.get("kwargs_repr"))
        with self._lock:
            self._recent.append(data)
            if self._path:
                try:
                    os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
                    with open(self._path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
                except Exception as exc:  # noqa: BLE001 - 落盘失败不阻断
                    logger.warning("failure record persist failed: %s", type(exc).__name__)
        return data

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._recent)
        return items[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._recent.clear()


# ---------------------------------------------------------------------------
# 4) 结构化任务日志
# ---------------------------------------------------------------------------
def emit_task_log(event: str, level: str = "info", **fields: Any) -> None:
    """输出单行 JSON 结构化日志（便于采集/告警；字段统一脱敏）。"""
    payload = {
        "event": event,
        "ts": datetime.now(timezone.utc).isoformat(),
        "host": socket.gethostname(),
        **{k: _redact_text(v) if isinstance(v, str) else v for k, v in fields.items()},
    }
    line = json.dumps(payload, ensure_ascii=False, default=str)
    getattr(logger, level, logger.info)("celery.task %s", line)


def task_status(app: Any, task_id: str, include_result: bool = False) -> dict[str, Any]:
    """查询任务状态（状态可查）：基于 result backend 的 AsyncResult。"""
    from celery.result import AsyncResult

    res = AsyncResult(task_id, app=app)
    out: dict[str, Any] = {
        "task_id": task_id,
        "state": res.state,
        "ready": bool(res.ready()),
        "successful": bool(res.successful()) if res.ready() else False,
    }
    if res.state == "FAILURE":
        out["error"] = _redact_text(repr(res.result))
    if include_result and res.successful():
        out["result"] = res.result
    return out


def inspect_workers(app: Any, timeout: float = 5.0) -> dict[str, Any] | None:
    """返回存活 worker 的 ping 信息（无 worker 时返回 None / 空）。"""
    try:
        return app.control.inspect(timeout=timeout).ping()
    except Exception:  # noqa: BLE001
        return None


__all__ = [
    "compute_retry_countdown",
    "make_idempotency_key",
    "IdempotencyStore",
    "InMemoryIdempotencyStore",
    "RedisIdempotencyStore",
    "build_idempotency_store",
    "FailureRecord",
    "FailureRecorder",
    "emit_task_log",
    "task_status",
    "inspect_workers",
]
