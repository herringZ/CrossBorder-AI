"""P2.10-06 Agent Runtime REST API（NL 查询会话 / 多轮 / 工具清单）。

端点（前缀 ``/api/v1/agent``，全部需认证 + 多租户）：

- ``GET  /agent/tools``                       只读工具清单（名称/描述/输入输出 schema；无 secret）
- ``POST /agent/sessions``                    新建会话（可指定当前店铺/时间范围）
- ``GET  /agent/sessions``                    历史会话（org + user 隔离）
- ``GET  /agent/sessions/{id}``               会话详情 + 消息
- ``DELETE /agent/sessions/{id}``             删除会话
- ``POST /agent/sessions/{id}/messages``      发送自然语言问题 -> 执行只读工具 + LLM 组织
- ``GET  /agent/sessions/{id}/executions``    会话执行记录（审计）

安全：意图/工具为服务端确定性逻辑；数据来自后端只读 stats/analytics；LLM 只解释不编造；
会话按 org+user 隔离；Prompt Injection 仅告警不执行；只读、不进入 Phase 3。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.agent_runtime import AgentRuntime, AgentSessionNotFound
from app.services.agent_tools import ToolPermissionError, list_tools
from app.services.rate_limit import ai_rate_limit

router = APIRouter(prefix="/api/v1/agent", tags=["agent-runtime"])

#: Agent 单条消息字符上限（与 settings.agent_max_message_chars 双重校验）。
AGENT_MAX_MESSAGE_CHARS = 4000


def get_agent_llm_client() -> LLMClient | None:
    """默认返回 None（由 registry 解析 provider）；测试可 override 注入 MockProvider。"""
    return None


class AgentSessionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    store_id: int | None = None
    time_range: dict[str, Any] | None = None


class AgentMessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=AGENT_MAX_MESSAGE_CHARS)


@router.get("/tools")
def tools(ctx: TenantContext = Depends(get_tenant_context)) -> dict:
    """只读工具清单（schema 安全视图；无 secret/PII）。"""
    return {"tools": list_tools()}


@router.post("/sessions")
def create_session(
    body: AgentSessionCreateIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    rt = AgentRuntime(db, ctx)
    try:
        session_obj = rt.create_session(
            title=body.title, store_id=body.store_id, time_range=body.time_range
        )
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return AgentRuntime._session_view(session_obj)


@router.get("/sessions")
def list_sessions(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return {"sessions": AgentRuntime(db, ctx).list_sessions()}


@router.get("/sessions/{session_id}")
def get_session(
    session_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    rt = AgentRuntime(db, ctx)
    try:
        session_obj = rt.get_session(session_id)
    except AgentSessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "session": AgentRuntime._session_view(session_obj),
        "messages": rt.get_messages(session_id),
    }


@router.delete("/sessions/{session_id}")
def delete_session(
    session_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    try:
        AgentRuntime(db, ctx).delete_session(session_id)
    except AgentSessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": True, "session_id": session_id}


@router.get("/sessions/{session_id}/executions")
def list_executions(
    session_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return {"executions": AgentRuntime(db, ctx).list_executions(session_id)}
    except AgentSessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/messages")
def post_message(
    session_id: int,
    body: AgentMessageIn,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_agent_llm_client),
) -> dict:
    # P2.10-11：AI 端点频率限制（按 org+user；超限 429）。
    ai_rate_limit(organization_id=ctx.organization_id, user_id=ctx.user_id, scope="agent")
    rt = AgentRuntime(db, ctx, llm_client=llm_client)
    try:
        return rt.handle(session_id, body.content)
    except AgentSessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


__all__ = ["router", "get_agent_llm_client"]
