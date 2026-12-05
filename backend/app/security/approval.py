"""敏感操作审批框架（仅框架，不实现具体业务）。

用法（业务 Service 方法）：
    class StoreService:
        @requires_approval("store.delete")
        def delete_store(self, store_id: int, *, approval_id: int | None = None):
            ...

- 调用时必须传入 `approval_id`（指向已 approved 的 ApprovalRequest）。
- 缺失/未通过/动作或对象不匹配 -> ApprovalRequiredError（映射 403）。
"""
from __future__ import annotations

import functools

from sqlalchemy.orm import Session

from app.models.approval import ApprovalRequest
from app.models.enums import ApprovalStatus
from app.security.tenant import TenantContext, assert_tenant_access


class ApprovalRequiredError(PermissionError):
    """敏感操作缺少有效审批。"""


class ApprovalGuard:
    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context

    def ensure_approved(
        self,
        approval_id: int,
        *,
        action: str,
        object_id: str | int | None = None,
    ) -> ApprovalRequest:
        req = self.session.get(ApprovalRequest, approval_id)
        if req is None:
            raise ApprovalRequiredError("审批单不存在")
        assert_tenant_access(self.context, req)  # 跨租户 -> TenantAccessError(403)
        if req.action != action:
            raise ApprovalRequiredError(
                f"审批单动作不匹配: 需要 {action}，审批单为 {req.action}"
            )
        if req.status != ApprovalStatus.APPROVED:
            raise ApprovalRequiredError(f"审批未通过，当前状态: {req.status.value}")
        if object_id is not None and req.object_id not in (None, str(object_id)):
            raise ApprovalRequiredError("审批单对象与本次操作不一致")
        return req


def requires_approval(action: str):
    """装饰器：要求被装饰方法所在对象具备 session/context，且传入 approval_id。"""

    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, approval_id: int | None = None, **kwargs):
            if approval_id is None:
                raise ApprovalRequiredError(f"敏感操作 {action} 需要审批单 approval_id")
            session = getattr(self, "session", None)
            context = getattr(self, "context", None)
            if session is None or context is None:
                raise ApprovalRequiredError(
                    "requires_approval 作用对象须具备 session 与 context 属性"
                )
            ApprovalGuard(session, context).ensure_approved(
                approval_id, action=action
            )
            return method(self, *args, **kwargs)

        return wrapper

    return decorator
