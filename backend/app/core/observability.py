"""P2.11-07 可观测性装配：HTTP 指标中间件 + 请求上下文 + Celery 指标接线。

- ``ObservabilityMiddleware``（纯 ASGI）：
  * 生成/透传 ``X-Request-Id`` 与 ``X-Trace-Id``（缺失则生成），写入日志上下文；
  * 记录 ``http_requests_total``（按方法/路由模板/状态类）与 ``http_request_duration_seconds``；
  * 记录 ``http_requests_in_flight`` 并发量；
  * 始终在响应头回写 request/trace id（报障用；不敏感）。
  使用**路由模板**作为 path 标签以限制基数；未匹配路由记为 ``__unmatched__``。
- ``install_observability(app)``：把中间件挂到 FastAPI 应用，并接线 Celery 任务指标。
  由 ``app.api.exception_handlers.register_exception_handlers(app)`` 在启动期调用（避免改动 main.py）。

真实 Redis/Celery/MySQL 链路 = NOT VERIFIED（本机无中间件）；中间件/信号逻辑由单测覆盖。
"""
from __future__ import annotations

import logging
import time
import uuid

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import metrics as metrics_mod
from app.core.structured_logging import bind_request_context, reset_log_context

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "x-request-id"
TRACE_ID_HEADER = "x-trace-id"


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    if path:
        return str(path)
    return "__unmatched__"


class ObservabilityMiddleware:
    """记录 HTTP 指标 + 注入请求上下文的纯 ASGI 中间件。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        request_id = headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        trace_id = headers.get(TRACE_ID_HEADER) or request_id
        method = str(scope.get("method", "GET")).upper()

        token = bind_request_context(request_id=request_id, trace_id=trace_id)
        status_holder = {"status": 500}
        started = time.perf_counter()
        metrics_mod.http_in_flight_add(1)

        async def _send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = int(message.get("status", 500))
                raw_headers = list(message.get("headers") or [])
                raw_headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                raw_headers.append((TRACE_ID_HEADER.encode(), trace_id.encode()))
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, receive, _send_wrapper)
        except Exception:
            duration = time.perf_counter() - started
            metrics_mod.record_http_request(method, _route_template(scope), 500, duration)
            raise
        else:
            duration = time.perf_counter() - started
            metrics_mod.record_http_request(
                method, _route_template(scope), status_holder["status"], duration
            )
        finally:
            metrics_mod.http_in_flight_add(-1)
            reset_log_context(token)


def install_observability(app) -> None:  # noqa: ANN001 - FastAPI 实例（避免强依赖导入）
    """挂载可观测性中间件并接线 Celery 指标（幂等）。"""
    try:
        app.add_middleware(ObservabilityMiddleware)
    except Exception as exc:  # noqa: BLE001 - 装配失败不阻断启动
        logger.warning("install ObservabilityMiddleware failed: %s", exc)
    try:
        metrics_mod.register_celery_metrics()
    except Exception as exc:  # noqa: BLE001
        logger.warning("register celery metrics failed: %s", exc)
    logger.info("observability installed (http metrics middleware + celery metrics hooks)")


__all__ = ["ObservabilityMiddleware", "install_observability", "REQUEST_ID_HEADER", "TRACE_ID_HEADER"]
