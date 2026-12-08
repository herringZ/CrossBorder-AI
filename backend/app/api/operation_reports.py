"""P2.10-08 定时日报 / 周报 REST API。

端点（前缀 ``/api/v1/operation-reports``，需认证 + 多租户）：

- ``GET  /operation-reports/schedules``        调度配置列表（开关/时区/时刻）
- ``PUT  /operation-reports/schedules``        新增或更新调度配置
- ``GET  /operation-reports``                  报告历史（按类型/店铺筛选）
- ``POST /operation-reports/generate``         人工触发生成（daily/weekly）
- ``GET  /operation-reports/{id}``             报告详情
- ``POST /operation-reports/{id}/regenerate``  重新生成（version 递增，保留历史）

只读：报告内容来自后端只读 stats/analytics；无成功同步 -> STALE（不伪造）。租户隔离。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.agent_tools import ToolPermissionError
from app.services.operation_reports import (
    DEFAULT_TIMEZONE,
    OperationReportError,
    OperationReportsService,
)
from app.services.rate_limit import ai_rate_limit

router = APIRouter(prefix="/api/v1/operation-reports", tags=["operation-reports"])


def get_reports_llm_client() -> LLMClient | None:
    return None


class ScheduleUpsertIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: str
    enabled: bool = True
    timezone: str = DEFAULT_TIMEZONE
    schedule_hour: int = 8
    schedule_minute: int = 0
    schedule_weekday: int = 0
    store_id: int | None = None


class ReportGenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: str
    store_id: int | None = None
    force: bool = False


# 注意：静态路径 /schedules 必须在 /{report_id} 之前声明，避免被路径参数吞掉。
@router.get("/schedules")
def list_schedules(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    items = OperationReportsService(db, ctx).get_schedules()
    return {"schedules": items, "total": len(items)}


@router.put("/schedules")
def upsert_schedule(
    body: ScheduleUpsertIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = OperationReportsService(db, ctx)
    try:
        return svc.update_schedule(
            body.report_type, enabled=body.enabled, timezone_name=body.timezone,
            schedule_hour=body.schedule_hour, schedule_minute=body.schedule_minute,
            schedule_weekday=body.schedule_weekday, store_id=body.store_id,
        )
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
def list_reports(
    report_type: str | None = None,
    store_id: int | None = None,
    limit: int = 50,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    items = OperationReportsService(db, ctx).list_reports(
        report_type=report_type, store_id=store_id, limit=limit
    )
    return {"reports": items, "total": len(items)}


@router.post("/generate")
def generate_report(
    body: ReportGenerateIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_reports_llm_client),
) -> dict:
    # P2.10-11：报告生成触发 LLM 分析，按 org+user 限流（超限 429）。
    ai_rate_limit(organization_id=ctx.organization_id, user_id=ctx.user_id, scope="reports:generate")
    svc = OperationReportsService(db, ctx, llm_client=llm_client)
    try:
        return svc.generate(body.report_type, body.store_id, force=body.force)
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OperationReportError as exc:
        raise HTTPException(status_code=500, detail={"error_code": exc.code, "report_id": exc.report_id}) from exc


@router.get("/{report_id}")
def get_report(
    report_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return OperationReportsService(db, ctx).get_report(report_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{report_id}/regenerate")
def regenerate_report(
    report_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_reports_llm_client),
) -> dict:
    # P2.10-11：重新生成触发 LLM 分析，按 org+user 限流（超限 429）。
    ai_rate_limit(organization_id=ctx.organization_id, user_id=ctx.user_id, scope="reports:regenerate")
    svc = OperationReportsService(db, ctx, llm_client=llm_client)
    try:
        return svc.regenerate(report_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OperationReportError as exc:
        raise HTTPException(status_code=500, detail={"error_code": exc.code, "report_id": exc.report_id}) from exc


__all__ = ["router", "get_reports_llm_client"]
