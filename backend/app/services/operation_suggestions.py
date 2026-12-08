"""P2.10-07 运营建议 / 待办 Service（只读业务；仅记录决策，不执行任何写）。

能力：

- ``generate_from_analysis``：从某类分析（product/order/inventory）的**确定性规则结论**生成建议；
  按 ``(org, source='analysis', source_ref)`` 幂等去重（同一次分析重复生成不新增重复待办）。
- ``create``：人工录入建议（source='manual'）。
- ``list`` / ``get``：按状态/店铺/优先级筛选（租户隔离）。
- ``decide``：状态机 ``PENDING→ACCEPTED/DISMISSED``、``ACCEPTED→COMPLETED``、``DISMISSED/COMPLETED→PENDING``
  （reopen 纠错）。**只记录处理意向，绝不触发任何平台/数据写入、不进入 Phase 3。**

约束：租户隔离（org 仅服务端）；无 secret/PII；指标引用可追溯（metric_refs）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.service import AnalysisService
from app.models.enums import (
    OperationSuggestionStatus,
    SuggestionPriority,
)
from app.models.operation_suggestion import OperationSuggestion
from app.security.tenant import TenantContext
from app.services.agent_tools import validate_store


class SuggestionNotFound(LookupError):
    pass


class InvalidTransition(ValueError):
    pass


_SEVERITY_TO_PRIORITY = {
    "info": SuggestionPriority.LOW,
    "warning": SuggestionPriority.HIGH,
    "critical": SuggestionPriority.CRITICAL,
}

# 允许的动作 -> {当前状态集合}
_ACTIONS: dict[str, set[OperationSuggestionStatus]] = {
    "accept": {OperationSuggestionStatus.PENDING},
    "dismiss": {OperationSuggestionStatus.PENDING, OperationSuggestionStatus.ACCEPTED},
    "complete": {OperationSuggestionStatus.ACCEPTED},
    "reopen": {OperationSuggestionStatus.DISMISSED, OperationSuggestionStatus.COMPLETED},
}
_ACTION_TARGET = {
    "accept": OperationSuggestionStatus.ACCEPTED,
    "dismiss": OperationSuggestionStatus.DISMISSED,
    "complete": OperationSuggestionStatus.COMPLETED,
    "reopen": OperationSuggestionStatus.PENDING,
}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class OperationSuggestionsService:
    """运营建议 / 待办服务（只读业务）。"""

    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self._clock = clock or _now_utc

    # --- 查询 ---
    def _base_stmt(self):
        return select(OperationSuggestion).where(
            OperationSuggestion.organization_id == int(self.context.organization_id)
        )

    def get(self, suggestion_id: int) -> dict[str, Any]:
        obj = self.session.execute(
            self._base_stmt().where(OperationSuggestion.id == int(suggestion_id))
        ).scalar_one_or_none()
        if obj is None:
            raise SuggestionNotFound(f"建议不存在：{suggestion_id}")
        return self._view(obj)

    def list(
        self,
        *,
        status: str | None = None,
        store_id: int | None = None,
        priority: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        stmt = self._base_stmt()
        if status is not None:
            stmt = stmt.where(OperationSuggestion.status == OperationSuggestionStatus(str(status)))
        if store_id is not None:
            stmt = stmt.where(OperationSuggestion.store_id == int(store_id))
        if priority is not None:
            stmt = stmt.where(OperationSuggestion.priority == SuggestionPriority(str(priority)))
        stmt = stmt.order_by(OperationSuggestion.id.desc()).limit(max(1, min(int(limit), 500)))
        rows = self.session.execute(stmt).scalars().all()
        return [self._view(r) for r in rows]

    # --- 生成 / 录入 ---
    def generate_from_analysis(
        self,
        analysis_type: str,
        store_id: int | None = None,
        *,
        llm_client: Any | None = None,
        only_actionable: bool = True,
    ) -> dict[str, Any]:
        """从分析结论生成建议（幂等）。只提取有 ``recommended_action`` 或高严重度的结论。"""
        validate_store(self.session, self.context, store_id)
        envelope = AnalysisService(self.session, self.context, llm_client=llm_client).analyze(
            analysis_type, store_id
        )
        data_as_of = envelope.get("data_as_of")
        created: list[dict[str, Any]] = []
        skipped = 0
        for f in envelope.get("findings") or []:
            severity = str(f.get("severity") or "info")
            recommended = f.get("recommended_action")
            if only_actionable and not recommended and severity not in ("warning", "critical"):
                continue
            code = str(f.get("code") or "")
            scope = int(store_id) if store_id is not None else "all"
            source_ref = f"{analysis_type}:{code}:{scope}"
            existing = self.session.execute(
                self._base_stmt().where(
                    OperationSuggestion.source == "analysis",
                    OperationSuggestion.source_ref == source_ref,
                )
            ).scalar_one_or_none()
            if existing is not None:
                skipped += 1
                continue
            obj = OperationSuggestion(
                organization_id=int(self.context.organization_id),
                store_id=int(store_id) if store_id is not None else None,
                status=OperationSuggestionStatus.PENDING,
                priority=_SEVERITY_TO_PRIORITY.get(severity, SuggestionPriority.MEDIUM),
                source="analysis",
                source_ref=source_ref,
                analysis_type=analysis_type,
                code=code or None,
                title=str(f.get("title") or code or "运营建议"),
                detail=str(f.get("detail") or ""),
                recommended_action=recommended,
                metric_refs=list(f.get("metric_refs") or []),
                payload={
                    "analysis_version": envelope.get("analysis_version"),
                    "data_as_of": data_as_of,
                    "is_mock": envelope.get("is_mock"),
                    "data_source": envelope.get("data_source"),
                },
            )
            self.session.add(obj)
            created.append(obj)
        self.session.commit()
        for obj in created:
            self.session.refresh(obj)
        return {
            "analysis_type": analysis_type,
            "store_id": int(store_id) if store_id is not None else None,
            "data_as_of": data_as_of,
            "data_source": envelope.get("data_source"),
            "is_mock": envelope.get("is_mock"),
            "created_count": len(created),
            "skipped_count": skipped,
            "items": [self._view(o) for o in created],
        }

    def create(
        self,
        *,
        title: str,
        detail: str = "",
        recommended_action: str | None = None,
        priority: str = "medium",
        store_id: int | None = None,
        metric_refs: list[str] | None = None,
        payload: dict | None = None,
    ) -> dict[str, Any]:
        if not (title or "").strip():
            raise ValueError("建议标题不能为空")
        validate_store(self.session, self.context, store_id)
        obj = OperationSuggestion(
            organization_id=int(self.context.organization_id),
            store_id=int(store_id) if store_id is not None else None,
            status=OperationSuggestionStatus.PENDING,
            priority=SuggestionPriority(str(priority)),
            source="manual",
            source_ref=None,
            title=title.strip(),
            detail=detail or "",
            recommended_action=recommended_action,
            metric_refs=list(metric_refs or []),
            payload=payload,
        )
        self.session.add(obj)
        self.session.commit()
        self.session.refresh(obj)
        return self._view(obj)

    # --- 决策（仅记录，不执行写）---
    def decide(
        self,
        suggestion_id: int,
        action: str,
        *,
        note: str | None = None,
        decided_by_user_id: int | None = None,
    ) -> dict[str, Any]:
        action = str(action or "").strip().lower()
        if action not in _ACTIONS:
            raise InvalidTransition(f"未知动作：{action}（允许 {sorted(_ACTIONS)}）")
        obj = self.session.execute(
            self._base_stmt().where(OperationSuggestion.id == int(suggestion_id))
        ).scalar_one_or_none()
        if obj is None:
            raise SuggestionNotFound(f"建议不存在：{suggestion_id}")
        current = obj.status if isinstance(obj.status, OperationSuggestionStatus) else OperationSuggestionStatus(str(obj.status))
        if current not in _ACTIONS[action]:
            raise InvalidTransition(
                f"非法状态流转：{current.value} --{action}--> {_ACTION_TARGET[action].value}"
            )
        obj.status = _ACTION_TARGET[action]
        obj.decided_by_user_id = (
            int(decided_by_user_id)
            if decided_by_user_id is not None
            else (int(self.context.user_id) if self.context.user_id is not None else None)
        )
        obj.decided_at = self._clock()
        obj.decision_note = note
        self.session.commit()
        self.session.refresh(obj)
        return self._view(obj)

    # --- 视图 ---
    @staticmethod
    def _view(obj: OperationSuggestion) -> dict[str, Any]:
        def _val(v: Any) -> Any:
            return v.value if hasattr(v, "value") else v

        return {
            "id": int(obj.id),
            "store_id": int(obj.store_id) if obj.store_id is not None else None,
            "status": _val(obj.status),
            "priority": _val(obj.priority),
            "source": obj.source,
            "source_ref": obj.source_ref,
            "analysis_type": obj.analysis_type,
            "code": obj.code,
            "title": obj.title,
            "detail": obj.detail,
            "recommended_action": obj.recommended_action,
            "metric_refs": obj.metric_refs or [],
            "payload": obj.payload,
            "decided_by_user_id": obj.decided_by_user_id,
            "decided_at": _iso(obj.decided_at),
            "decision_note": obj.decision_note,
            "created_at": _iso(obj.created_at),
            "updated_at": _iso(obj.updated_at),
        }


__all__ = [
    "OperationSuggestionsService",
    "SuggestionNotFound",
    "InvalidTransition",
]
