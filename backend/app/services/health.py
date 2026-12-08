"""健康检查服务层（P2.11-07）。

对 DB / Redis / Celery Worker / Beat / LLM Provider 做真实探测，返回结构化结果。
所有异常都被捕获并转成 "down"/"unknown" 状态，避免健康端点因单个依赖抛异常。

端点语义（见 ``docs/P2.11_OBSERVABILITY.md``）：
- **liveness**（``/health/live``）：仅进程存活；**不检查任何依赖**（依赖不可用不得令 live 失败）。
- **readiness**（``/health/ready``）：能否对外提供业务 —— 仅依赖 **DB + Redis**（关键）。
- **dependencies**（``/health/dependencies``）：逐依赖诊断（DB/Redis/Worker/Beat/LLM），供排障。
- **/health**：向后兼容的完整检查（db/redis/worker），任一 down 返回 503。

依赖探测同时刷新 ``dependency_up{dependency=...}`` 指标，供 /metrics 与告警使用。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from sqlalchemy import text

from app.celery_app import celery_app
from app.core import metrics as metrics_mod
from app.core.config import get_settings
from app.db.session import engine
from app.redis_client import get_redis

logger = logging.getLogger(__name__)

OK = "ok"
DOWN = "down"
UNKNOWN = "unknown"

#: 关键依赖（readiness 判定）。
CRITICAL_DEPENDENCIES = ("db", "redis")


@dataclass
class CheckResult:
    status: str
    detail: str = ""

    def as_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail}


@dataclass
class HealthReport:
    status: str
    checks: dict[str, CheckResult] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "checks": {name: c.as_dict() for name, c in self.checks.items()},
        }


def _record_dependency(name: str, status: str) -> None:
    try:
        metrics_mod.set_dependency_up(name, status == OK)
    except Exception:  # noqa: BLE001 - 指标旁路
        pass


def check_db() -> CheckResult:
    """执行 SELECT 1 验证数据库连通。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        result = CheckResult(OK, "SELECT 1 成功")
    except Exception as exc:  # noqa: BLE001 - 需要捕获全部异常做降级
        logger.warning("db health check failed: %s", exc)
        result = CheckResult(DOWN, f"{type(exc).__name__}: {exc}")
    _record_dependency("db", result.status)
    return result


def check_redis() -> CheckResult:
    """PING Redis 验证连通。"""
    try:
        pong = get_redis().ping()
        if pong:
            result = CheckResult(OK, "PING -> PONG")
        else:
            result = CheckResult(DOWN, "PING 未返回真值")
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis health check failed: %s", exc)
        result = CheckResult(DOWN, f"{type(exc).__name__}: {exc}")
    _record_dependency("redis", result.status)
    return result


def check_worker() -> CheckResult:
    """通过 Celery control.inspect 探测活跃 worker。"""
    settings = get_settings()
    try:
        inspector = celery_app.control.inspect(timeout=settings.health_check_timeout)
        active = inspector.ping() or {}
        if active:
            hosts = ", ".join(sorted(active.keys()))
            result = CheckResult(OK, f"worker 在线: {hosts}")
        else:
            result = CheckResult(DOWN, "未发现活跃 Celery worker（可能未启动或 broker 不可达）")
    except Exception as exc:  # noqa: BLE001
        logger.warning("worker health check failed: %s", exc)
        result = CheckResult(DOWN, f"{type(exc).__name__}: {exc}")
    _record_dependency("worker", result.status)
    return result


def record_beat_heartbeat() -> bool:
    """写入 Beat 心跳（由 Beat sidecar / 周期性钩子调用）；返回是否写入成功。

    真实 Beat 心跳需 Redis（本机无 Redis → NOT VERIFIED）。心跳键带 TTL，过期即视作 Beat 缺失。
    """
    settings = get_settings()
    try:
        client = get_redis()
        client.set(
            settings.beat_heartbeat_key,
            str(int(time.time())),
            ex=int(settings.beat_heartbeat_ttl_seconds),
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("beat heartbeat write failed: %s", exc)
        return False


def check_beat() -> CheckResult:
    """通过 Redis 心跳键探测 Beat 是否存活。

    - 心跳键存在 → ok（附最近时间戳）；
    - 心跳键缺失 → down（Beat 未运行或未上报）；
    - Redis 不可用 → unknown（无法判定，不臆造）。
    """
    settings = get_settings()
    try:
        client = get_redis()
        raw = client.get(settings.beat_heartbeat_key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("beat health check failed (redis): %s", exc)
        result = CheckResult(UNKNOWN, f"无法读取心跳（{type(exc).__name__}）")
        _record_dependency("beat", result.status)
        return result
    if raw in (None, ""):
        result = CheckResult(DOWN, "Beat 心跳缺失（未运行或未上报）")
    else:
        result = CheckResult(OK, f"Beat 心跳 ts={raw}")
    _record_dependency("beat", result.status)
    return result


def check_llm_provider() -> CheckResult:
    """探测默认 LLM Provider 可用性（不发起真实调用）。"""
    name = "unknown"
    try:
        from app.ai.registry import get_provider_registry

        provider = get_provider_registry().get()
    except Exception as exc:  # noqa: BLE001
        logger.warning("llm provider check failed: %s", exc)
        result = CheckResult(DOWN, f"{type(exc).__name__}: {exc}")
        _record_dependency("llm_provider", result.status)
        try:
            metrics_mod.set_llm_provider_up(name, False)
        except Exception:  # noqa: BLE001
            pass
        return result
    try:
        name = getattr(provider, "name", "unknown")
        provider_type = getattr(provider, "provider_type", "unknown")
        if not bool(provider.is_available()):
            result = CheckResult(DOWN, f"provider={name} 不可用（禁用或缺凭证）")
        else:
            result = CheckResult(OK, f"provider={name} type={provider_type} 可用")
    except Exception as exc:  # noqa: BLE001
        result = CheckResult(UNKNOWN, f"{type(exc).__name__}: {exc}")
    _record_dependency("llm_provider", result.status)
    try:
        metrics_mod.set_llm_provider_up(name, result.status == OK)
    except Exception:  # noqa: BLE001
        pass
    return result


def run_health_checks() -> HealthReport:
    """向后兼容：db / redis / worker 三项，任一 down 即整体 down。"""
    checks = {
        "db": check_db(),
        "redis": check_redis(),
        "worker": check_worker(),
    }
    overall = OK if all(c.status == OK for c in checks.values()) else DOWN
    return HealthReport(status=overall, checks=checks)


def run_readiness_checks() -> HealthReport:
    """就绪检查：仅 DB + Redis（关键依赖）。二者皆 ok 才 ready。"""
    checks = {"db": check_db(), "redis": check_redis()}
    overall = OK if all(c.status == OK for c in checks.values()) else DOWN
    return HealthReport(status=overall, checks=checks)


def run_dependency_checks() -> HealthReport:
    """逐依赖诊断：db/redis/worker/beat/llm_provider。

    总体状态：
    - ``down``：任一**关键**依赖（db/redis）不可用；
    - ``degraded``：关键依赖可用，但存在非关键依赖 down/unknown；
    - ``ok``：全部可用。
    """
    checks = {
        "db": check_db(),
        "redis": check_redis(),
        "worker": check_worker(),
        "beat": check_beat(),
        "llm_provider": check_llm_provider(),
    }
    critical_down = any(checks[name].status != OK for name in CRITICAL_DEPENDENCIES)
    non_ok = any(c.status != OK for c in checks.values())
    if critical_down:
        overall = DOWN
    elif non_ok:
        overall = "degraded"
    else:
        overall = OK
    return HealthReport(status=overall, checks=checks)


#: /health/dependencies 中每个依赖的角色说明（便于排障阅读）。
DEPENDENCY_ROLES = {
    "db": "MySQL（关键，readiness 依赖）",
    "redis": "Redis（关键：限流/锁/配额/缓存）",
    "worker": "Celery Worker（后台任务执行）",
    "beat": "Celery Beat（周期调度；经 Redis 心跳探测）",
    "llm_provider": "LLM Provider（AI 功能）",
}


def collect_sync_freshness() -> float | None:
    """查询最近一次成功同步时间并刷新 ``sync_freshness_seconds`` 指标（best-effort）。

    无 DB / 无成功记录时返回 None（不臆造）。仅用于 ``/metrics?business=1`` 等按需采集。
    """
    try:
        from datetime import datetime

        from sqlalchemy import func, select

        from app.db.session import SessionLocal
        from app.models.enums import SyncJobStatus
        from app.models.sync import SyncJob

        with SessionLocal() as session:
            last = session.execute(
                select(func.max(SyncJob.finished_at)).where(
                    SyncJob.status.in_(
                        [SyncJobStatus.SUCCESS, SyncJobStatus.PARTIAL_SUCCESS]
                    )
                )
            ).scalar()
        if last is None:
            return None
        if getattr(last, "tzinfo", None) is not None:
            now = datetime.now(tz=last.tzinfo)
        else:
            now = datetime.now()
        age = max(0.0, (now - last).total_seconds())
        metrics_mod.set_sync_freshness(age, scope="all")
        return age
    except Exception as exc:  # noqa: BLE001 - 采集失败不影响 /metrics 主体
        logger.warning("collect_sync_freshness failed: %s", exc)
        return None


__all__ = [
    "OK",
    "DOWN",
    "UNKNOWN",
    "CRITICAL_DEPENDENCIES",
    "CheckResult",
    "HealthReport",
    "check_db",
    "check_redis",
    "check_worker",
    "check_beat",
    "check_llm_provider",
    "record_beat_heartbeat",
    "run_health_checks",
    "run_readiness_checks",
    "run_dependency_checks",
    "collect_sync_freshness",
    "DEPENDENCY_ROLES",
]
