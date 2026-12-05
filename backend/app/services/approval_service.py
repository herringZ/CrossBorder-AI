"""审批服务：审批单创建与状态流转（pending/approved/rejected/cancelled）。

- 所有读写经 TenantScopedRepository，强制租户隔离。
- 状态流转同时写入 audit_logs。
- 不提交事务，由调用方 commit。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.models.approval import ApprovalRequest
from app.models.enums import ApprovalStatus
from app.repositories.approval import ApprovalRepository
from app.security.tenant import TenantContext
from app.services.audit_service import AuditService, sanitize_detail

_TERMINAL = {
    ApprovalStatus.APPROVED,
    ApprovalStatus.REJECTED,
    ApprovalStatus.CANCELLED,
}


class ApprovalError(RuntimeError):
    """审批流程错误基类。"""


class InvalidApprovalTransition(ApprovalError):
    """非法的状态流转。"""


class ApprovalService:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.repo = ApprovalRepository(session, context)
        self.audit = AuditService(session)

    def create(
        self,
        action: str,
        *,
        object_type: str | None = None,
        object_id: str | None = None,
        payload: dict | None = None,
        requested_by_user_id: int | None = None,
        expires_at: datetime | None = None,
    ) -> ApprovalRequest:
        req = ApprovalRequest(
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id is not None else None,
            payload=sanitize_detail(payload),
            requested_by_user_id=requested_by_user_id or self.context.user_id,
            expires_at=expires_at,
        )
        self.repo.add(req)
        self.session.flush()
        self.audit.record(
            "approval.create",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="approval_request",
            object_id=req.id,
            detail={"action": action, "object_type": object_type, "object_id": object_id},
        )
        return req

    def list_requests(self) -> list[ApprovalRequest]:
        return self.repo.list()

    def get(self, request_id: int) -> ApprovalRequest | None:
        return self.repo.get(request_id)

    def approve(self, request_id: int, *, decided_by_user_id: int | None = None, reason: str | None = None) -> ApprovalRequest:
        return self._transition(request_id, ApprovalStatus.APPROVED, decided_by_user_id, reason)

    def reject(self, request_id: int, *, decided_by_user_id: int | None = None, reason: str | None = None) -> ApprovalRequest:
        return self._transition(request_id, ApprovalStatus.REJECTED, decided_by_user_id, reason)

    def cancel(self, request_id: int, *, decided_by_user_id: int | None = None, reason: str | None = None) -> ApprovalRequest:
        return self._transition(request_id, ApprovalStatus.CANCELLED, decided_by_user_id, reason)

    def _transition(
        self,
        request_id: int,
        new_status: ApprovalStatus,
        decided_by_user_id: int | None,
        reason: str | None,
    ) -> ApprovalRequest:
        req = self.repo.get(request_id)
        if req is None:
            raise LookupError("审批单不存在")
        if req.status in _TERMINAL:
            raise InvalidApprovalTransition(
                f"审批单已处于终态 {req.status.value}，不可变更为 {new_status.value}"
            )
        if req.status != ApprovalStatus.PENDING:
            raise InvalidApprovalTransition(
                f"当前状态 {req.status.value} 不可变更为 {new_status.value}"
            )
        req.status = new_status
        req.decided_by_user_id = decided_by_user_id or self.context.user_id
        req.decided_at = datetime.utcnow()
        req.reason = reason
        self.session.flush()
        self.audit.record(
            f"approval.{new_status.value}",
            organization_id=self.context.organization_id,
            actor_user_id=decided_by_user_id or self.context.user_id,
            object_type="approval_request",
            object_id=req.id,
            detail={"action": req.action, "reason": reason},
        )
        return req
