"""CrossBorder AI MCP — 用户级身份解析（P2.7-001 / TASK-02M）。

职责（严格限定）：
    把 **每设备凭证** 换成 **短期用户 JWT**，供业务工具以真实用户身份调用后端
    `GET /api/v1/...`。MCP **不决定 org/role**：org 由后端 SEC-1 依据用户 JWT 的
    ``sub`` 实时解析（设备活动组织仅作提示）；MCP 工具**无 org/user_id 参数**。

契约（docs/P2.7_IDENTITY.md §7 / §9 E3）：
    * 设备凭证来自 **每次 tools/call 的 HTTP 请求头** ``Authorization: Bearer <device_credential>``
      （DSH/客户端带；见 §3.1 信任边界）。
    * MCP 用 ``Authorization: Device <device_credential>`` 调后端
      ``POST /api/v1/identity/mcp/token`` 换取 ``{access_token, expires_in, active_org, orgs, device_ref}``。
    * **只把 JWT 用于后端业务调用**；设备凭证 / 用户 JWT **绝不**返回给 Agent、**绝不**写日志/审计/工具输出。
    * 按凭证缓存 JWT，剩余有效期 < 20% 时刷新；刷新失败按失效处理（fail-closed）。
    * 无有效设备凭证 / 凭证无效 / 已撤销 / 已过期 / 被锁定 → 抛 :class:`IdentityError`（fail-closed，
      绝不匿名或回退固定 org）。

安全说明：
    * 缓存键 = ``sha256(device_credential)``，不保存明文凭证（仅在本次请求内持有明文用于换 token）。
    * 本模块**不直连 DB、不含业务逻辑**，只做一次后端身份端点 HTTP 往返（与业务 API 同一后端基址）。
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

import httpx2

#: 默认身份换 token 端点（相对后端基址）。
DEFAULT_TOKEN_PATH = "/api/v1/identity/mcp/token"

#: HTTP 状态码 -> 机器码（后端若返回 ``code`` 字段则优先）。
_STATUS_CODE_MAP: dict[int, str] = {
    400: "invalid_request",
    401: "invalid_device_credential",
    403: "forbidden",
    404: "organization_not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    502: "identity_unavailable",
    503: "identity_unavailable",
    504: "identity_timeout",
}


class IdentityError(Exception):
    """身份解析失败（供工具层映射为结构化错误信封，fail-closed）。"""

    def __init__(self, code: str, message: str = "", *, http_status: int | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.http_status = http_status


@dataclass
class ResolvedIdentity:
    """一次设备凭证换 token 的结果（仅内存使用，不返回 Agent）。"""

    access_token: str
    expires_in: int
    active_org: dict | None = None
    orgs: list[dict] = field(default_factory=list)
    device_ref: str | None = None
    user_ref: str | None = None
    email: str | None = None


def _default_base_url() -> str:
    return os.environ.get("BIZ_API_BASE_URL", "http://127.0.0.1:8001").rstrip("/")


def _default_timeout() -> float:
    raw = os.environ.get("BIZ_IDENTITY_TIMEOUT") or os.environ.get("BIZ_API_TIMEOUT") or "10"
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 10.0


def cache_key(credential: str) -> str:
    """缓存键：sha256(凭证)，避免在内存结构中保存明文凭证。"""
    return hashlib.sha256(credential.encode("utf-8")).hexdigest()


@dataclass
class _CacheEntry:
    identity: ResolvedIdentity
    expires_at: float  # monotonic 到期时刻


class IdentityTokenProvider:
    """设备凭证 -> 用户 JWT 解析器（带进程内缓存 + 提前刷新）。"""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float | None = None,
        *,
        refresh_ratio: float = 0.2,
        time_fn: Callable[[], float] = time.monotonic,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.base_url = (base_url or _default_base_url()).rstrip("/")
        self.timeout = timeout if timeout is not None else _default_timeout()
        self.refresh_ratio = max(0.0, min(0.9, float(refresh_ratio)))
        self._time = time_fn
        self._client_factory = client_factory
        self._cache: dict[str, _CacheEntry] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 缓存
    # ------------------------------------------------------------------
    def _cache_get(self, key: str) -> ResolvedIdentity | None:
        now = self._time()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            ttl = max(1, int(entry.identity.expires_in))
            # 剩余有效期 <= refresh_ratio*ttl 视为临期 -> 重新换 token。
            if entry.expires_at - now <= ttl * self.refresh_ratio:
                return None
            return entry.identity

    def _cache_set(self, key: str, identity: ResolvedIdentity) -> None:
        expires_at = self._time() + max(1, int(identity.expires_in))
        with self._lock:
            self._cache[key] = _CacheEntry(identity=identity, expires_at=expires_at)

    def invalidate(self, credential: str | None = None) -> None:
        """清除某个凭证缓存（凭证无效/撤销后调用），或全部清空。"""
        with self._lock:
            if credential is None:
                self._cache.clear()
            else:
                self._cache.pop(cache_key(credential), None)

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    async def resolve(self, credential: str | None) -> ResolvedIdentity:
        """设备凭证 -> 用户 JWT（缓存命中则复用；否则换 token）。"""
        if not credential or not str(credential).strip():
            raise IdentityError("unauthorized", "缺少设备凭证", http_status=401)
        cred = str(credential).strip()
        key = cache_key(cred)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        identity = await self._exchange(cred)
        self._cache_set(key, identity)
        return identity

    async def _exchange(self, credential: str) -> ResolvedIdentity:
        url = f"{self.base_url}{DEFAULT_TOKEN_PATH}"
        rid = uuid.uuid4().hex
        headers = {
            "Authorization": f"Device {credential}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Request-Id": rid,
            "User-Agent": "crossborder-ai-mcp/0.3",
        }
        try:
            client_cm = (
                self._client_factory()
                if self._client_factory is not None
                else httpx2.AsyncClient(timeout=self.timeout)
            )
            async with client_cm as client:
                resp = await client.post(url, json={}, headers=headers)
        except httpx2.TimeoutException as exc:
            raise IdentityError("identity_timeout", "身份服务超时", http_status=504) from exc
        except httpx2.HTTPError as exc:
            raise IdentityError("identity_unavailable", "身份服务不可达", http_status=502) from exc
        except IdentityError:
            raise
        except Exception as exc:  # noqa: BLE001 - 兜底 fail-closed
            raise IdentityError("identity_unavailable", "身份服务调用失败", http_status=502) from exc

        if resp.status_code >= 400:
            code, message = self._error_from_response(resp)
            raise IdentityError(code, message, http_status=resp.status_code)

        try:
            body = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise IdentityError("identity_invalid_response", "身份服务返回非 JSON", http_status=502) from exc

        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise IdentityError("identity_invalid_response", "身份服务未返回 access_token", http_status=502)
        try:
            expires_in = int(body.get("expires_in") or 900)
        except (TypeError, ValueError):
            expires_in = 900
        user = body.get("user") if isinstance(body.get("user"), dict) else {}
        return ResolvedIdentity(
            access_token=token,
            expires_in=expires_in,
            active_org=body.get("active_org"),
            orgs=body.get("orgs") or [],
            device_ref=body.get("device_ref"),
            user_ref=user.get("user_ref"),
            email=user.get("email"),
        )

    @staticmethod
    def _error_from_response(resp: Any) -> tuple[str, str]:
        """从后端统一错误体 ``{detail, code}`` 提取（不泄露内部细节）。"""
        code: str | None = None
        message = ""
        try:
            body = resp.json()
            if isinstance(body, dict):
                raw_code = body.get("code")
                code = raw_code if isinstance(raw_code, str) and raw_code else None
                detail = body.get("detail") or body.get("message")
                if isinstance(detail, str):
                    message = detail
        except Exception:  # noqa: BLE001
            message = (getattr(resp, "text", "") or "")[:200]
        if not message:
            message = f"身份服务返回 HTTP {getattr(resp, 'status_code', '?')}"
        return code or _STATUS_CODE_MAP.get(getattr(resp, "status_code", 0), "identity_error"), message


# --------------------------------------------------------------------------- #
# 进程级单例（工具调用共享；测试可重置）
# --------------------------------------------------------------------------- #
_provider: IdentityTokenProvider | None = None
_provider_lock = threading.Lock()


def get_identity_provider() -> IdentityTokenProvider:
    global _provider
    with _provider_lock:
        if _provider is None:
            _provider = IdentityTokenProvider()
        return _provider


def set_identity_provider(provider: IdentityTokenProvider | None) -> None:
    """测试/替换用：显式注入 provider（None 后下次重新按 env 构建）。"""
    global _provider
    with _provider_lock:
        _provider = provider


def reset_identity_provider_for_tests() -> None:
    set_identity_provider(None)


# --------------------------------------------------------------------------- #
# 请求头解析
# --------------------------------------------------------------------------- #
def extract_credential_from_headers(headers: Mapping[str, str] | None) -> str | None:
    """从 HTTP 头取设备凭证（``Authorization: Bearer|Device <credential>``）。

    * 大小写不敏感匹配 ``authorization``。
    * scheme 接受 ``bearer``（DSH 客户端）或 ``device``（显式）。
    * 无头/格式非法 -> None（调用方 fail-closed）。
    """
    if not headers:
        return None
    auth: str | None = None
    try:
        items = headers.items()
    except AttributeError:
        return None
    for k, v in items:
        if str(k).lower() == "authorization":
            auth = v
            break
    if not auth:
        return None
    parts = str(auth).split(None, 1)
    if len(parts) != 2:
        return None
    scheme, token = parts[0].lower(), parts[1].strip()
    if scheme not in ("bearer", "device"):
        return None
    return token or None


__all__ = [
    "IdentityError",
    "ResolvedIdentity",
    "IdentityTokenProvider",
    "get_identity_provider",
    "set_identity_provider",
    "reset_identity_provider_for_tests",
    "extract_credential_from_headers",
    "cache_key",
    "DEFAULT_TOKEN_PATH",
]
