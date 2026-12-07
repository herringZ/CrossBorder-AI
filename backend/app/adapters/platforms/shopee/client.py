"""Shopee 低层客户端抽象 + 错误映射 + 重试（契约 §2.4 / §7）。

``ShopeeClient`` 为抽象接口（Protocol）：``call(api_path, method, params)`` 返回
官方响应包络 ``{error, message, warning, request_id, response}``。
``MockShopeeClient``（mock/client.py）实现它；真实 HTTP 客户端**本批不实现**（NOT VERIFIED）。

``resilient_call`` 统一：
- 错误映射（error 非空 -> 语义异常）；
- 限流 / 上游抖动 -> ``TransientError`` / ``RateLimitError`` 并按退避重试；
- 重试耗尽 -> 抛最后一次异常（fail-closed）。
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from .exceptions import (
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    TransientError,
    UpstreamError,
    ValidationError,
)

# 官方错误码语义映射（明细码 UNVERIFIED -> 仅按已知大类映射；未知归 UpstreamError）。
_AUTH_ERRORS = {"error_auth", "error_param_token", "token_expired", "invalid_access_token"}
_PERMISSION_ERRORS = {"error_permission", "error_api_permission", "api_permission_denied"}
_NOT_FOUND_ERRORS = {"error_not_found", "error_item_not_found", "order_not_found"}
_VALIDATION_ERRORS = {"error_param", "error_param_validate", "invalid_parameter"}
_RATE_LIMIT_ERRORS = {"error_rate_limit", "too_many_requests", "rate_limit"}
_TRANSIENT_ERRORS = {"error_server", "error_internal", "system_busy", "error_timeout"}


@dataclass
class RawResponse:
    """官方响应包络（契约 §7）。"""

    error: str = ""
    message: str = ""
    warning: str | None = None
    request_id: str | None = None
    response: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error


@runtime_checkable
class ShopeeClient(Protocol):
    """低层客户端抽象接口（Mock / 未来真实 HTTP 客户端均实现）。"""

    def call(self, api_path: str, method: str = "GET", params: dict[str, Any] | None = None) -> RawResponse:
        ...


def map_error(resp: RawResponse, *, api_name: str) -> None:
    """把官方 ``error`` 包络映射为语义异常（成功则 no-op）。"""
    if resp.ok:
        return
    code = (resp.error or "").strip()
    low = code.lower()
    msg = resp.message or code
    kw = {"api_name": api_name, "request_id": resp.request_id, "code": code or None}
    if low in _AUTH_ERRORS or "token" in low and "expire" in low:
        raise AuthenticationError(msg, **kw)
    if low in _PERMISSION_ERRORS or "permission" in low:
        raise PermissionDeniedError(msg, **kw)
    if low in _NOT_FOUND_ERRORS or "not_found" in low:
        raise NotFoundError(msg, **kw)
    if low in _RATE_LIMIT_ERRORS or "rate" in low or "too_many" in low:
        raise RateLimitError(msg, **kw)
    if low in _TRANSIENT_ERRORS or "busy" in low or "timeout" in low or "server" in low:
        raise TransientError(msg, **kw)
    if low in _VALIDATION_ERRORS or "param" in low:
        raise ValidationError(msg, **kw)
    raise UpstreamError(msg, **kw)


def map_http_status(
    status_code: int,
    *,
    api_name: str,
    body: dict[str, Any] | None = None,
    request_id: str | None = None,
    retry_after: float | None = None,
) -> None:
    """把 HTTP 状态码映射为语义异常（仅非 2xx 调用；真实 HTTP 客户端使用）。

    - 429 -> ``RateLimitError``（带 ``retry_after``，供退避重试使用）；
    - 5xx -> ``TransientError``（可重试的上游抖动）；
    - 401/403/404/400·422 -> 鉴权/权限/未找到/参数错误（不可重试，fail-closed）；
    - 其它 -> ``UpstreamError``。

    响应体（若可解析为 dict）提供 ``error``/``message``/``request_id`` 时一并带上，
    **绝不包含** token / secret / PII。
    """
    data = body if isinstance(body, dict) else {}
    err = data.get("error")
    msg = data.get("message") or f"HTTP {status_code}"
    rid = request_id or data.get("request_id")
    code = err or None
    kw: dict[str, Any] = {"api_name": api_name, "request_id": rid, "code": code}
    if status_code == 429:
        raise RateLimitError(msg, retry_after=retry_after, **kw)
    if status_code in (500, 502, 503, 504):
        raise TransientError(msg, **kw)
    if status_code == 401:
        raise AuthenticationError(msg, **kw)
    if status_code == 403:
        raise PermissionDeniedError(msg, **kw)
    if status_code == 404:
        raise NotFoundError(msg, **kw)
    if status_code in (400, 422):
        raise ValidationError(msg, **kw)
    raise UpstreamError(msg, **kw)


@dataclass
class RetryPolicy:
    """重试策略（限流/抖动退避）。真实 QPS / retry_after 官方未公布 -> UNVERIFIED。"""

    max_attempts: int = 3
    base_delay: float = 0.05
    max_delay: float = 0.5
    sleep: Callable[[float], None] = field(default=time.sleep)
    #: 抖动比例（0..1，0=确定性指数退避；>0 时在 [delay*(1-jitter), delay] 内取随机）。
    jitter: float = 0.0
    rand: Callable[[], float] = field(default=random.random)

    def delay_for(self, attempt: int, exc: Exception) -> float:
        if isinstance(exc, RateLimitError) and exc.retry_after is not None:
            base = exc.retry_after
        else:
            base = self.base_delay * (2 ** attempt)
        delay = min(base, self.max_delay)
        if self.jitter > 0:
            lo = delay * (1.0 - min(self.jitter, 1.0))
            delay = lo + (delay - lo) * float(self.rand())
        return delay


def resilient_call(
    client: ShopeeClient,
    api_path: str,
    *,
    api_name: str,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    retry: RetryPolicy | None = None,
) -> RawResponse:
    """带错误映射与退避重试的调用。

    - ``RateLimitError`` / ``TransientError`` 会重试，耗尽后抛出。
    - 其它错误立即抛出（fail-closed）。
    """
    policy = retry or RetryPolicy()
    last_exc: Exception | None = None
    for attempt in range(policy.max_attempts):
        try:
            resp = client.call(api_path, method=method, params=params)
            # L1：错误映射放在 try 内 —— 官方「错误包络」(error 非空) 映射出的
            # RateLimitError / TransientError 也进入统一重试；其余错误（鉴权/权限/
            # 参数/未找到等）立即抛出，不重试（fail-closed）。
            map_error(resp, api_name=api_name)
            return resp
        except (RateLimitError, TransientError) as exc:
            last_exc = exc
            if attempt < policy.max_attempts - 1:
                policy.sleep(policy.delay_for(attempt, exc))
                continue
            raise
    # 理论上不可达；保底 fail-closed
    if last_exc is not None:
        raise last_exc
    raise TransientError("重试耗尽", api_name=api_name)
