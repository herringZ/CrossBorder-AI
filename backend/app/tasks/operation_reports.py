"""P2.10-08 Celery 定时任务：日报 / 周报生成。

- ``generate_scheduled_operation_reports``：Beat 周期（每 15 分钟）扫描**所有开启调度的租户**，
  逐 org 构造系统上下文（org 仅服务端解析）-> ``OperationReportsService.run_due`` 按各自时区
  判断到点且本周期未生成才生成（幂等 + 时区 + 开关）。
- ``generate_single_operation_report``：按 report_id 异步生成/重新生成（人工触发/重试）。

真实触发需 Celery Beat + Worker（本机无 Redis/Worker 时 NOT VERIFIED）。
"""
from __future__ import annotations

from app.celery_app import (
    REPORT_MAX_RETRIES,
    REPORT_RETRY_BACKOFF_BASE,
    REPORT_RETRY_BACKOFF_MAX,
    celery_app,
)
from app.tasks.reliability import compute_retry_countdown


@celery_app.task(name="app.tasks.generate_scheduled_operation_reports", bind=True, max_retries=0)
def generate_scheduled_operation_reports(self) -> dict:  # noqa: ANN001
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.operation_report import ReportSchedule
    from app.security.tenant import TenantContext
    from app.services.operation_reports import OperationReportsService

    # 1) 仅取有开启调度的 org（org 仅服务端解析，绝不来自外部消息）。
    with SessionLocal() as s:
        org_ids = sorted(
            {
                int(r.organization_id)
                for r in s.execute(
                    select(ReportSchedule).where(ReportSchedule.enabled.is_(True))
                ).scalars().all()
            }
        )

    results: list[dict] = []
    generated = 0
    for org_id in org_ids:
        with SessionLocal() as s:
            ctx = TenantContext(organization_id=org_id, user_id=None, role="system")
            svc = OperationReportsService(s, ctx)
            try:
                items = svc.run_due()
            except Exception as exc:  # noqa: BLE001 - 单 org 失败不影响其它 org
                results.append(
                    {"organization_id": org_id, "error": type(exc).__name__, "error_code": getattr(exc, "code", None)}
                )
                continue
            generated += sum(1 for it in items if it.get("status") in ("ready", "stale"))
            results.extend({"organization_id": org_id, **it} for it in items)
    return {"organizations": len(org_ids), "generated": generated, "results": results}


@celery_app.task(
    name="app.tasks.generate_single_operation_report",
    bind=True,
    max_retries=REPORT_MAX_RETRIES,
    default_retry_delay=REPORT_RETRY_BACKOFF_BASE,
)
def generate_single_operation_report(self, report_id: int) -> dict:  # noqa: ANN001
    from app.db.session import SessionLocal
    from app.models.operation_report import OperationReport
    from app.security.tenant import TenantContext
    from app.services.operation_reports import OperationReportsService

    with SessionLocal() as s:
        row = s.get(OperationReport, int(report_id))
        if row is None:
            return {"ok": False, "error_code": "report_not_found", "report_id": int(report_id)}
        ctx = TenantContext(organization_id=int(row.organization_id), user_id=None, role="system")
        svc = OperationReportsService(s, ctx)
        try:
            report = svc.regenerate(int(report_id))
        except Exception as exc:  # noqa: BLE001 - 失败按 max_retries 重试
            # 指数退避（60s -> 120s -> ...，封顶 REPORT_RETRY_BACKOFF_MAX），避免瞬时拥塞叠加。
            countdown = compute_retry_countdown(
                self.request.retries,
                base_seconds=REPORT_RETRY_BACKOFF_BASE,
                max_seconds=REPORT_RETRY_BACKOFF_MAX,
            )
            raise self.retry(exc=exc, countdown=countdown)
    return {"ok": True, "report_id": report["id"], "status": report["status"], "version": report["version"]}


__all__ = ["generate_scheduled_operation_reports", "generate_single_operation_report"]
