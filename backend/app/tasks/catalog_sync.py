"""P2.8-03 Celery 任务：执行单个同步任务（Worker 侧）。

安全要点（**不只信消息 org**）：
- 任务参数只带 ``job_id``（可选 ``organization_id`` 仅作对账提示）；**权威 org 从 DB 的
  ``SyncJob.organization_id`` 读取**，与消息中的 org 不一致时不采信消息值。
- 复验店铺归属 / 凭证 / 能力在 ``SyncService.run_job`` 内完成（``resolve_biz_access`` fail-closed）。
- 客户端由 ``build_shopee_client`` 按环境构造（生产 Live / 非生产 Mock，禁静默回退）。

真实触发需 Celery Worker + Redis（本机无 Redis/Worker 时 NOT VERIFIED）。
"""
from __future__ import annotations

from app.celery_app import celery_app


@celery_app.task(name="app.tasks.run_catalog_sync", bind=True, max_retries=0)
def run_catalog_sync(self, job_id: int, organization_id: int | None = None) -> dict:  # noqa: ANN001
    from app.adapters.platforms.shopee.factory import build_shopee_client
    from app.db.session import SessionLocal
    from app.models.sync import SyncJob
    from app.security.tenant import TenantContext
    from app.services.sync_service import SyncService

    with SessionLocal() as session:
        job = session.get(SyncJob, int(job_id))
        if job is None:
            return {"job_id": job_id, "status": "not_found"}
        # 权威 org 以 DB 为准；消息 org 仅用于对账告警，不参与授权。
        authoritative_org = int(job.organization_id)
        mismatch = organization_id is not None and int(organization_id) != authoritative_org
        ctx = TenantContext(organization_id=authoritative_org, user_id=None, role="system")
        svc = SyncService(session, ctx, client=build_shopee_client())
        result = svc.run_job(int(job_id))
        return {
            "job_id": job_id,
            "status": result.get("status"),
            "organization_mismatch": mismatch,
            "result": result,
            "task_id": self.request.id,
        }


__all__ = ["run_catalog_sync"]
