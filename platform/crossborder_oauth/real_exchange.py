"""真实 Shopee **Token Exchange Adapter**（GetAccesstoken / RefreshAccessToken）。

依据官方文档《Authorization and Authentication》（document id 20，
https://open.shopee.com/developer-guide/20）实现：

- GetAccesstoken：``POST {api_host}/api/v2/auth/token/get``
  - Query（公共参数）：``partner_id``、``timestamp``、``sign``
  - Body：``code`` + ``partner_id`` + （``shop_id`` 或 ``main_account_id``，二者之一）
  - Sign 原文（Public 类）：``partner_id + api_path + timestamp``
  - 返回：``access_token`` / ``refresh_token`` / ``expire_in`` / ``error`` / ``message`` /
    ``request_id``；``main_account_id`` 入参时另返回 ``merchant_id_list`` / ``shop_id_list``。
  - ``code`` 一次性、10 分钟有效（官方：only valid once, expires after 10 minutes）。
- RefreshAccessToken：``POST {api_host}/api/v2/auth/access_token/get``
  - Body：``refresh_token`` + ``partner_id`` + （``shop_id`` 或 ``merchant_id``，需分别刷新）
  - 返回新的 ``access_token`` / ``refresh_token`` / ``expire_in``；refresh_token 30 天有效、只能用一次
    （轮换：必须保存新的 refresh_token）。

安全不变量：
- ``partner_key`` / ``access_token`` / ``refresh_token`` 只在本进程内使用，**不落日志、不进异常消息**。
- 错误仅携带错误码/HTTP 状态/类型名，**绝不回显响应体中的 token**。
- 无真实凭证/未联调 = **NOT VERIFIED**：真实连通性、错误码明细、限流阈值需沙箱/生产凭证验证。

本模块处于平台集成层（platform/**），不修改后端 adapter；POST 传输层自带（现有 ``UrllibTransport``
不支持请求体，且不在本任务范围，故在本模块内实现最小可用 POST 传输并允许注入）。
"""
from __future__ import annotations

import hmac
import hashlib
import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlencode

from .errors import TokenExchangeError


# --- 官方协议常量（来自《Authorization and Authentication》document 20）---
SHOPEE_TOKEN_GET_PATH = "/api/v2/auth/token/get"
SHOPEE_REFRESH_PATH = "/api/v2/auth/access_token/get"
DEFAULT_ACCESS_EXPIRES_IN = 14400       # 4h
DEFAULT_REFRESH_EXPIRES_IN = 2592000    # 30d


class ShopeeTokenExchangeError(TokenExchangeError):
    """真实 Token Exchange 失败（消息不含任何 token/secret）。"""


class ShopeeTokenExchangeConfigError(ShopeeTokenExchangeError):
    """真实适配器配置缺失/非法（fail-closed）。"""


def _sign_public(partner_id: int, partner_key: str, path: str, timestamp: int) -> str:
    """Public 类签名原文：partner_id + api_path + timestamp；HMAC-SHA256 小写十六进制。"""
    base_string = f"{partner_id}{path}{timestamp}"
    return hmac.new(
        partner_key.encode("utf-8"), base_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()


@dataclass
class HttpResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes


@runtime_checkable
class PostTransport(Protocol):
    """支持请求体的最小 HTTP 传输抽象（默认为标准库 urllib）。"""

    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResponse: ...


class UrllibPostTransport:
    """标准库 urllib 实现（支持请求体；不引入第三方依赖）。"""

    def __init__(self, *, verify_tls: bool = True) -> None:
        self._context = None if verify_tls else ssl._create_unverified_context()

    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> HttpResponse:
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self._context is not None:
            kwargs["context"] = self._context
        try:
            with urllib.request.urlopen(req, **kwargs) as resp:  # noqa: S310 - 仅访问官方域名
                status = getattr(resp, "status", None) or resp.getcode()
                raw_headers = {k: v for k, v in (resp.headers.items() if resp.headers else [])}
                return HttpResponse(int(status), raw_headers, resp.read())
        except urllib.error.HTTPError as exc:  # 4xx/5xx 作为响应返回，由上层映射
            raw_headers = {k: v for k, v in (exc.headers.items() if exc.headers else [])}
            return HttpResponse(int(exc.code), raw_headers, exc.read() or b"")
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ShopeeTokenExchangeError(f"网络/超时错误: {type(reason).__name__}") from exc


def _try_parse_json(body: bytes | str | None) -> Any:
    if body is None or body == b"" or body == "":
        return None
    try:
        text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
        return json.loads(text)
    except (ValueError, UnicodeDecodeError):
        return None


class RealShopeeTokenExchanger:
    """真实 Shopee Token Exchange 适配器（实现 ``TokenExchanger`` 协议）。"""

    is_mock = False

    def __init__(
        self,
        *,
        partner_id: int | str,
        partner_key: str,
        api_base_url: str | None = None,
        api_config: Any | None = None,
        transport: PostTransport | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        if partner_key is None or not str(partner_key).strip():
            raise ShopeeTokenExchangeConfigError("缺少 partner_key（fail-closed）")
        try:
            pid = int(partner_id)
        except (TypeError, ValueError) as exc:
            raise ShopeeTokenExchangeConfigError("partner_id 非法（fail-closed）") from exc
        self._partner_id = pid
        self._partner_key = str(partner_key)

        # 基址：显式 api_base_url > api_config.resolved_base_url() > 官方沙箱 SG
        if api_base_url:
            self._base_url = api_base_url.rstrip("/")
            verify_tls = True
        elif api_config is not None:
            self._base_url = api_config.resolved_base_url()
            verify_tls = bool(getattr(api_config, "verify_tls", True))
            if timeout_seconds is None:
                timeout_seconds = getattr(api_config, "timeout_seconds", None)
        else:
            # 延迟导入后端配置（仅读取官方域名表，不修改后端 adapter）
            from app.adapters.platforms.shopee.config import ShopeeApiConfig

            cfg = ShopeeApiConfig()
            self._base_url = cfg.resolved_base_url()
            verify_tls = cfg.verify_tls
            if timeout_seconds is None:
                timeout_seconds = cfg.timeout_seconds

        self._timeout = float(timeout_seconds) if timeout_seconds else 10.0
        self._transport: PostTransport = transport or UrllibPostTransport(verify_tls=verify_tls)

    # --- 防泄漏 repr ---
    def __repr__(self) -> str:
        return f"RealShopeeTokenExchanger(partner_id={self._partner_id}, base_url={self._base_url!r})"

    @property
    def base_url(self) -> str:
        return self._base_url

    # --- 内部 ---
    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        ts = int(time.time())
        signature = _sign_public(self._partner_id, self._partner_key, path, ts)
        query = urlencode({"partner_id": self._partner_id, "timestamp": ts, "sign": signature})
        url = f"{self._base_url}{path}?{query}"
        payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        try:
            resp = self._transport.request("POST", url, headers, payload, self._timeout)
        except ShopeeTokenExchangeError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一转成不含 secret 的兑换错误
            raise ShopeeTokenExchangeError(f"传输失败: {type(exc).__name__}") from exc

        status = getattr(resp, "status_code", None)
        data = _try_parse_json(getattr(resp, "body", b""))
        if status is not None and int(status) >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            suffix = f" ({err})" if err else ""
            raise ShopeeTokenExchangeError(f"Shopee HTTP {status}{suffix}")
        if not isinstance(data, dict):
            raise ShopeeTokenExchangeError("响应不是 JSON 对象")
        error = data.get("error")
        if error:
            # 仅回显错误码，绝不回显 message 中可能存在的敏感内容
            raise ShopeeTokenExchangeError(f"Shopee 返回错误: {error}")
        return data

    @staticmethod
    def _to_pair(
        data: dict[str, Any],
        *,
        fallback_external: str | None = None,
    ) -> "TokenPair":
        from .exchange import TokenPair

        access = data.get("access_token")
        if not access:
            raise ShopeeTokenExchangeError("响应缺少 access_token")
        refresh = data.get("refresh_token") or ""
        try:
            expire_in = int(data.get("expire_in") or DEFAULT_ACCESS_EXPIRES_IN)
        except (TypeError, ValueError):
            expire_in = DEFAULT_ACCESS_EXPIRES_IN

        shop_id = data.get("shop_id")
        merchant_id = data.get("merchant_id")
        external = shop_id
        if external is None:
            mlist = data.get("merchant_id_list")
            if isinstance(mlist, list) and mlist:
                external = mlist[0]
        if external is None:
            external = fallback_external

        return TokenPair(
            access_token=str(access),
            refresh_token=str(refresh),
            access_expires_in=expire_in,
            refresh_expires_in=DEFAULT_REFRESH_EXPIRES_IN,
            external_account_id=str(external) if external is not None else None,
            shop_id=str(shop_id) if shop_id is not None else None,
            merchant_id=str(merchant_id) if merchant_id is not None else None,
        )

    # --- TokenExchanger 协议 ---
    def exchange_code(
        self,
        code: str,
        redirect_uri: str,
        code_verifier: str | None = None,
        *,
        shop_id: int | str | None = None,
        main_account_id: int | str | None = None,
    ) -> "TokenPair":
        """用一次性 code 换 token。需要 ``shop_id`` 或 ``main_account_id`` 之一定位账号。"""
        if not code:
            raise ShopeeTokenExchangeError("缺少 authorization code")
        if shop_id is None and main_account_id is None:
            raise ShopeeTokenExchangeError(
                "真实 token/get 需要 shop_id 或 main_account_id（无法定位账号，fail-closed）"
            )
        body: dict[str, Any] = {"code": code, "partner_id": self._partner_id}
        if main_account_id is not None:
            body["main_account_id"] = int(main_account_id)
            fallback = str(main_account_id)
        else:
            body["shop_id"] = int(shop_id)  # type: ignore[arg-type]
            fallback = str(shop_id)
        data = self._post(SHOPEE_TOKEN_GET_PATH, body)
        return self._to_pair(data, fallback_external=fallback)

    def refresh(
        self,
        refresh_token: str,
        *,
        shop_id: int | str | None = None,
        merchant_id: int | str | None = None,
    ) -> "TokenPair":
        """用 refresh_token 轮换 token。需要 ``shop_id`` 或 ``merchant_id`` 之一（需分别刷新）。"""
        if not refresh_token:
            raise ShopeeTokenExchangeError("缺少 refresh_token")
        if shop_id is None and merchant_id is None:
            raise ShopeeTokenExchangeError(
                "真实 access_token/get 需要 shop_id 或 merchant_id（需分别刷新，fail-closed）"
            )
        body: dict[str, Any] = {"refresh_token": refresh_token, "partner_id": self._partner_id}
        if merchant_id is not None:
            body["merchant_id"] = int(merchant_id)
            fallback = str(merchant_id)
        else:
            body["shop_id"] = int(shop_id)  # type: ignore[arg-type]
            fallback = str(shop_id)
        data = self._post(SHOPEE_REFRESH_PATH, body)
        return self._to_pair(data, fallback_external=fallback)


__all__ = [
    "SHOPEE_TOKEN_GET_PATH",
    "SHOPEE_REFRESH_PATH",
    "ShopeeTokenExchangeError",
    "ShopeeTokenExchangeConfigError",
    "HttpResponse",
    "PostTransport",
    "UrllibPostTransport",
    "RealShopeeTokenExchanger",
]
