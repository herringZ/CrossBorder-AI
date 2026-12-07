"""凭证管理服务（P2.8-02）— 创建/更新/加密保存/测试连接/授权状态/失效提醒。

设计原则（契约 P2.8-02）：

- **复用既有能力，不重写**：加密落库复用 ``PlatformCredentialService``（底层
  ``EncryptedString`` / ``app.core.crypto``）；店铺授权状态复用既有模型/仓储；
  低层客户端经 ``ShopeeClientFactory`` 构造（Mock/Live 严格隔离）。
- **Secret 只写不可回读**：``upsert_credentials`` 接收明文 token 写入加密列，但
  **任何返回值/DTO 都不含明文**（仅状态 / 到期时间 / 掩码）。
- **凭证仅经 ``CredentialProvider``**：测试连接通过 ``ShopeeCredentialProvider`` 在
  服务端内部解引用 token 用于签名；明文 token 不出本进程、不进日志/响应。
- **只读探测**：测试连接仅调用 ``v2.shop.get_shop_info``（只读）。
- **保留诊断信息**：测试连接结果包含 ``request_id`` / 耗时 / HTTP 状态码 /
  平台错误码 / 限流 / ``Retry-After`` / Token 刷新状态（均为非敏感）。

真实 Shopee 联调 = **NOT VERIFIED**（无凭证/无网络证据）。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.auth import ShopeeCredentialProvider, make_access_token_ref
from app.adapters.platforms.shopee.client import resilient_call
from app.adapters.platforms.shopee.exceptions import (
    AuthenticationError,
    RateLimitError,
    ShopeeAdapterError,
)
from app.adapters.platforms.shopee.factory import (
    ShopeeClientMode,
    build_shopee_client,
    resolve_shopee_client_mode,
)
from app.adapters.platforms.shopee.http_client import HttpShopeeClient
from app.adapters.platforms.shopee.signer import SHOP, build_signed_query
from app.adapters.platforms.shopee.token_manager import TokenManager
from app.models.enums import AccountStatus, AccountType, Platform
from app.models.platform import PlatformAccount
from app.models.store import Store
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext
from app.services.audit_service import AuditService
from app.services.platform_app_credentials import PlatformAppCredentialService
from app.services.platform_credential_service import PlatformCredentialService
from app.services.store_authorization_service import StoreNotFoundError

#: 官方店铺信息接口（只读；用于测试连接）。
_PATH_SHOP_INFO = "/api/v2/shop/get_shop_info"

#: 默认「临期」提醒窗口（秒）：24h。
DEFAULT_EXPIRY_WINDOW_SECONDS = 24 * 3600

#: access token 默认有效期（秒，Shopee 约 4h）；refresh token 默认（秒，约 30 天）。
_DEFAULT_ACCESS_TTL = 14400
_DEFAULT_REFRESH_TTL = 2592000


class CredentialManagementError(Exception):
    """凭证管理领域错误（消息不含明文 Secret）。"""


def _value(v: Any) -> str:
    return v.value if hasattr(v, "value") else str(v)


def _mask(value: str | None) -> str:
    if not value:
        return "***"
    return "***" + value[-4:] if len(value) > 4 else "***"


class _StatusRecordingTransport:
    """包装 Transport，记录最后一次 HTTP 状态码（供测试连接诊断；不改变传输行为）。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.last_status_code: int | None = None

    def request(self, method: str, url: str, headers: dict[str, str], timeout: float) -> Any:
        resp = self._inner.request(method, url, headers, timeout)
        self.last_status_code = getattr(resp, "status_code", None)
        return resp


class CredentialManagementService:
    """店铺凭证管理（创建/更新/状态/失效提醒/测试连接）。"""

    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context
        self.store_repo = StoreRepository(session, context)
        self.cred = PlatformCredentialService(session, context)
        self.app_cred = PlatformAppCredentialService()
        self.audit = AuditService(session)

    # --- 内部 ---
    def _store(self, store_id: int) -> Store:
        store = self.store_repo.get(store_id)  # 跨租户 -> TenantAccessError（403）
        if store is None:
            raise StoreNotFoundError("店铺不存在")
        return store

    def _account(self, store: Store, *, create: bool) -> PlatformAccount | None:
        account = (
            self.session.execute(
                select(PlatformAccount)
                .where(
                    PlatformAccount.organization_id == self.context.organization_id,
                    PlatformAccount.store_id == store.id,
                    PlatformAccount.platform == Platform.SHOPEE,
                )
                .order_by(PlatformAccount.id)
            )
            .scalars()
            .first()
        )
        if account is None and create:
            account = PlatformAccount(
                organization_id=self.context.organization_id,
                store_id=store.id,
                platform=Platform.SHOPEE,
                account_type=AccountType.SHOP,
                external_account_id=store.external_store_id,
                status=AccountStatus.CONNECTED,
            )
            self.session.add(account)
            self.session.flush()
        return account

    def _safe_credential_view(self, account: PlatformAccount | None, store: Store) -> dict[str, Any]:
        """安全视图：仅状态/到期/掩码，绝不含明文。"""
        if account is None:
            return {
                "store_id": store.id,
                "store_status": _value(store.status),
                "present": False,
                "has_access_token": False,
                "has_refresh_token": False,
                "credentials": [],
            }
        summary = self.cred.safe_summary(account.id)
        summary.pop("account_id", None)  # 不暴露内部平台账号主键
        summary["store_id"] = store.id
        summary["store_status"] = _value(store.status)
        summary["present"] = bool(summary.get("credentials"))
        return summary

    # --- 对外：创建 / 更新（写）---
    def upsert_credentials(
        self,
        store_id: int,
        *,
        access_token: str,
        refresh_token: str | None = None,
        access_expires_in: int = _DEFAULT_ACCESS_TTL,
        refresh_expires_in: int = _DEFAULT_REFRESH_TTL,
        scopes: str | None = None,
    ) -> dict[str, Any]:
        """加密保存/轮换店铺 token（写）。返回**掩码安全视图**（无明文）。"""
        if not access_token or not str(access_token).strip():
            raise CredentialManagementError("access_token 不能为空")
        store = self._store(store_id)
        account = self._account(store, create=True)
        assert account is not None  # create=True 保证非空
        self.cred.save_tokens(
            account.id,
            access_token=access_token,
            refresh_token=refresh_token,
            access_expires_in=access_expires_in,
            refresh_expires_in=refresh_expires_in,
            scopes=scopes,
        )
        # 审计：只记录「是否存在」等非敏感元数据，绝不写入 token 明文。
        self.audit.record(
            "credential.upsert",
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            object_type="store",
            object_id=store_id,
            detail={
                "has_access_token": True,
                "has_refresh_token": refresh_token is not None,
                "access_expires_in": access_expires_in,
                "scopes": scopes,
            },
        )
        self.session.flush()
        view = self._safe_credential_view(account, store)
        view["updated"] = True
        return view

    # --- 对外：授权状态（读）---
    def get_credential_status(self, store_id: int) -> dict[str, Any]:
        store = self._store(store_id)
        account = self._account(store, create=False)
        return self._safe_credential_view(account, store)

    # --- 对外：失效提醒（读）---
    def get_expiry_status(
        self, store_id: int, *, within_seconds: int = DEFAULT_EXPIRY_WINDOW_SECONDS
    ) -> dict[str, Any]:
        """凭证失效提醒：列出已过期 / 即将过期（窗口内）/ 是否应刷新。"""
        within_seconds = int(within_seconds)
        if within_seconds < 0:
            within_seconds = DEFAULT_EXPIRY_WINDOW_SECONDS
        store = self._store(store_id)
        account = self._account(store, create=False)
        if account is None:
            return {
                "store_id": store_id,
                "threshold_seconds": within_seconds,
                "has_expiring": False,
                "should_refresh": False,
                "refresh_reason": "missing_refresh_token",
                "credentials": [],
            }
        now = datetime.utcnow()
        threshold = now + timedelta(seconds=within_seconds)
        views = self.cred.get_status(account.id, now=now)
        items: list[dict[str, Any]] = []
        has_expiring = False
        for view in views:
            item = view.as_dict()
            exp = view.expires_at
            expired = view.status == AccountStatus.EXPIRED.value
            expiring_soon = bool(exp is not None and exp <= threshold and not expired)
            item["expired"] = expired
            item["expiring_soon"] = expiring_soon
            item["expires_within_seconds"] = (
                int((exp - now).total_seconds()) if exp is not None else None
            )
            if expired or expiring_soon:
                has_expiring = True
            items.append(item)
        pre = self.cred.refresh_precheck(account.id, now=now)
        return {
            "store_id": store_id,
            "threshold_seconds": within_seconds,
            "has_expiring": bool(has_expiring or pre.get("should_refresh")),
            "should_refresh": bool(pre.get("should_refresh")),
            "refresh_reason": pre.get("reason"),
            "credentials": items,
        }

    # --- 对外：测试连接（只读探测）---
    def _signed_shop_info_params(
        self, store: Store, provider: ShopeeCredentialProvider, token_ref: Any
    ) -> dict[str, Any]:
        app = provider.app_credentials()
        token = provider.resolve_access_token(token_ref)
        try:
            shop_id = int(str(store.external_store_id))
        except (TypeError, ValueError) as exc:
            raise CredentialManagementError("店铺外部 ID 非法（无法定位平台店铺）") from exc
        query = build_signed_query(
            SHOP,
            partner_id=app.partner_id,
            partner_key=app.partner_key,
            path=_PATH_SHOP_INFO,
            access_token=token.access_token,
            shop_id=shop_id,
            extra={},
        )
        return {"_query": query}

    @staticmethod
    def _fill_error(result: dict[str, Any], exc: ShopeeAdapterError) -> None:
        result["error_code"] = exc.code
        result["platform_error_code"] = exc.code
        result["request_id"] = exc.request_id
        if isinstance(exc, RateLimitError):
            result["rate_limited"] = True
            result["retry_after"] = exc.retry_after

    def test_connection(self, store_id: int) -> dict[str, Any]:
        """只读探测店铺连通性（``shop.get_shop_info``）；返回非敏感诊断信息。

        - Mock 模式：直接经 Mock 客户端返回 ``ok``（不触发真实网络/凭证）。
        - Live 模式：经 ``CredentialProvider`` 解引用 token 签名后调用；401 时尝试
          刷新一次并重试（真实刷新 NOT VERIFIED -> 通常不成功，如实返回）。
        """
        store = self._store(store_id)
        account = self._account(store, create=False)
        if account is None:
            raise CredentialManagementError("店铺未绑定平台账号，请先保存凭证后测试连接")

        mode = resolve_shopee_client_mode()
        client = build_shopee_client()  # Live 配置缺失会抛 ShopeeLiveConfigError（fail-closed）

        recorder: _StatusRecordingTransport | None = None
        if isinstance(client, HttpShopeeClient):
            recorder = _StatusRecordingTransport(client.transport)
            client.transport = recorder

        result: dict[str, Any] = {
            "store_id": store_id,
            "mode": mode.value,
            "ok": False,
            "mock": False,
            "request_id": None,
            "latency_ms": None,
            "http_status": None,
            "platform_error_code": None,
            "error_code": None,
            "rate_limited": False,
            "retry_after": None,
            "token_refreshed": False,
            "checked_at": datetime.utcnow().isoformat() + "Z",
        }

        started = time.monotonic()

        if mode is ShopeeClientMode.MOCK:
            try:
                resp = resilient_call(
                    client, _PATH_SHOP_INFO, api_name="shop.get_shop_info", params={}
                )
                result["ok"] = True
                result["request_id"] = resp.request_id
                result["mock"] = True
            except ShopeeAdapterError as exc:
                self._fill_error(result, exc)
            result["latency_ms"] = round((time.monotonic() - started) * 1000, 2)
            return result

        # LIVE
        provider = ShopeeCredentialProvider(
            PlatformCredentialService(self.session, self.context),
            self.app_cred,
            platform_account_id=account.id,
        )
        token_ref = make_access_token_ref(account.id)
        try:
            params = self._signed_shop_info_params(store, provider, token_ref)
            resp = resilient_call(
                client, _PATH_SHOP_INFO, api_name="shop.get_shop_info", params=params
            )
            result["ok"] = True
            result["request_id"] = resp.request_id
            result["mock"] = bool(resp.response.get("mock", False))
        except AuthenticationError as exc:
            # 401/凭证失效：尝试经 TokenManager 刷新一次并重签重试（真实刷新 NOT VERIFIED）。
            tm = TokenManager(provider)
            refreshed = tm.try_refresh(token_ref)
            result["token_refreshed"] = bool(refreshed)
            if refreshed:
                try:
                    params = self._signed_shop_info_params(store, provider, token_ref)
                    resp = resilient_call(
                        client, _PATH_SHOP_INFO, api_name="shop.get_shop_info", params=params
                    )
                    result["ok"] = True
                    result["request_id"] = resp.request_id
                    result["mock"] = bool(resp.response.get("mock", False))
                except ShopeeAdapterError as exc2:
                    self._fill_error(result, exc2)
            else:
                self._fill_error(result, exc)
        except ShopeeAdapterError as exc:
            self._fill_error(result, exc)
        finally:
            result["latency_ms"] = round((time.monotonic() - started) * 1000, 2)
            if recorder is not None:
                result["http_status"] = recorder.last_status_code

        return result


__all__ = [
    "CredentialManagementError",
    "CredentialManagementService",
    "DEFAULT_EXPIRY_WINDOW_SECONDS",
]
