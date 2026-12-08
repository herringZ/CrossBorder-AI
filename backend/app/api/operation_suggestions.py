"""P2.10-07 运营建议 / 待办 REST API。

端点（前缀 ``/api/v1/operation-suggestions``，需认证 + 多租户）：

- ``GET  /operation-suggestions``               列表（按状态/店铺/优先级筛选）
- ``POST /operation-suggestions``               人工录入建议
- ``POST /operation-suggestions/generate``      从某类分析结论生成建议（幂等）
- ``GET  /operation-suggestions/{id}``          详情
- ``POST /operation-suggestions/{id}/decision`` 记录决策（accept/dismiss/complete/reopen）

**只记录决策，不执行任何业务写操作**；不进入 Phase 3。租户隔离；无 secret/PII。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.agent_tools import ToolPermissionError
from app.services.operation_suggestions import (
    InvalidTransition,
    OperationSuggestionsService,
    SuggestionNotFound,
)
from app.services.rate_limit import ai_rate_limit

router = APIRouter(prefix="/api/v1/operation-suggestions", tags=["operation-suggestions"])


def get_suggestions_llm_client() -> LLMClient | None:
    return None


class SuggestionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    detail: str = ""
    recommended_action: str | None = None
    priority: str = "medium"
    store_id: int | None = None
    metric_refs: list[str] = Field(default_factory=list)


class SuggestionGenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_type: str
    store_id: int | None = None
    only_actionable: bool = True


class SuggestionDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    note: str | None = None


@router.get("")
def list_suggestions(
    status: str | None = None,
    store_id: int | None = None,
    priority: str | None = None,
    limit: int = 100,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    items = OperationSuggestionsService(db, ctx).list(
        status=status, store_id=store_id, priority=priority, limit=limit
    )
    return {"items": items, "total": len(items)}


@router.post("")
def create_suggestion(
    body: SuggestionCreateIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = OperationSuggestionsService(db, ctx)
    try:
        return svc.create(
            title=body.title, detail=body.detail, recommended_action=body.recommended_action,
            priority=body.priority, store_id=body.store_id, metric_refs=body.metric_refs,
        )
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/generate")
def generate_suggestions(
    body: SuggestionGenerateIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_suggestions_llm_client),
) -> dict:
    # P2.10-11：建议生成会触发 AI 分析，按 org+user 限流（超限 429）。
    ai_rate_limit(organization_id=ctx.organization_id, user_id=ctx.user_id, scope="suggestions:generate")
    svc = OperationSuggestionsService(db, ctx)
    try:
        return svc.generate_from_analysis(
            body.analysis_type, body.store_id, llm_client=llm_client,
            only_actionable=body.only_actionable,
        )
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{suggestion_id}")
def get_suggestion(
    suggestion_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return OperationSuggestionsService(db, ctx).get(suggestion_id)
    except SuggestionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{suggestion_id}/decision")
def decide_suggestion(
    suggestion_id: int,
    body: SuggestionDecisionIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    svc = OperationSuggestionsService(db, ctx)
    try:
        return svc.decide(suggestion_id, body.action, note=body.note)
    except SuggestionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


__all__ = ["router", "get_suggestions_llm_client"]
