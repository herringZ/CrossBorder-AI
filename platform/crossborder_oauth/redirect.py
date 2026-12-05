"""回调 redirect_uri 白名单校验（防开放重定向 / 授权码被截获）。"""
from __future__ import annotations

from urllib.parse import urlparse

from .config import OAuthSecurityConfig
from .errors import RedirectUriError

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def normalize_uri(uri: str) -> str:
    """规范化并做基础安全校验；返回规范化后的 URI 字符串。"""
    if not uri or not isinstance(uri, str):
        raise RedirectUriError("redirect_uri 为空")
    parsed = urlparse(uri)
    if not parsed.scheme or not parsed.netloc:
        raise RedirectUriError("redirect_uri 必须是绝对地址（含 scheme 与 host）")
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path or ''}{('?' + parsed.query) if parsed.query else ''}"


def _host_of(uri: str) -> str:
    return (urlparse(uri).hostname or "").lower()


def validate_redirect_uri(uri: str, config: OAuthSecurityConfig) -> str:
    """校验回调地址是否在允许范围内；返回规范化 URI，否则抛 RedirectUriError。

    规则（全部满足）：
    1. 必须是绝对地址；
    2. ``require_https`` 时 scheme 必须为 https（本地回环允许 http）；
    3. host 必须命中 ``allowed_redirect_hosts``，或完整 URI 命中 ``allowed_redirect_uris``；
    4. 若白名单为空 -> 视为未配置，拒绝（fail-closed，避免开放重定向）。
    """
    parsed = urlparse(uri)
    if not parsed.scheme or not parsed.netloc:
        raise RedirectUriError("redirect_uri 必须是绝对地址（含 scheme 与 host）")

    scheme = parsed.scheme.lower()
    host = _host_of(uri)

    if config.require_https and scheme != "https" and host not in _LOOPBACK_HOSTS:
        raise RedirectUriError(f"回调地址必须使用 https：{scheme}")

    normalized = normalize_uri(uri)

    if not config.allowed_redirect_uris and not config.allowed_redirect_hosts:
        raise RedirectUriError("未配置回调白名单（fail-closed）")

    if normalized in config.allowed_redirect_uris:
        return normalized
    if host and host in tuple(h.lower() for h in config.allowed_redirect_hosts):
        return normalized

    raise RedirectUriError(f"回调地址不在白名单：{normalized}")


def assert_redirect_matches(callback_uri: str, stored_uri: str) -> None:
    """回调实际携带的 redirect_uri 必须与发起授权时绑定的一致（防调包）。"""
    if normalize_uri(callback_uri) != normalize_uri(stored_uri):
        raise RedirectUriError("回调 redirect_uri 与授权时绑定的不一致")
