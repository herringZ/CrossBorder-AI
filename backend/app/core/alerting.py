"""P2.10-11 轻量结构化安全告警（secret-safe）。

设计：
- **只记结构化、非敏感字段**：调用方传入的 ``detail`` 仅允许安全键（provider/org/event 计数等），
  本模块再做一次密钥/PII 术语剔除，**绝不记录 Prompt/响应正文、API Key、Token、买家明文 PII**。
- **不阻断业务**：告警是观测手段；即使告警 handler 异常也不影响主流程（consume）。
- 落地为 ``security.alert`` 日志行（可被日志采集/告警规则匹配）；生产可再挂 SIEM/告警通道。
- 与日志脱敏过滤器协同：即使 detail 意外含已配置密钥明文，``SecretRedactionFilter`` 也会抹除。

典型事件：``llm_budget_exceeded`` / ``llm_auth_error`` / ``llm_rate_limited`` /
``prompt_injection_suspected`` / ``org_cost_threshold`` / ``ai_rate_limited``。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("security.alert")

# detail 中禁止出现的敏感键（含密钥/PII 语义）；命中即替换为 ***REDACTED***。
_FORBIDDEN_DETAIL_KEYS = {
    "api_key", "apikey", "api-key", "authorization", "token", "access_token",
    "refresh_token", "secret", "password", "passwd", "credential", "credentials",
    "private_key", "client_secret",
    "buyer_name", "buyer_phone", "buyer_address", "phone", "email", "address",
    "recipient", "consignee", "prompt", "content", "messages", "response",
}

_ALLOWED_SEVERITIES = {"info", "warning", "error", "critical", "high", "medium", "low"}


def sanitize_detail(detail: Any, *, _depth: int = 0) -> Any:
    """递归剔除敏感键的 dict/list（用于告警 detail 的纵深防御）。"""
    if _depth > 8:
        return "[truncated]"
    if isinstance(detail, dict):
        out: dict[str, Any] = {}
        for key, value in detail.items():
            if str(key).lower() in _FORBIDDEN_DETAIL_KEYS:
                out[key] = "***REDACTED***"
            else:
                out[key] = sanitize_detail(value, _depth=_depth + 1)
        return out
    if isinstance(detail, (list, tuple)):
        return [sanitize_detail(v, _depth=_depth + 1) for v in detail]
    return detail


def emit_alert(
    event: str,
    *,
    severity: str = "warning",
    organization_id: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """发送一条结构化安全告警（非阻断；绝不记录 secret/PII/正文）。"""
    sev = str(severity or "warning").strip().lower()
    if sev not in _ALLOWED_SEVERITIES:
        sev = "warning"
    safe_detail = sanitize_detail(detail or {})
    try:
        logger.warning(
            "security.alert event=%s severity=%s organization_id=%s detail=%s",
            str(event),
            sev,
            "none" if organization_id is None else int(organization_id),
            safe_detail,
        )
    except Exception:  # noqa: BLE001 - 告警失败绝不阻断业务
        pass


__all__ = ["emit_alert", "sanitize_detail"]
