"""健康检查与指标路由（P2.11-07）。

端点语义（严格区分，依赖不可用**不得**令 liveness 失败）：
- ``GET /health/live``          存活探针：**仅进程存活**，恒 200（不检查任何依赖）。
- ``GET /health/ready``         就绪探针：DB + Redis 关键依赖，任一不可用 → 503。
- ``GET /health/dependencies``  依赖诊断：DB/Redis/Worker/Beat/LLM 逐项状态；关键依赖 down → 503，
                                否则 200（degraded 也 200，便于排障）。
- ``GET /health``              向后兼容：完整检查（db/redis/worker），任一 down → 503。
- ``GET /metrics``             Prometheus 文本指标（含 HTTP/Celery/LLM/Redis 限流/业务新鲜度）。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.core import metrics as metrics_mod
from app.core.config import get_settings
from app.services import health as health_mod
from app.services.health import OK

router = APIRouter(tags=["health"])


def _base_payload() -> dict:
    settings = get_settings()
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
    }


@router.get("/health/live")
def liveness() -> dict:
    """存活探针：仅进程存活；**绝不**因依赖不可用而失败。"""
    payload = {"status": OK}
    payload.update(_base_payload())
    return payload


@router.get("/health/ready")
def readiness(response: Response) -> dict:
    """就绪探针：仅关键依赖（DB + Redis）。"""
    report = health_mod.run_readiness_checks()
    if report.status != OK:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    payload = {"status": report.status}
    payload.update(_base_payload())
    payload["checks"] = {name: c.as_dict() for name, c in report.checks.items()}
    return payload


@router.get("/health/dependencies")
def dependencies(response: Response) -> dict:
    """依赖诊断：逐依赖状态（db/redis/worker/beat/llm_provider）。"""
    report = health_mod.run_dependency_checks()
    if report.status == health_mod.DOWN:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    payload = {"status": report.status}
    payload.update(_base_payload())
    payload["checks"] = {
        name: {
            **c.as_dict(),
            "role": health_mod.DEPENDENCY_ROLES.get(name),
        }
        for name, c in report.checks.items()
    }
    payload["critical"] = list(health_mod.CRITICAL_DEPENDENCIES)
    return payload


@router.get("/health")
def health(response: Response) -> dict:
    report = health_mod.run_health_checks()
    if report.status != OK:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    payload = {"status": report.status}
    payload.update(_base_payload())
    payload.update(report.as_dict())
    return payload


@router.get("/metrics")
def metrics(
    business: bool = Query(default=False, description="额外采集业务同步新鲜度（查库，best-effort）"),
) -> Response:
    """Prometheus 文本指标端点（无第三方依赖，自实现 exposition）。"""
    settings = get_settings()
    if not bool(getattr(settings, "metrics_enabled", True)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="metrics disabled")
    if business or bool(getattr(settings, "metrics_collect_business", False)):
        health_mod.collect_sync_freshness()
    body = metrics_mod.prometheus_text()
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")
