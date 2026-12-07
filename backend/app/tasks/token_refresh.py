"""Token 自动刷新 Celery 任务（P2.6-002-05）。

- Beat 每 30 分钟触发（见 celery_app.beat_schedule["token-refresh"]）。
- 默认 `TOKEN_REFRESH_ENABLED=false`（不运行，避免误刷真实凭证）；启用后扫描临期 access token。
- 真实 Shopee 刷新调用由 Platform 层刷新器提供；默认 UnconfiguredRefresher（fail-closed，不伪造成功）。
"""
from __future__ import annotations

from app.celery_app import celery_app


@celery_app.task(name="app.tasks.token_refresh")
def refresh_tokens_task() -> dict:
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.services.token_refresh_service import build_default_service

    settings = get_settings()
    if not settings.token_refresh_enabled:
        return {"status": "disabled", "scanned": 0}

    with SessionLocal() as session:
        service = build_default_service(session)
        result = service.scan_and_refresh()
        session.commit()
    return result
