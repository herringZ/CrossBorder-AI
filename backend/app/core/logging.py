"""统一日志配置（P2.11-07 结构化日志）。

- 默认 ``text`` 格式（保持既有行为）；``LOG_FORMAT=json`` 时输出**单行 JSON 结构化日志**
  （含 request_id/trace_id/org/user/store/task_id/provider/model/operation，禁 secret/PII）。
- 所有 handler 挂 ``StructuredContextFilter``（注入上下文）与 ``SecretRedactionFilter``（抹除密钥明文）。
- ``configure_logging`` 幂等；测试可用 ``force=True`` 重新配置。
"""
from __future__ import annotations

import logging
import sys

from app.core.structured_logging import JsonLogFormatter, StructuredContextFilter

_CONFIGURED = False

_TEXT_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def _resolve_format(fmt: str | None) -> str:
    if fmt:
        return str(fmt).strip().lower()
    try:
        from app.core.config import get_settings

        return str(getattr(get_settings(), "log_format", "text") or "text").strip().lower()
    except Exception:  # noqa: BLE001
        return "text"


def configure_logging(
    level: str = "INFO",
    *,
    fmt: str | None = None,
    stream=None,  # noqa: ANN001
    force: bool = False,
) -> None:
    """配置根 logger（幂等）。``fmt`` 取 ``text`` | ``json``（缺省读 settings.log_format）。"""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    resolved_fmt = _resolve_format(fmt)
    handler = logging.StreamHandler(stream or sys.stdout)
    if resolved_fmt == "json":
        service = None
        version = None
        try:
            from app.core.config import get_settings

            settings = get_settings()
            service = getattr(settings, "app_name", None)
            version = getattr(settings, "app_version", None)
        except Exception:  # noqa: BLE001
            pass
        handler.setFormatter(JsonLogFormatter(service=service, version=version))
    else:
        handler.setFormatter(
            logging.Formatter(fmt=_TEXT_FORMAT, datefmt="%Y-%m-%dT%H:%M:%S%z")
        )

    # 上下文注入（结构化字段）+ 密钥明文抹除
    handler.addFilter(StructuredContextFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(str(level).upper())

    from app.core.redaction import install_secret_redaction

    install_secret_redaction(root)

    _CONFIGURED = True
