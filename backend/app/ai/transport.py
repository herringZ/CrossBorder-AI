"""P2.10-01 LLM HTTP 传输抽象。

- ``HttpTransport`` 协议：一次 JSON POST 往返；便于单测注入假实现（无网络）。
- ``HttpxTransport`` 默认实现（httpx，已在依赖内），把网络层超时/连接错误映射为
  ``TransportTimeout`` / ``TransportConnectionError``，由 provider 统一分类重试。
- **安全**：传输层不记录请求头/请求体（可能含 API Key / Prompt）；仅在 provider 层记录
  非敏感诊断（provider/model/状态码/延迟）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class TransportError(Exception):
    """底层传输错误基类。"""


class TransportTimeout(TransportError):
    """传输超时。"""


class TransportConnectionError(TransportError):
    """连接失败/网络错误。"""


@dataclass
class HttpTransportResponse:
    """传输层响应（与具体 HTTP 库解耦）。"""

    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""

    def json(self) -> dict[str, Any]:
        """尽力解析 JSON body（失败返回空 dict，由调用方判定结构错误）。"""
        import json

        try:
            data = json.loads(self.body) if self.body else {}
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}


@runtime_checkable
class HttpTransport(Protocol):
    """HTTP 传输协议（仅 JSON POST）。"""

    def post_json(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> HttpTransportResponse:
        ...


class HttpxTransport:
    """基于 httpx 的默认传输实现。"""

    def __init__(self, *, verify_tls: bool = True) -> None:
        self._verify_tls = verify_tls

    def post_json(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> HttpTransportResponse:
        try:
            import httpx
        except Exception as exc:  # noqa: BLE001 - 缺依赖时给出明确错误
            raise TransportConnectionError("httpx 不可用，无法发起 LLM 请求") from exc

        try:
            with httpx.Client(timeout=timeout, verify=self._verify_tls) as client:
                resp = client.post(url, headers=headers, json=payload)
                return HttpTransportResponse(
                    status_code=int(resp.status_code),
                    headers={k: v for k, v in resp.headers.items()},
                    body=resp.text or "",
                )
        except httpx.TimeoutException as exc:
            raise TransportTimeout("LLM 请求超时") from exc
        except httpx.HTTPError as exc:
            raise TransportConnectionError("LLM 请求连接失败") from exc
        except Exception as exc:  # noqa: BLE001 - 保守映射，消息不含底层细节
            raise TransportConnectionError("LLM 请求传输失败") from exc


__all__ = [
    "TransportError",
    "TransportTimeout",
    "TransportConnectionError",
    "HttpTransportResponse",
    "HttpTransport",
    "HttpxTransport",
]
