"""P2.11-07 结构化日志（request_id/trace_id/org/user/store/task_id/provider/model/operation）。

目标：一条日志 = 一行 JSON，携带**请求/任务/LLM 上下文**与业务字段；**绝不含**
secret / token / 密码 / API Key / PII 明文 / Prompt-响应正文。

设计：
- **contextvars** 保存请求/任务上下文；ASGI 中间件在请求入口 ``bind_request_context``，
  Celery 任务在 ``bind_task_context``，LLM 调用点可 ``bind_llm_context``。下游任意
  ``logging`` 调用经 ``StructuredContextFilter`` 自动带上这些字段。
- ``JsonLogFormatter`` 输出稳定 JSON（ts/level/logger/event/message + 上下文字段 + 安全 fields）。
- ``log_event(event, **fields)`` 输出结构化事件；fields 经 ``sanitize_detail`` 纵深脱敏。
- **旁路**：任何日志失败都被吞掉，绝不影响业务。

安全：``sanitize_detail``（复用 ``app.core.alerting``）会剔除 api_key/token/密码/PII/prompt 等键；
已配置密钥明文另由 ``SecretRedactionFilter`` 兜底抹除。
"""
from __future__ import annotations

import json
import logging
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Any

from app.core.alerting import sanitize_detail

#: 上下文允许携带的字段白名单（严禁 secret/PII）。
CONTEXT_FIELDS: tuple[str, ...] = (
    "request_id",
    "trace_id",
    "org_id",
    "user_id",
    "store_id",
    "task_id",
    "provider",
    "model",
    "operation",
)

_DEFAULT_LOGGER = "app"


class _LogContext:
    __slots__ = (*CONTEXT_FIELDS,)

    def __init__(self) -> None:
        for name in CONTEXT_FIELDS:
            setattr(self, name, None)

    def as_dict(self) -> dict[str, Any]:
        return {
            name: getattr(self, name)
            for name in CONTEXT_FIELDS
            if getattr(self, name) is not None
        }


_current_context: ContextVar[_LogContext | None] = ContextVar("log_context", default=None)


def get_log_context() -> dict[str, Any]:
    ctx = _current_context.get()
    return ctx.as_dict() if ctx is not None else {}


def bind_log_context(**fields: Any) -> Token:
    """绑定/合并当前日志上下文，返回用于重置的 token。仅接受白名单字段。"""
    ctx = _current_context.get()
    new_ctx = _LogContext()
    if ctx is not None:
        for name in CONTEXT_FIELDS:
            setattr(new_ctx, name, getattr(ctx, name))
    for name, value in fields.items():
        if name in CONTEXT_FIELDS and value is not None:
            setattr(new_ctx, name, value)
    return _current_context.set(new_ctx)


def reset_log_context(token: Token) -> None:
    try:
        _current_context.reset(token)
    except (ValueError, RuntimeError):
        # token 跨上下文/已重置时忽略（防御）
        pass


def clear_log_context() -> None:
    _current_context.set(None)


def bind_request_context(*, request_id: str, trace_id: str | None = None, **extra: Any) -> Token:
    return bind_log_context(request_id=request_id, trace_id=trace_id or request_id, **extra)


def bind_task_context(*, task_id: str, **extra: Any) -> Token:
    return bind_log_context(task_id=task_id, **extra)


def bind_llm_context(*, provider: str, model: str | None = None, operation: str | None = None) -> Token:
    return bind_log_context(provider=provider, model=model, operation=operation)


class StructuredContextFilter(logging.Filter):
    """把当前日志上下文挂到 LogRecord 的 ``cb_context`` 属性（供 Formatter 读取）。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            record.cb_context = get_log_context()
        except Exception:  # noqa: BLE001
            record.cb_context = {}
        return True


class JsonLogFormatter(logging.Formatter):
    """输出单行 JSON 的结构化日志格式化器。"""

    def __init__(self, *, service: str | None = None, version: str | None = None) -> None:
        super().__init__()
        self.service = service
        self.version = version

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        try:
            payload: dict[str, Any] = {
                "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "event": getattr(record, "event", None) or record.getMessage(),
            }
            if self.service:
                payload["service"] = self.service
            if self.version:
                payload["version"] = self.version
            # 上下文字段（request_id/trace_id/org/... ）
            payload.update(getattr(record, "cb_context", None) or {})
            # 结构化 fields（已脱敏）
            fields = getattr(record, "structured_fields", None)
            if isinstance(fields, dict):
                for key, value in fields.items():
                    if key not in payload:
                        payload[key] = value
            if record.exc_info:
                payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            return json.dumps(payload, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001 - 格式化失败退化为纯文本
            try:
                return json.dumps(
                    {
                        "ts": datetime.now(tz=timezone.utc).isoformat(),
                        "level": record.levelname,
                        "logger": record.name,
                        "event": record.getMessage(),
                    },
                    ensure_ascii=False,
                    default=str,
                )
            except Exception:  # noqa: BLE001
                return "{\"level\":\"ERROR\",\"event\":\"log_format_failed\"}"


def log_event(
    event: str,
    *,
    level: int = logging.INFO,
    logger: logging.Logger | None = None,
    **fields: Any,
) -> None:
    """输出一条结构化日志事件（fields 纵深脱敏；绝不抛异常）。"""
    try:
        lg = logger or logging.getLogger(_DEFAULT_LOGGER)
        lg.log(
            level,
            event,
            extra={"event": str(event), "structured_fields": sanitize_detail(fields)},
        )
    except Exception:  # noqa: BLE001 - 日志旁路
        pass


__all__ = [
    "CONTEXT_FIELDS",
    "StructuredContextFilter",
    "JsonLogFormatter",
    "get_log_context",
    "bind_log_context",
    "reset_log_context",
    "clear_log_context",
    "bind_request_context",
    "bind_task_context",
    "bind_llm_context",
    "log_event",
]
