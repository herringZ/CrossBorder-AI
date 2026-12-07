"""结构化日志（真实 HTTP 客户端 / Adapter 调用链）。

目标：一次平台调用产出一条 **JSON 结构化日志**，含 ``request_id`` / ``api_name`` /
``status`` / ``latency_ms`` / ``http_status`` / ``attempt`` 等可观测字段，**绝不含**：

- partner_key / partner_id 以外的密钥；
- access_token / refresh_token / Authorization；
- 订单买家 PII 明文。

日志是**旁路**：任何日志异常都不得影响主流程（异常吞掉，绝不 fail-open 造成调用失败）。
写入目标为 Python 标准库 ``logging``（``app.adapters.platforms.shopee`` logger），
由部署侧决定 handler / 格式（JSON 行），不在库内配置全局 logging。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

_LOGGER_NAME = "app.adapters.platforms.shopee"
#: 结构化日志字段名命中即整值脱敏。
_SENSITIVE_KEY = re.compile(
    r"(token|secret|authorization|api[_-]?key|partner[_-]?key|password|credential|cookie)",
    re.IGNORECASE,
)
#: 文本中形如 key=value 的敏感赋值（保留键名，值置 ***）。
_SENSITIVE_ASSIGN = re.compile(
    r"(access_token|refresh_token|token|secret|partner_key|api_key|authorization)=([^&\s'\"]*)",
    re.IGNORECASE,
)
_REDACTED = "***REDACTED***"

logger = logging.getLogger(_LOGGER_NAME)


def _redact_text(text: str) -> str:
    return _SENSITIVE_ASSIGN.sub(lambda m: f"{m.group(1)}={_REDACTED}", text)


def redact_for_log(value: Any) -> Any:
    """递归脱敏（不修改原对象）。敏感键整值置 ``***REDACTED***``。"""
    if isinstance(value, dict):
        return {
            k: (_REDACTED if _SENSITIVE_KEY.search(str(k)) else redact_for_log(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_for_log(v) for v in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def sanitize_url(url: str) -> str:
    """去掉 URL query 部分（query 含 access_token / sign，禁止入日志）。"""
    if not isinstance(url, str):
        return str(url)
    base = url.split("?", 1)[0]
    return base


def log_event(event: str, *, level: int = logging.INFO, **fields: Any) -> None:
    """输出一条结构化 JSON 日志（内部字段统一脱敏）。

    永不抛异常（日志失败不影响业务）。
    """
    try:
        payload = {k: redact_for_log(v) for k, v in fields.items()}
        payload["event"] = event
        record = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        logger.log(level, record)
    except Exception:  # noqa: BLE001 —— 日志旁路，绝不因日志失败影响调用
        pass


def log_http_call(
    *,
    api_name: str,
    method: str,
    http_status: int | None,
    request_id: str | None,
    latency_ms: float | None,
    outcome: str,
    error_type: str | None = None,
    warning: str | None = None,
) -> None:
    """HTTP 调用结构化日志（不含 URL / query / token）。"""
    log_event(
        "shopee.http_call",
        api_name=api_name,
        method=method,
        http_status=http_status,
        request_id=request_id,
        latency_ms=round(latency_ms, 2) if latency_ms is not None else None,
        outcome=outcome,
        error_type=error_type,
        warning=warning,
    )


__all__ = [
    "logger",
    "redact_for_log",
    "sanitize_url",
    "log_event",
    "log_http_call",
]
