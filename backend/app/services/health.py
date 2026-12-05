"""健康检查服务层。

对 DB / Redis / Celery Worker 三项依赖做真实探测，返回结构化结果。
所有异常都被捕获并转成 "down" 状态，避免 /health 因单个依赖抛异常。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy import text

from app.celery_app import celery_app
from app.core.config import get_settings
from app.db.session import engine
from app.redis_client import get_redis

logger = logging.getLogger(__name__)

OK = "ok"
DOWN = "down"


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


def check_db() -> CheckResult:
    """执行 SELECT 1 验证数据库连通。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return CheckResult(OK, "SELECT 1 成功")
    except Exception as exc:  # noqa: BLE001 - 需要捕获全部异常做降级
        logger.warning("db health check failed: %s", exc)
        return CheckResult(DOWN, f"{type(exc).__name__}: {exc}")


def check_redis() -> CheckResult:
    """PING Redis 验证连通。"""
    try:
        pong = get_redis().ping()
        if pong:
            return CheckResult(OK, "PING -> PONG")
        return CheckResult(DOWN, "PING 未返回真值")
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis health check failed: %s", exc)
        return CheckResult(DOWN, f"{type(exc).__name__}: {exc}")


def check_worker() -> CheckResult:
    """通过 Celery control.inspect 探测活跃 worker。"""
    settings = get_settings()
    try:
        inspector = celery_app.control.inspect(
            timeout=settings.health_check_timeout
        )
        active = inspector.ping() or {}
        if active:
            hosts = ", ".join(sorted(active.keys()))
            return CheckResult(OK, f"worker 在线: {hosts}")
        return CheckResult(DOWN, "未发现活跃 Celery worker（可能未启动或 broker 不可达）")
    except Exception as exc:  # noqa: BLE001
        logger.warning("worker health check failed: %s", exc)
        return CheckResult(DOWN, f"{type(exc).__name__}: {exc}")


def run_health_checks() -> HealthReport:
    """顺序执行三项检查并汇总总体状态。"""
    checks = {
        "db": check_db(),
        "redis": check_redis(),
        "worker": check_worker(),
    }
    overall = OK if all(c.status == OK for c in checks.values()) else DOWN
    return HealthReport(status=overall, checks=checks)
