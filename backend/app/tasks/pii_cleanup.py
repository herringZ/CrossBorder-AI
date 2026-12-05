"""PII 到期清理任务（Celery Beat 每日触发）。

真实运行时由 worker 执行；本机无 Redis/Worker 时为 NOT VERIFIED（见 P2-002 汇报）。
"""
from __future__ import annotations

from app.celery_app import celery_app


@celery_app.task(name="app.tasks.pii_cleanup")
def cleanup_expired_pii() -> dict:
    """扫描到期（> PII_RETENTION_DAYS）的买家 PII，删除或永久去标识化。"""
    from app.db.session import SessionLocal

    with SessionLocal() as session:
        from app.services.pii_service import PiiRetentionService

        result = PiiRetentionService(session).run_cleanup()
        session.commit()
    return result
