"""审计服务：记录重要操作（含脱敏）。

- 所有写入 detail 的内容都会先脱敏：敏感键值替换为 ***REDACTED***，且已配置密钥明文被抹除。
- 不提交事务，由调用方（请求作用域/服务）统一 commit。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.redaction import REDACTED, known_secret_values
from app.models.audit import AuditLog
from app.models.enums import AuditResult

# 敏感字段名匹配（键名命中即整体脱敏）
_SENSITIVE_KEY = re.compile(
    r"(token|secret|password|passwd|authorization|credential|api[_-]?key|cookie|code)",
    re.IGNORECASE,
)


def _sanitize(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        out: dict = {}
        for key, val in value.items():
            if _SENSITIVE_KEY.search(str(key)):
                out[key] = REDACTED
            else:
                out[key] = _sanitize(val, secrets)
        return out
    if isinstance(value, (list, tuple)):
        return [_sanitize(v, secrets) for v in value]
    if isinstance(value, str):
        text = value
        for secret in secrets:
            if secret and secret in text:
                text = text.replace(secret, REDACTED)
        return text
    return value


def sanitize_detail(detail: Any) -> Any:
    """对外暴露的脱敏函数（测试/复用）。"""
    return _sanitize(detail, known_secret_values())


class AuditService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self,
        action: str,
        *,
        organization_id: int | None = None,
        actor_user_id: int | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        result: AuditResult | str = AuditResult.SUCCESS,
        detail: Any = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        trace_id: str | None = None,
    ) -> AuditLog:
        if isinstance(result, str) and not isinstance(result, AuditResult):
            result = AuditResult(result)
        entry = AuditLog(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id is not None else None,
            result=result,
            detail=sanitize_detail(detail),
            ip_address=ip_address,
            user_agent=user_agent,
            trace_id=trace_id,
        )
        self.session.add(entry)
        self.session.flush()
        return entry
