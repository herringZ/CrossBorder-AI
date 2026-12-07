"""P2.8-03 Celery Beat→调度：扫描所有租户到期同步配置并执行。

链路：Celery Beat（每分钟）→ ``run_due_syncs`` → 逐组织构造**系统上下文**（org 仅服务端解析）
→ ``SyncService.run_due``（服务端创建任务 + 去重 + 执行 Sync 引擎 + 复验凭证）。

真实触发需 Celery Beat + Worker（本机无 Redis/Worker 时 NOT VERIFIED）。
单个任务也可由 ``app.tasks.catalog_sync.run_catalog_sync``（按 job_id）异步执行。
"""
from __future__ import annotations

from app.celery_app import celery_app


@celery_app.task(name="app.tasks.run_due_syncs", bind=True, max_retries=0)
def run_due_syncs(self) -> dict:  # noqa: ANN001
    from sqlalchemy import select

    from app.adapters.platforms.shopee.factory import build_shopee_client
    from app.db.session import SessionLocal
    from app.models.sync_config import SyncConfig
    from app.security.tenant import TenantContext
    from app.services.sync_service import SyncService

    # 1) 找出有待执行配置的租户（org 仅服务端解析，绝不来自外部消息）。
    with SessionLocal() as s:
        orgs = {
            int(c.organization_id)
            for c in s.execute(
                select(SyncConfig).where(SyncConfig.enabled.is_(True))
            ).scalars().all()
        }

    executed: list[dict] = []
    for org_id in sorted(orgs):
        with SessionLocal() as s:
            ctx = TenantContext(organization_id=org_id, user_id=None, role="system")
            svc = SyncService(s, ctx, client=build_shopee_client())
            executed.extend(svc.run_due())
    return {"executed": len(executed), "results": executed}


__all__ = ["run_due_syncs"]
