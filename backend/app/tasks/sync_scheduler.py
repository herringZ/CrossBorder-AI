"""P2.6-SYNC：Celery 定时扫描任务——扫描所有租户到期同步配置并执行。

真实触发需 Celery Beat + Worker（本机无 Redis/Worker 时 NOT VERIFIED）。
调度入口（业务逻辑）在 SyncService.run_due；本任务仅按 org 构造系统上下文逐组织执行。
"""
from __future__ import annotations

from app.celery_app import celery_app


@celery_app.task(name="app.tasks.run_due_syncs", bind=True, max_retries=0)
def run_due_syncs(self) -> dict:  # noqa: ANN001
    from sqlalchemy import select

    from app.adapters.platforms.shopee.mock import MockShopeeClient
    from app.db.session import SessionLocal
    from app.models.sync_config import SyncConfig
    from app.security.tenant import TenantContext
    from app.services.sync_service import SyncService

    executed: list[dict] = []
    with SessionLocal() as s:
        orgs = {
            c.organization_id
            for c in s.execute(
                select(SyncConfig).where(SyncConfig.enabled.is_(True))
            ).scalars().all()
        }
    for org_id in orgs:
        with SessionLocal() as s:
            ctx = TenantContext(organization_id=org_id, user_id=None, role="system")
            svc = SyncService(s, ctx, client=MockShopeeClient())
            executed.extend(svc.run_due())
    return {"executed": len(executed), "results": executed}
