"""Token 自动刷新服务（P2.6-002-05）。

要点：
- Redis 分布式锁 `lock:token_refresh:{credential_id}`（SET NX EX ≈60s），拿不到跳过。
- **原子更新**：仅当旧 token 未被他人更新（`rotated_at` 未变）才写新；rowcount!=1 → skipped_stale（禁止旧覆盖新）。
- 失败：指数退避 + 记录 refresh_status/failure_reason/attempts（Redis 状态，避免 DB schema 变更）。
- refresh_token 失效：凭证 EXPIRED + 店铺授权 EXPIRED（需重授权）。
- 审计 `token.refresh_success/refresh_failed/refresh_skipped_locked/token.refresh_skipped_stale`（不含明文）。
- 刷新调用通过 `Refresher` 协议注入；真实 Shopee 刷新由 Platform 层提供（本任务默认 `UnconfiguredRefresher`，**真实刷新 NOT VERIFIED**）。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.models.enums import AccountStatus, CredentialType, StoreStatus
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.security.tenant import TenantContext
from app.services.audit_service import AuditService
from app.services.store_authorization_service import (
    InvalidAuthorizationTransition,
    StoreAuthorizationService,
)

_INVALID_GRANT = {"invalid_grant", "invalid_refresh_token", "refresh_token_invalid"}


@dataclass(frozen=True)
class RefreshResult:
    ok: bool
    access_token: str | None = None
    refresh_token: str | None = None
    access_expires_in: int = 14400
    refresh_expires_in: int = 2592000
    error_type: str | None = None


class Refresher(Protocol):
    def refresh(self, refresh_token: str) -> RefreshResult: ...


class LockManager(Protocol):
    def acquire(self, key: str, ttl_seconds: int) -> str | None: ...
    def release(self, key: str, token: str) -> None: ...


class RefreshStateStore(Protocol):
    def get(self, credential_id: int) -> dict | None: ...
    def set(self, credential_id: int, state: dict, ttl_seconds: int) -> None: ...


class UnconfiguredRefresher:
    """默认刷新器：不做真实平台调用（fail-closed，不伪造成功）。"""

    def refresh(self, refresh_token: str) -> RefreshResult:
        return RefreshResult(ok=False, error_type="refresher_not_configured")


class InMemoryLockManager:
    """测试用锁：进程内互斥。"""

    def __init__(self) -> None:
        self._locks: dict[str, str] = {}

    def acquire(self, key: str, ttl_seconds: int) -> str | None:
        if key in self._locks:
            return None
        token = uuid.uuid4().hex
        self._locks[key] = token
        return token

    def release(self, key: str, token: str) -> None:
        if self._locks.get(key) == token:
            self._locks.pop(key, None)


class InMemoryRefreshStateStore:
    def __init__(self) -> None:
        self._data: dict[int, dict] = {}

    def get(self, credential_id: int) -> dict | None:
        return self._data.get(credential_id)

    def set(self, credential_id: int, state: dict, ttl_seconds: int) -> None:
        self._data[credential_id] = dict(state)


class RedisLockManager:
    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def acquire(self, key: str, ttl_seconds: int) -> str | None:
        token = uuid.uuid4().hex
        if self.redis.set(key, token, nx=True, ex=ttl_seconds):
            return token
        return None

    def release(self, key: str, token: str) -> None:
        if self.redis.get(key) == token:
            self.redis.delete(key)


class RedisRefreshStateStore:
    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    def _key(self, credential_id: int) -> str:
        return f"refresh:state:{credential_id}"

    def get(self, credential_id: int) -> dict | None:
        raw = self.redis.get(self._key(credential_id))
        return json.loads(raw) if raw else None

    def set(self, credential_id: int, state: dict, ttl_seconds: int) -> None:
        self.redis.set(self._key(credential_id), json.dumps(state), ex=ttl_seconds)


class TokenRefreshService:
    def __init__(
        self,
        session: Session,
        refresher: Refresher,
        lock: LockManager,
        state_store: RefreshStateStore,
    ) -> None:
        self.session = session
        self.refresher = refresher
        self.lock = lock
        self.state_store = state_store
        self.audit = AuditService(session)
        self.settings = get_settings()

    # --- helpers ---
    def _audit(self, action: str, cred: PlatformCredential, detail: dict | None = None) -> None:
        self.audit.record(
            action,
            organization_id=cred.organization_id,
            object_type="platform_credential",
            object_id=cred.id,
            detail=detail or {},
        )

    def _refresh_cred(self, cred: PlatformCredential) -> PlatformCredential | None:
        return self.session.execute(
            select(PlatformCredential).where(
                PlatformCredential.platform_account_id == cred.platform_account_id,
                PlatformCredential.credential_type == CredentialType.REFRESH_TOKEN,
            )
        ).scalar_one_or_none()

    def _mark_expired(self, cred: PlatformCredential) -> None:
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            row = self.session.execute(
                select(PlatformCredential).where(
                    PlatformCredential.platform_account_id == cred.platform_account_id,
                    PlatformCredential.credential_type == ctype,
                )
            ).scalar_one_or_none()
            if row is not None:
                row.status = AccountStatus.EXPIRED
        account = self.session.get(PlatformAccount, cred.platform_account_id)
        if account is not None and account.store_id:
            store = self.session.get(Store, account.store_id)
            if store is not None and (store.status == StoreStatus.AUTHORIZED):
                try:
                    StoreAuthorizationService(
                        self.session,
                        TenantContext(organization_id=cred.organization_id, user_id=None, role="admin"),
                    ).mark_expired(store.id)
                except InvalidAuthorizationTransition:
                    pass
        self.session.flush()

    def apply_refresh_result(
        self,
        credential_id: int,
        observed_rotated_at: datetime | None,
        *,
        access_token: str,
        access_expires_in: int,
        refresh_credential_id: int | None = None,
        observed_refresh_rotated_at: datetime | None = None,
        refresh_token: str | None = None,
        refresh_expires_in: int = 2592000,
    ) -> bool:
        """原子更新（仅当 rotated_at 未变）。返回是否更新成功（False=被并发更新，跳过）。"""
        now = datetime.utcnow()
        cond = PlatformCredential.id == credential_id
        cond = cond & (
            PlatformCredential.rotated_at.is_(None)
            if observed_rotated_at is None
            else PlatformCredential.rotated_at == observed_rotated_at
        )
        stmt = (
            update(PlatformCredential)
            .where(cond)
            .values(
                secret_value=access_token,
                expires_at=now + timedelta(seconds=access_expires_in),
                rotated_at=now,
                status=AccountStatus.CONNECTED,
                encryption_key_version=crypto.current_key_version(),
            )
        )
        result = self.session.execute(stmt)
        if result.rowcount != 1:
            return False
        if refresh_token and refresh_credential_id is not None:
            cond2 = PlatformCredential.id == refresh_credential_id
            cond2 = cond2 & (
                PlatformCredential.rotated_at.is_(None)
                if observed_refresh_rotated_at is None
                else PlatformCredential.rotated_at == observed_refresh_rotated_at
            )
            stmt2 = (
                update(PlatformCredential)
                .where(cond2)
                .values(
                    secret_value=refresh_token,
                    expires_at=now + timedelta(seconds=refresh_expires_in),
                    rotated_at=now,
                    status=AccountStatus.CONNECTED,
                    encryption_key_version=crypto.current_key_version(),
                )
            )
            if self.session.execute(stmt2).rowcount != 1:
                self.session.rollback()
                return False
        self.session.flush()
        return True

    # --- main ---
    def refresh_credential(self, credential_id: int, *, now: datetime | None = None) -> dict:
        now = now or datetime.utcnow()
        cred = self.session.get(PlatformCredential, credential_id)
        if cred is None:
            return {"status": "not_found"}

        lock_key = f"lock:token_refresh:{credential_id}"
        lock_token = self.lock.acquire(lock_key, self.settings.token_refresh_lock_ttl_seconds)
        if lock_token is None:
            self._audit("token.refresh_skipped_locked", cred, {"credential_id": credential_id})
            return {"status": "skipped_locked"}

        try:
            refresh_cred = self._refresh_cred(cred)
            if refresh_cred is None:
                self._record_failure(cred, "missing_refresh_token", now)
                self._audit("token.refresh_failed", cred, {"reason": "missing_refresh_token"})
                return {"status": "failed", "reason": "missing_refresh_token"}
            if refresh_cred.status in (AccountStatus.REVOKED, AccountStatus.INVALID):
                self._mark_expired(cred)
                self._record_failure(cred, "refresh_token_unusable", now)
                self._audit("token.refresh_failed", cred, {"reason": "refresh_token_unusable"})
                return {"status": "failed", "reason": "refresh_token_unusable"}

            observed_access = cred.rotated_at
            observed_refresh = refresh_cred.rotated_at
            result = self.refresher.refresh(refresh_cred.secret_value)

            if not result.ok:
                reason = result.error_type or "refresh_failed"
                state = self._record_failure(cred, reason, now)
                self._audit("token.refresh_failed", cred, {"reason": reason, "attempts": state["attempts"]})
                if reason in _INVALID_GRANT:
                    self._mark_expired(cred)
                return {"status": "failed", "reason": reason, **state}

            applied = self.apply_refresh_result(
                cred.id,
                observed_access,
                access_token=result.access_token or "",
                access_expires_in=result.access_expires_in,
                refresh_credential_id=refresh_cred.id,
                observed_refresh_rotated_at=observed_refresh,
                refresh_token=result.refresh_token,
                refresh_expires_in=result.refresh_expires_in,
            )
            if not applied:
                self._audit("token.refresh_skipped_stale", cred, {"reason": "rotated_at_changed"})
                return {"status": "skipped_stale"}

            self.state_store.set(
                cred.id,
                {"refresh_status": "success", "failure_reason": None, "attempts": 0,
                 "updated_at": now.isoformat()},
                self.settings.token_refresh_state_ttl_seconds,
            )
            self._audit("token.refresh_success", cred, {"credential_id": cred.id})
            return {"status": "success"}
        finally:
            self.lock.release(lock_key, lock_token)

    def _record_failure(self, cred: PlatformCredential, reason: str, now: datetime) -> dict:
        prev = self.state_store.get(cred.id) or {}
        attempts = int(prev.get("attempts", 0)) + 1
        base = self.settings.token_refresh_backoff_base_seconds
        cap = self.settings.token_refresh_backoff_max_seconds
        backoff = min(base * (2 ** (attempts - 1)), cap)
        state = {
            "refresh_status": "failed",
            "failure_reason": reason,
            "attempts": attempts,
            "next_retry_at": (now + timedelta(seconds=backoff)).isoformat(),
            "backoff_seconds": backoff,
        }
        self.state_store.set(cred.id, state, self.settings.token_refresh_state_ttl_seconds)
        return state

    def scan_and_refresh(self, *, now: datetime | None = None, limit: int | None = None) -> dict:
        now = now or datetime.utcnow()
        limit = limit or self.settings.token_refresh_batch_size
        threshold = now + timedelta(seconds=self.settings.token_refresh_skew_seconds)
        rows = self.session.execute(
            select(PlatformCredential)
            .where(
                PlatformCredential.credential_type == CredentialType.ACCESS_TOKEN,
                PlatformCredential.status.in_([AccountStatus.CONNECTED, AccountStatus.EXPIRED]),
                PlatformCredential.expires_at.is_not(None),
                PlatformCredential.expires_at <= threshold,
            )
            .order_by(PlatformCredential.expires_at)
            .limit(limit)
        ).scalars().all()
        results = [self.refresh_credential(r.id, now=now) for r in rows]
        return {"scanned": len(rows), "results": results}


def build_default_service(session: Session) -> TokenRefreshService:
    """构造默认服务（Redis 锁 + Redis 状态 + UnconfiguredRefresher）。"""
    from app.redis_client import get_redis

    redis_client = get_redis()
    return TokenRefreshService(
        session,
        refresher=UnconfiguredRefresher(),
        lock=RedisLockManager(redis_client),
        state_store=RedisRefreshStateStore(redis_client),
    )
