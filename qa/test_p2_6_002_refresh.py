"""P2.6-002-08 QA · Token 自动刷新（并发锁/原子更新/失效/退避）（QA-OWNED）。

复核契约 §5：Redis 锁互斥（拿不到跳过）、原子更新禁止旧覆盖新、refresh_token 失效→凭证/店铺
EXPIRED、指数退避与状态记录、审计不含 token 明文。
真实 Redis/Beat/Shopee = NOT VERIFIED（内存锁/状态 + FakeRefresher）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.models.audit import AuditLog
from app.models.enums import AccountType, CredentialType, Platform, StoreStatus
from app.models.organization import Organization
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.tenant import TenantContext
from app.services.platform_credential_service import PlatformCredentialService
from app.services.token_refresh_service import (
    InMemoryLockManager,
    InMemoryRefreshStateStore,
    RefreshResult,
    TokenRefreshService,
)

ORG, USER = 1, 7
STORE = 101
ACCT = 1
_cred_seq = {"v": 9000}


@event.listens_for(Session, "before_flush")
def _assign_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_seq["v"] += 1
            obj.id = _cred_seq["v"]


class FakeRefresher:
    def __init__(self, result: RefreshResult) -> None:
        self.result = result

    def refresh(self, refresh_token: str) -> RefreshResult:
        return self.result


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-qa-refresh-enc")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-qa-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "p2-6-qa-refresh-jwt")
    get_settings.cache_clear()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG, name="Org", slug="org"),
            User(id=USER, email="u@x.com"),
            Store(id=STORE, organization_id=ORG, platform=Platform.SHOPEE, name="S1",
                  external_store_id="s1", status=StoreStatus.AUTHORIZED),
            PlatformAccount(id=ACCT, organization_id=ORG, store_id=STORE, platform=Platform.SHOPEE,
                            account_type=AccountType.MERCHANT, external_account_id="m1"),
        ])
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


def _ctx() -> TenantContext:
    return TenantContext(organization_id=ORG, user_id=USER, role="admin")


def _cred_id(s: Session, ctype=CredentialType.ACCESS_TOKEN) -> int:
    return s.execute(select(PlatformCredential.id).where(
        PlatformCredential.platform_account_id == ACCT,
        PlatformCredential.credential_type == ctype,
    )).scalar_one()


def _save(s: Session, access="OLD-A", refresh="OLD-R", access_expires_in=3600) -> None:
    PlatformCredentialService(s, _ctx()).save_tokens(
        ACCT, access_token=access, refresh_token=refresh,
        access_expires_in=access_expires_in, refresh_expires_in=7200)
    s.commit()


def _svc(s: Session, refresher, lock=None, state=None) -> TokenRefreshService:
    return TokenRefreshService(s, refresher=refresher, lock=lock or InMemoryLockManager(),
                               state_store=state or InMemoryRefreshStateStore())


def test_refresh_success_updates_and_audit_no_plaintext(engine):
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s)
        res = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="NEW-A", refresh_token="NEW-R"))).refresh_credential(rid)
        s.commit()
        assert res["status"] == "success"
        pc = PlatformCredentialService(s, _ctx())
        assert pc.get_plaintext_internal(ACCT, CredentialType.ACCESS_TOKEN) == "NEW-A"
        assert pc.get_plaintext_internal(ACCT, CredentialType.REFRESH_TOKEN) == "NEW-R"
        audits = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "token.refresh_success"]
        blob = json.dumps([a.detail for a in audits], ensure_ascii=False)
        assert "NEW-A" not in blob and "OLD-A" not in blob


def test_lock_mutual_exclusion_skips(engine):
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s)
        lock = InMemoryLockManager()
        assert lock.acquire(f"lock:token_refresh:{rid}", 60) is not None  # 模拟另一 worker 持锁
        res = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="X")), lock=lock).refresh_credential(rid)
        s.commit()
        assert res["status"] == "skipped_locked"
        assert "token.refresh_skipped_locked" in [a.action for a in s.execute(select(AuditLog)).scalars()]


def test_atomic_no_overwrite_old_to_new(engine):
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s)
        observed = s.get(PlatformCredential, rid).rotated_at
        # 模拟并发：他人已更新 rotated_at（更新）
        s.get(PlatformCredential, rid).rotated_at = (observed or datetime.utcnow()) + timedelta(seconds=5)
        s.commit()
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="STALE")))
        assert svc.apply_refresh_result(rid, observed, access_token="STALE", access_expires_in=3600) is False
        s.commit()
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(ACCT, CredentialType.ACCESS_TOKEN) == "OLD-A"
        s.expire_all()
        current = s.get(PlatformCredential, rid).rotated_at
        assert svc.apply_refresh_result(rid, current, access_token="FRESH", access_expires_in=3600) is True
        s.commit()
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(ACCT, CredentialType.ACCESS_TOKEN) == "FRESH"


def test_invalid_grant_expires_credential_and_store(engine):
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s)
        res = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="invalid_grant"))).refresh_credential(rid)
        s.commit()
        assert res["status"] == "failed" and res["reason"] == "invalid_grant"
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            assert s.get(PlatformCredential, _cred_id(s, ctype)).status.value == "expired"
        assert s.get(Store, STORE).status == StoreStatus.EXPIRED
        assert "token.refresh_failed" in [a.action for a in s.execute(select(AuditLog)).scalars()]


def test_backoff_and_state_recorded(engine):
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s)
        state = InMemoryRefreshStateStore()
        svc = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="server_error")), state=state)
        r1 = svc.refresh_credential(rid)
        s.commit()
        r2 = svc.refresh_credential(rid)
        s.commit()
        assert r1["attempts"] == 1 and r2["attempts"] == 2
        assert r2["backoff_seconds"] >= r1["backoff_seconds"]
        assert state.get(rid)["failure_reason"] == "server_error" and "next_retry_at" in state.get(rid)
