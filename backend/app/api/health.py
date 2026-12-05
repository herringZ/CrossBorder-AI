"""/health 路由。

- GET /health       完整就绪检查（db / redis / worker），任一失败返回 503。
- GET /health/live  存活探针，进程存活即 200。
"""
from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.core.config import get_settings
from app.services.health import OK, run_health_checks

router = APIRouter(tags=["health"])


@router.get("/health/live")
def liveness() -> dict:
    settings = get_settings()
    return {
        "status": OK,
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
    }


@router.get("/health")
def health(response: Response) -> dict:
    settings = get_settings()
    report = run_health_checks()
    if report.status != OK:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    payload = {
        "status": report.status,
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
    }
    payload.update(report.as_dict())
    return payload
