"""真实 HTTP 客户端实现（Shopee Open API v2，Shop API 只读子集）。

设计要点：

- 实现 ``ShopeeClient`` 协议 ``call(api_path, method, params) -> RawResponse``，
  可直接注入既有 ``BaseShopeeAdapter``（**不修改既有接口契约**）。
- **传输层可替换**：``Transport`` 协议 + 默认 ``UrllibTransport``（标准库 urllib，
  **不引入第三方依赖**）。测试可注入 ``FakeTransport``，无需网络/凭证即可覆盖。
- 职责边界：**一次 HTTP 往返**（构造 URL / 头 / 超时 / 解析 / 结构校验 / 状态码映射）。
  **重试与退避**由 ``client.resilient_call`` 统一负责：429/5xx 在本层抛
  ``RateLimitError``/``TransientError``，被统一重试策略捕获（含 ``retry_after``）。
- 安全：日志只记 ``api_name`` / ``request_id`` / 状态 / 延迟；**绝不记录** URL query /
  ``access_token`` / ``sign`` / ``partner_key`` / PII。

真实环境 = **NOT VERIFIED**：无真实凭证/未联调；本客户端已按官方文档实现，但真实
连通性、费率、错误码明细需砂箱/生产凭证验证。
"""
from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from .client import RawResponse, map_http_status
from .config import ShopeeApiConfig
from .exceptions import SchemaValidationError, TransientError, UpstreamError
from .observability import log_http_call
from .schema import validate_envelope, validate_response_schema


class NetworkTransportError(Exception):
    """底层网络/超时错误（Transport 抛出；HttpShopeeClient 映射为 ``TransientError``）。"""


@dataclass
class TransportResponse:
    """传输层响应（与具体 HTTP 库解耦）。"""

    status_code: int
    headers: dict[str, str]
    body: bytes


@runtime_checkable
class Transport(Protocol):
    """HTTP 传输抽象（默认为 urllib；测试可注入假实现）。"""

    def request(
        self, method: str, url: str, headers: dict[str, str], timeout: float
    ) -> TransportResponse:
        ...


class UrllibTransport:
    """基于标准库 urllib 的默认传输实现（不引入第三方依赖）。"""

    def __init__(self, *, verify_tls: bool = True) -> None:
        self._verify_tls = verify_tls
        self._context = None if verify_tls else ssl._create_unverified_context()

    def request(
        self, method: str, url: str, headers: dict[str, str], timeout: float
    ) -> TransportResponse:
        req = urllib.request.Request(url, method=method, headers=headers)
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self._context is not None:
            kwargs["context"] = self._context
        try:
            with urllib.request.urlopen(req, **kwargs) as resp:  # noqa: S310 - 仅访问官方域名
                status = getattr(resp, "status", None) or resp.getcode()
                raw_headers = {k: v for k, v in (resp.headers.items() if resp.headers else [])}
                return TransportResponse(status_code=int(status), headers=raw_headers, body=resp.read())
        except urllib.error.HTTPError as exc:  # 4xx/5xx：作为响应返回（由上层映射）
            raw_headers = {k: v for k, v in (exc.headers.items() if exc.headers else [])}
            body = exc.read() or b""
            return TransportResponse(status_code=int(exc.code), headers=raw_headers, body=body)
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise NetworkTransportError(str(reason)) from exc


def _parse_retry_after(value: Any) -> float | None:
    """解析 ``Retry-After`` 头（秒数）。HTTP-date 形式不解析（返回 None）。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _try_parse_json(body: bytes | str | None) -> Any:
    if body is None or body == b"" or body == "":
        return None
    try:
        text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
        return json.loads(text)
    except (ValueError, UnicodeDecodeError):
        return None


class HttpShopeeClient:
    """真实 Shopee HTTP 客户端（实现 ``ShopeeClient`` 协议）。

    - ``config``：域名/版本/超时等（默认沙箱、安全默认）。
    - ``transport``：可替换传输层（默认 urllib）。
    - ``extra_headers``：附加请求头（如平台特定追踪头；**不得放开敏感信息**）。
    """

    def __init__(
        self,
        *,
        config: ShopeeApiConfig | None = None,
        transport: Transport | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.config = config or ShopeeApiConfig()
        self.transport: Transport = transport or UrllibTransport(verify_tls=self.config.verify_tls)
        self._extra_headers = dict(extra_headers or {})

    # --- URL / 头 ---
    def build_url(self, api_path: str, params: dict[str, Any] | None = None) -> str:
        base = self.config.resolved_base_url()
        path = api_path if api_path.startswith("/") else "/" + api_path
        query = self._build_query(params)
        return f"{base}{path}?{query}" if query else f"{base}{path}"

    @staticmethod
    def _build_query(params: dict[str, Any] | None) -> str:
        if not params:
            return ""
        # Adapter 传入的 ``_query`` 为已签名 urlencoded 串（含 access_token/sign）；
        # 真实请求直接使用，勿重复拼装未签名参数。
        query = params.get("_query")
        if isinstance(query, str) and query:
            return query
        pairs = [(k, v) for k, v in params.items() if not str(k).startswith("_")]
        return urllib.parse.urlencode(pairs, doseq=True) if pairs else ""

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "User-Agent": self.config.user_agent}
        headers.update(self._extra_headers)
        return headers

    # --- ShopeeClient 接口 ---
    def call(
        self, api_path: str, method: str = "GET", params: dict[str, Any] | None = None
    ) -> RawResponse:
        method = (method or "GET").upper()
        url = self.build_url(api_path, params)
        headers = self._headers()
        start = time.monotonic()
        try:
            tr = self.transport.request(method, url, headers, self.config.timeout_seconds)
        except NetworkTransportError as exc:
            latency_ms = (time.monotonic() - start) * 1000
            log_http_call(
                api_name=api_path, method=method, http_status=None, request_id=None,
                latency_ms=latency_ms, outcome="transport_error", error_type="network",
            )
            raise TransientError("网络/超时错误", api_name=api_path) from exc

        latency_ms = (time.monotonic() - start) * 1000
        headers_lower = {str(k).lower(): v for k, v in (tr.headers or {}).items()}
        header_request_id = headers_lower.get("x-request-id") or headers_lower.get("request-id")
        body_obj = _try_parse_json(tr.body)
        body_dict = body_obj if isinstance(body_obj, dict) else None
        rid = header_request_id or (body_dict.get("request_id") if body_dict else None)

        # 1) HTTP 错误状态 -> 语义异常（429/5xx 可被 resilient_call 重试）
        if tr.status_code >= 400:
            retry_after = _parse_retry_after(headers_lower.get("retry-after"))
            err_code = (body_dict or {}).get("error") or None
            log_http_call(
                api_name=api_path, method=method, http_status=tr.status_code,
                request_id=rid, latency_ms=latency_ms, outcome="http_error",
                error_type=err_code or f"http_{tr.status_code}",
            )
            map_http_status(
                tr.status_code, api_name=api_path, body=body_dict,
                request_id=rid, retry_after=retry_after,
            )
            # map_http_status 对 >=400 一定抛出；此处防御性兜底。
            raise UpstreamError(f"HTTP {tr.status_code}", api_name=api_path, request_id=rid)

        # 2) 2xx：必须是可解析 JSON 对象并符合包络/字段结构
        if body_obj is None:
            log_http_call(
                api_name=api_path, method=method, http_status=tr.status_code,
                request_id=rid, latency_ms=latency_ms, outcome="schema_error",
                error_type="invalid_json",
            )
            raise SchemaValidationError("响应体非 JSON", api_name=api_path, request_id=rid)
        try:
            envelope = validate_envelope(body_obj, api_name=api_path, default_request_id=rid)
            validate_response_schema(api_path, envelope["response"], api_name=api_path)
        except SchemaValidationError as exc:
            log_http_call(
                api_name=api_path, method=method, http_status=tr.status_code,
                request_id=rid, latency_ms=latency_ms, outcome="schema_error",
                error_type="schema",
            )
            raise exc

        resp = RawResponse(
            error=envelope["error"],
            message=envelope["message"],
            warning=envelope["warning"],
            request_id=envelope["request_id"],
            response=envelope["response"],
        )
        log_http_call(
            api_name=api_path, method=method, http_status=tr.status_code,
            request_id=resp.request_id, latency_ms=latency_ms,
            outcome=("ok" if resp.ok else "envelope_error"), warning=resp.warning,
        )
        return resp


def build_http_client(
    config: ShopeeApiConfig | None = None,
    *,
    transport: Transport | None = None,
    extra_headers: dict[str, str] | None = None,
) -> HttpShopeeClient:
    """构造真实 HTTP 客户端（便于依赖注入/测试替换 transport）。"""
    return HttpShopeeClient(config=config, transport=transport, extra_headers=extra_headers)


__all__ = [
    "NetworkTransportError",
    "Transport",
    "TransportResponse",
    "UrllibTransport",
    "HttpShopeeClient",
    "build_http_client",
]
