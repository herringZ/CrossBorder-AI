"""P2.10-06 Agent Runtime：自然语言查询编排（身份 → org/store → 意图 → 参数 → 选工具 →
调后端只读 API → LLM 组织 → 校验 → 返回 → 存会话/执行记录）。

强制设计（与团队 P2.10 约束一致）：

- **数据计算由后端**：意图/参数/选工具为确定性规则（``agent_intent``）；数据来自只读工具
  （``agent_tools`` → stats/analytics 服务）。LLM **只「理解/解释/建议」**，绝不产生指标。
- **无 org 越权 / 只读**：工具参数仅 store_id，执行前由服务端 ``ToolRegistry`` 校验店铺归属；
  本服务只写「会话/消息/执行」审计表，不写任何业务表、不进入 Phase 3。
- **Prompt Injection 防护 / 无 secret-PII**：用户消息与工具数据分离注入，数据视为不可信；
  Prompt 前递归剔除密钥/PII；命中注入话术仅告警不执行。
- **校验**：LLM 叙述数字必须能在后端权威数据中核对（``guard_narrative``），否则标记 verified=False。
- **多轮 + 租户隔离**：会话按 org + user 隔离；支持新建/历史/删除/当前店铺/时间范围。
- **降级**：LLM 不可用 -> 返回确定性 ``backend_summary``（来自后端数据），并标注 NOT VERIFIED。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.ai.errors import LLMError
from app.ai.types import ChatCompletionRequest, ChatMessage, ChatRole, ResponseFormat
from app.analytics.schema import AIInsightPayload
from app.core.alerting import emit_alert
from app.core.config import get_settings
from app.models.agent_runtime import AgentExecution, AgentMessage, AgentSession
from app.models.enums import AgentExecutionStatus, AgentMessageRole
from app.security.tenant import TenantContext
from app.services.agent_intent import IntentResult, classify
from app.services.agent_prompt_guard import (
    SYSTEM_PROMPT,
    build_user_content,
    detect_injection,
    guard_narrative,
)
from app.services.agent_tools import (
    ToolError,
    ToolPermissionError,
    execute_tool,
    validate_store,
)


class AgentSessionNotFound(LookupError):
    """会话不存在或不属于当前用户/组织（404 语义，不泄露他人存在性）。"""


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _as_naive_utc(value: datetime | None) -> datetime | None:
    """DB DateTime 列无时区；统一去掉 tzinfo（以 UTC 存储）。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


class AgentRuntime:
    """NL 查询运行时（会话 + 执行 + 只读工具 + LLM 组织）。"""

    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        llm_client: LLMClient | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self._llm_client = llm_client
        self._clock = clock or _now_utc

    # ------------------------------------------------------------------
    # 会话管理（多轮、租户 + 用户隔离）
    # ------------------------------------------------------------------
    def _session_query(self):
        stmt = select(AgentSession).where(
            AgentSession.organization_id == int(self.context.organization_id)
        )
        if self.context.user_id is not None:
            stmt = stmt.where(AgentSession.user_id == int(self.context.user_id))
        return stmt

    def get_session(self, session_id: int) -> AgentSession:
        obj = self.session.execute(
            self._session_query().where(AgentSession.id == int(session_id))
        ).scalar_one_or_none()
        if obj is None:
            raise AgentSessionNotFound(f"会话不存在：{session_id}")
        return obj

    def create_session(
        self,
        *,
        title: str | None = None,
        store_id: int | None = None,
        time_range: dict | None = None,
    ) -> AgentSession:
        # 店铺归属校验（跨 org -> ToolPermissionError，映射 403）。
        validate_store(self.session, self.context, store_id)
        now = self._now()
        obj = AgentSession(
            organization_id=int(self.context.organization_id),
            user_id=int(self.context.user_id) if self.context.user_id is not None else None,
            title=title,
            current_store_id=int(store_id) if store_id is not None else None,
            time_range=time_range or {"kind": "snapshot", "timezone": "UTC"},
            status="active",
            message_count=0,
            last_activity_at=now,
        )
        self.session.add(obj)
        self.session.commit()
        self.session.refresh(obj)
        return obj

    def list_sessions(self) -> list[dict[str, Any]]:
        stmt = self._session_query().order_by(AgentSession.last_activity_at.desc(), AgentSession.id.desc())
        rows = self.session.execute(stmt).scalars().all()
        return [self._session_view(s) for s in rows]

    def delete_session(self, session_id: int) -> None:
        obj = self.get_session(session_id)
        self.session.delete(obj)
        self.session.commit()

    def get_messages(self, session_id: int) -> list[dict[str, Any]]:
        self.get_session(session_id)  # 归属校验
        rows = self.session.execute(
            select(AgentMessage)
            .where(
                AgentMessage.session_id == int(session_id),
                AgentMessage.organization_id == int(self.context.organization_id),
            )
            .order_by(AgentMessage.id.asc())
        ).scalars().all()
        return [self._message_view(m) for m in rows]

    def list_executions(self, session_id: int) -> list[dict[str, Any]]:
        self.get_session(session_id)
        rows = self.session.execute(
            select(AgentExecution)
            .where(
                AgentExecution.session_id == int(session_id),
                AgentExecution.organization_id == int(self.context.organization_id),
            )
            .order_by(AgentExecution.id.asc())
        ).scalars().all()
        return [self._execution_view(e) for e in rows]

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def handle(self, session_id: int, user_message: str) -> dict[str, Any]:
        session_obj = self.get_session(session_id)
        now = self._now()
        message_text = (user_message or "").strip()
        if not message_text:
            raise ValueError("消息内容不能为空")
        # 输入上限（防 prompt 膨胀 / 成本放大 / 超上下文；API 层亦设 max_length）。
        max_chars = int(getattr(get_settings(), "agent_max_message_chars", 0) or 0)
        if max_chars > 0 and len(message_text) > max_chars:
            raise ValueError(f"消息过长（{len(message_text)} > {max_chars} 字符），请精简后重试")

        intent = classify(message_text)
        injection_hits = detect_injection(message_text)
        if injection_hits:
            emit_alert(
                "prompt_injection_suspected",
                severity="warning",
                organization_id=self.context.organization_id,
                detail={"count": len(injection_hits), "intent": intent.intent},
            )

        # 用户消息先落库（审计）。
        user_msg = AgentMessage(
            organization_id=int(self.context.organization_id),
            session_id=session_obj.id,
            role=AgentMessageRole.USER,
            content=message_text,
            payload=None,
        )
        self.session.add(user_msg)
        self.session.flush()

        # 店铺解析：显式抽取优先，其次沿用会话当前店铺；均需服务端校验归属。
        effective_store: int | None = session_obj.current_store_id
        if intent.store_id is not None:
            try:
                effective_store = validate_store(self.session, self.context, intent.store_id)
            except ToolPermissionError as exc:
                return self._finish(
                    session_obj=session_obj, user_msg=user_msg, intent=intent, now=now,
                    status=AgentExecutionStatus.REJECTED, tool_name=None,
                    params={"store_id": intent.store_id}, answer=str(exc),
                    backend_summary="", data=None, data_source="stats_api",
                    data_as_of=None, is_mock=False,
                    warnings=[f"拒绝越权访问：{exc}"], limitations=["跨组织/不存在店铺的查询被服务端拒绝。"],
                    verified=False, guard={"checked": False}, error_code="forbidden",
                )
        if effective_store is not None:
            session_obj.current_store_id = int(effective_store)

        # 无法识别意图 -> 澄清（不调用工具、不编造）。
        if not intent.tool_name:
            return self._finish(
                session_obj=session_obj, user_msg=user_msg, intent=intent, now=now,
                status=AgentExecutionStatus.SUCCESS, tool_name=None,
                params={"store_id": effective_store},
                answer=intent.clarification or "请补充查询范围。",
                backend_summary="", data=None, data_source="stats_api",
                data_as_of=None, is_mock=False,
                warnings=(
                    [f"检测到疑似 Prompt 注入话术（仅告警，已按数据对待，未执行）：{', '.join(injection_hits)}"]
                    if injection_hits else []
                ),
                limitations=["未识别到可执行意图，未调用任何工具。"],
                verified=True, guard={"checked": False}, error_code=None,
            )

        # 执行只读工具（含店铺归属 + 参数白名单校验）。
        params = {"store_id": effective_store}
        try:
            result = execute_tool(
                intent.tool_name, self.session, self.context, params, llm_client=self._llm_client
            )
        except ToolPermissionError as exc:
            return self._finish(
                session_obj=session_obj, user_msg=user_msg, intent=intent, now=now,
                status=AgentExecutionStatus.REJECTED, tool_name=intent.tool_name,
                params=params, answer=f"该查询被拒绝：{exc}", backend_summary="",
                data=None, data_source="stats_api", data_as_of=None, is_mock=False,
                warnings=[f"拒绝越权访问：{exc}"], limitations=["店铺不属于当前组织，服务端拒绝执行。"],
                verified=False, guard={"checked": False}, error_code="forbidden",
            )
        except ToolError as exc:
            return self._finish(
                session_obj=session_obj, user_msg=user_msg, intent=intent, now=now,
                status=AgentExecutionStatus.FAILED, tool_name=intent.tool_name,
                params=params, answer=f"工具执行失败：{getattr(exc, 'code', 'error')}",
                backend_summary="", data=None, data_source="stats_api", data_as_of=None,
                is_mock=False, warnings=[f"工具执行失败（{getattr(exc, 'code', 'error')}）"],
                limitations=["工具执行失败，未返回数据。"],
                verified=False, guard={"checked": False}, error_code=getattr(exc, "code", "tool_error"),
            )

        data = result.get("data")
        backend_summary = result.get("backend_summary", "")
        data_as_of = result.get("data_as_of")
        tool_is_mock = bool(result.get("is_mock"))
        source = result.get("source", "stats_api")
        warnings: list[str] = list(result.get("warnings") or [])
        limitations: list[str] = list(result.get("limitations") or [])
        if injection_hits:
            warnings.append(
                "检测到疑似 Prompt 注入话术（仅告警，已按数据对待，未执行）：" + ", ".join(injection_hits)
            )
        if data_as_of is None:
            limitations.append("无成功同步记录，数据新鲜度未知（data_as_of=None）。")

        # LLM 组织/解释（只基于后端数据；不可用则返回确定性 backend_summary）。
        organized = self._organize(message_text, data, backend_summary)
        warnings.extend(organized["warnings"])
        limitations.extend(organized["limitations"])
        is_mock = tool_is_mock or organized["is_mock"]
        if is_mock:
            limitations.append("AI 使用 MockProvider / 本地镜像，真实模型与真实平台数据 = NOT VERIFIED。")

        status = AgentExecutionStatus.SUCCESS if organized["llm_used"] else AgentExecutionStatus.DEGRADED
        return self._finish(
            session_obj=session_obj, user_msg=user_msg, intent=intent, now=now,
            status=status, tool_name=intent.tool_name, params=params,
            answer=organized["answer"], backend_summary=backend_summary,
            data=data, data_source=source, data_as_of=data_as_of, is_mock=is_mock,
            warnings=warnings, limitations=limitations,
            verified=organized["verified"], guard=organized["guard"],
            error_code=None, latency_ms=organized["latency_ms"],
            request_id=organized["request_id"],
        )

    # ------------------------------------------------------------------
    # LLM 组织（仅解释/建议）
    # ------------------------------------------------------------------
    def _resolve_client(self) -> tuple[LLMClient | None, list[str]]:
        if self._llm_client is not None:
            return self._llm_client, []
        try:
            from app.ai.registry import get_provider_registry, get_usage_ledger
            from app.core.config import get_settings

            provider = get_provider_registry().get()
            cap = getattr(get_settings(), "llm_max_cost_usd_per_org", None)
            # P2.11-03：若启用组织级成本台账，则注入（Redis 原子配额 + MySQL 持久化台账，request_id 防重复计费）。
            cost_ledger = None
            try:
                from app.ai.cost_ledger import (
                    LLMQuotaBackendError,
                    build_cost_ledger,
                    is_cost_ledger_enabled,
                    is_production_env,
                )

                try:
                    cost_ledger = build_cost_ledger(self.session, autocommit=False)
                except LLMQuotaBackendError as exc:
                    # P2.12-08：生产启用成本台账但配额后端不可用 -> fail-closed，
                    # 绝不静默降级为「无台账」放行未计费 LLM（成本控制不失效）。
                    if is_production_env() and is_cost_ledger_enabled():
                        return None, [
                            f"AI 成本配额后端不可用（{type(exc).__name__}）；"
                            "已按 fail-closed 停用 LLM 叙述，仅返回后端确定性摘要（成本控制不失效）。"
                        ]
                    cost_ledger = None
            except Exception:  # noqa: BLE001 - 台账不可用不阻断 AI 主流程（旧内存台账照常）
                cost_ledger = None
            client = LLMClient(
                provider,
                usage_ledger=get_usage_ledger(),
                organization_id=self.context.organization_id,
                # P2.10-11：按组织累计成本上限（超额即拒绝 LLM 调用，防成本失控）。
                max_cost_usd_per_org=float(cap) if cap is not None else None,
                cost_ledger=cost_ledger,
            )
            return client, []
        except Exception as exc:  # noqa: BLE001 - 任何不可用都降级
            code = getattr(exc, "code", "unavailable")
            return None, [f"AI 不可用（{code}；llm_enabled=false 或无可用 provider）；本回答仅基于后端数据，未使用 LLM 叙述。"]

    def _organize(self, user_message: str, data: Any, backend_summary: str) -> dict[str, Any]:
        empty = {
            "answer": backend_summary or "暂无可用数据。",
            "verified": True,
            "guard": {"checked": False, "reason": "no_llm"},
            "llm_used": False,
            "is_mock": False,
            "warnings": [],
            "limitations": ["未使用 LLM 组织，返回后端确定性摘要（不含编造）；真实模型联调 = NOT VERIFIED。"],
            "latency_ms": 0.0,
            "request_id": None,
        }
        client, warnings = self._resolve_client()
        if client is None:
            empty["warnings"] = warnings
            return empty

        request = ChatCompletionRequest(
            messages=[
                ChatMessage(role=ChatRole.SYSTEM, content=SYSTEM_PROMPT),
                ChatMessage(role=ChatRole.USER, content=build_user_content(user_message, data)),
            ],
            response_format=ResponseFormat.JSON_OBJECT,
            max_tokens=900,
        )
        try:
            response = client.chat(request, organization_id=self.context.organization_id)
        except LLMError as exc:
            code = getattr(exc, "code", "llm_error")
            try:  # P2.11-07：记录 LLM 失败指标（provider 状态/失败率）
                from app.core import metrics as _metrics_mod

                _metrics_mod.record_llm_call(
                    provider=getattr(getattr(client, "provider", None), "name", "unknown"),
                    model=getattr(request, "model", None) or "default",
                    status="failure",
                    error_code=code,
                )
            except Exception:  # noqa: BLE001 - 指标旁路
                pass
            empty["warnings"] = [f"AI 组织不可用（{code}）：已降级为后端确定性摘要，未使用 LLM 叙述。"]
            return empty

        # P2.11-07：记录 LLM 成功调用指标（量/延迟/token/成本/用量来源）。
        try:
            from app.core import metrics as _metrics_mod

            _usage = getattr(response, "usage", None)
            _meta = getattr(response, "meta", None) or {}
            _metrics_mod.record_llm_call(
                provider=getattr(getattr(client, "provider", None), "name", "unknown"),
                model=getattr(response, "model", None) or "unknown",
                status="success",
                latency_ms=float(getattr(response, "latency_ms", 0.0) or 0.0),
                prompt_tokens=int(getattr(_usage, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(_usage, "completion_tokens", 0) or 0),
                cost_usd=float(_meta.get("cost_usd", 0.0) or 0.0),
                usage_source=str(_meta.get("usage_source", "provider") or "provider"),
            )
        except Exception:  # noqa: BLE001 - 指标旁路
            pass

        structured = response.structured
        try:
            parsed = AIInsightPayload.model_validate(structured) if isinstance(structured, dict) else None
        except Exception:  # noqa: BLE001
            parsed = None
        if parsed is None:
            degraded = dict(empty)
            degraded["warnings"] = ["AI 返回非结构化/未通过校验，已忽略其叙述（数据不受影响）。"]
            degraded["latency_ms"] = float(getattr(response, "latency_ms", 0.0) or 0.0)
            return degraded

        narrative = "\n".join(
            p for p in [parsed.summary, *(parsed.key_observations or []), *(parsed.risks or []), *(parsed.recommendations or [])] if p
        )
        verified, bad_numbers, guard = guard_narrative(narrative, data)
        result_warnings: list[str] = []
        result_limitations: list[str] = []
        if not verified:
            # REV-AI-01：未通过后端核对的 LLM 叙述不得作为主答案，降级为后端确定性摘要。
            answer = backend_summary or "暂无可用数据（AI 叙述含未验证数字，已降级为后端摘要）。"
            if not bad_numbers:
                result_warnings.append("AI 叙述未通过后端数据核对，已降级为后端摘要（不采用 LLM 数字）。")
            result_limitations.append("已降级为后端确定性摘要，请以 data 为准。")
        else:
            answer = narrative.strip() or backend_summary or "暂无可用数据。"
        if bad_numbers:
            result_warnings.append(
                "AI 叙述出现无法在后端数据核对的数字，已标记为未验证（疑似编造）：" + ", ".join(bad_numbers)
            )
            result_limitations.append("AI 叙述包含未验证数字，请以 data/backend_summary 为准。")
        provider_type = getattr(getattr(client, "provider", None), "provider_type", "unknown")
        return {
            "answer": answer,
            "verified": verified,
            "guard": guard,
            "llm_used": True,
            "is_mock": provider_type == "mock",
            "warnings": result_warnings,
            "limitations": result_limitations,
            "latency_ms": float(getattr(response, "latency_ms", 0.0) or 0.0),
            "request_id": getattr(response, "request_id", None),
        }

    # ------------------------------------------------------------------
    # 持久化收尾
    # ------------------------------------------------------------------
    def _finish(
        self,
        *,
        session_obj: AgentSession,
        user_msg: AgentMessage,
        intent: IntentResult,
        now: datetime,
        status: AgentExecutionStatus,
        tool_name: str | None,
        params: dict[str, Any],
        answer: str,
        backend_summary: str,
        data: Any,
        data_source: str,
        data_as_of: datetime | None,
        is_mock: bool,
        warnings: list[str],
        limitations: list[str],
        verified: bool,
        guard: dict[str, Any],
        error_code: str | None,
        latency_ms: float = 0.0,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        exec_row = AgentExecution(
            organization_id=int(self.context.organization_id),
            session_id=session_obj.id,
            user_id=int(self.context.user_id) if self.context.user_id is not None else None,
            store_id=params.get("store_id") if params else None,
            intent=intent.intent,
            tool_name=tool_name,
            params={k: v for k, v in (params or {}).items() if k == "store_id"},
            status=status,
            is_mock=1 if is_mock else 0,
            data_as_of=_as_naive_utc(data_as_of),
            warnings=list(warnings),
            limitations=list(limitations),
            result_summary=(backend_summary or answer or "")[:2000],
            error_code=error_code,
            latency_ms=float(latency_ms or 0.0),
            request_id=request_id,
        )
        self.session.add(exec_row)
        self.session.flush()

        assistant_msg = AgentMessage(
            organization_id=int(self.context.organization_id),
            session_id=session_obj.id,
            role=AgentMessageRole.ASSISTANT,
            content=answer,
            payload={
                "intent": intent.intent,
                "tool": tool_name,
                "status": status.value,
                "data_source": data_source,
                "data_as_of": _iso(data_as_of),
                "is_mock": bool(is_mock),
                "verified": bool(verified),
                "guard": guard,
                "warnings": list(warnings),
                "limitations": list(limitations),
                "execution_id": exec_row.id,
            },
        )
        self.session.add(assistant_msg)
        session_obj.message_count = int(session_obj.message_count or 0) + 2
        session_obj.last_activity_at = now
        self.session.commit()
        self.session.refresh(exec_row)
        self.session.refresh(assistant_msg)

        return {
            "session_id": int(session_obj.id),
            "message_id": int(assistant_msg.id),
            "execution_id": int(exec_row.id),
            "intent": intent.intent,
            "tool": tool_name,
            "params": {k: v for k, v in (params or {}).items() if k == "store_id"},
            "status": status.value,
            "answer": answer,
            "backend_summary": backend_summary,
            "verified": bool(verified),
            "guard": guard,
            "data": data,
            "data_source": data_source,
            "data_as_of": _iso(data_as_of),
            "is_mock": bool(is_mock),
            "warnings": list(warnings),
            "limitations": list(limitations),
            "generated_at": now.isoformat(),
        }

    # ------------------------------------------------------------------
    # 视图
    # ------------------------------------------------------------------
    @staticmethod
    def _session_view(s: AgentSession) -> dict[str, Any]:
        return {
            "id": int(s.id),
            "title": s.title,
            "current_store_id": int(s.current_store_id) if s.current_store_id is not None else None,
            "time_range": s.time_range,
            "status": s.status,
            "message_count": int(s.message_count or 0),
            "last_activity_at": _iso(s.last_activity_at),
            "created_at": _iso(s.created_at),
        }

    @staticmethod
    def _message_view(m: AgentMessage) -> dict[str, Any]:
        return {
            "id": int(m.id),
            "role": m.role.value if hasattr(m.role, "value") else str(m.role),
            "content": m.content,
            "payload": m.payload,
            "created_at": _iso(m.created_at),
        }

    @staticmethod
    def _execution_view(e: AgentExecution) -> dict[str, Any]:
        return {
            "id": int(e.id),
            "intent": e.intent,
            "tool": e.tool_name,
            "params": e.params,
            "status": e.status.value if hasattr(e.status, "value") else str(e.status),
            "is_mock": bool(e.is_mock),
            "data_as_of": _iso(e.data_as_of),
            "warnings": e.warnings,
            "limitations": e.limitations,
            "result_summary": e.result_summary,
            "error_code": e.error_code,
            "latency_ms": e.latency_ms,
            "request_id": e.request_id,
            "created_at": _iso(e.created_at),
        }

    def _now(self) -> datetime:
        value = self._clock()
        if isinstance(value, datetime):
            return value
        return _now_utc()


__all__ = ["AgentRuntime", "AgentSessionNotFound"]
