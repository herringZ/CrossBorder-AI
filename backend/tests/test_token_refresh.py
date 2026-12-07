"""P2.6-002-05 Token 自动刷新测试（合成数据；真实 Redis/Beat/Shopee = NOT VERIFIED）。

覆盖：Redis 锁互斥(跳过)、并发刷新不覆盖(原子 rotated_at)、成功刷新、refresh_token 失效
→ 凭证/店铺 EXPIRED、指数退避与状态记录、无明文审计。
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
    UnconfiguredRefresher,
)

ORG, USER = 1, 7
STORE, STORE2 = 101, 102
ACCT, ACCT2 = 1, 2

_cred_id_seq = {"v": 5000}


@event.listens_for(Session, "before_flush")
def _assign_sqlite_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_id_seq["v"] += 1
            obj.id = _cred_id_seq["v"]


class FakeRefresher:
    def __init__(self, result: RefreshResult) -> None:
        self.result = result
        self.calls: list[str] = []

    def refresh(self, refresh_token: str) -> RefreshResult:
        self.calls.append(refresh_token)
        return self.result


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-5-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-5-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "p2-6-5-jwt")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG, name="Org", slug="org"),
            User(id=USER, email="u@example.com"),
            Store(id=STORE, organization_id=ORG, platform=Platform.SHOPEE, name="S1",
                  external_store_id="s1", status=StoreStatus.AUTHORIZED),
            Store(id=STORE2, organization_id=ORG, platform=Platform.SHOPEE, name="S2",
                  external_store_id="s2", status=StoreStatus.AUTHORIZED),
            PlatformAccount(id=ACCT, organization_id=ORG, store_id=STORE, platform=Platform.SHOPEE,
                            account_type=AccountType.MERCHANT, external_account_id="m1"),
            PlatformAccount(id=ACCT2, organization_id=ORG, store_id=STORE2, platform=Platform.SHOPEE,
                            account_type=AccountType.MERCHANT, external_account_id="m2"),
        ])
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


def _ctx() -> TenantContext:
    return TenantContext(organization_id=ORG, user_id=USER, role="admin")


def _cred_id(session: Session, account_id: int, ctype: CredentialType) -> int:
    return session.execute(
        select(PlatformCredential.id).where(
            PlatformCredential.platform_account_id == account_id,
            PlatformCredential.credential_type == ctype,
        )
    ).scalar_one()


def _save(session: Session, account_id: int = ACCT, access="OLD-ACCESS", refresh="OLD-REFRESH",
          access_expires_in=3600) -> None:
    PlatformCredentialService(session, _ctx()).save_tokens(
        account_id, access_token=access, refresh_token=refresh,
        access_expires_in=access_expires_in, refresh_expires_in=7200,
    )
    session.commit()


def _svc(session: Session, refresher, lock=None, state=None) -> TokenRefreshService:
    return TokenRefreshService(
        session, refresher=refresher,
        lock=lock or InMemoryLockManager(),
        state_store=state or InMemoryRefreshStateStore(),
    )


def test_refresh_success_updates_and_audits(engine) -> None:
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s, ACCT, CredentialType.ACCESS_TOKEN)
        refresher = FakeRefresher(RefreshResult(ok=True, access_token="NEW-ACCESS",
                                                refresh_token="NEW-REFRESH",
                                                access_expires_in=3600, refresh_expires_in=7200))
        res = _svc(s, refresher).refresh_credential(rid)
        s.commit()
        assert res["status"] == "success"
        pc = PlatformCredentialService(s, _ctx())
        assert pc.get_plaintext_internal(ACCT, CredentialType.ACCESS_TOKEN) == "NEW-ACCESS"
        assert pc.get_plaintext_internal(ACCT, CredentialType.REFRESH_TOKEN) == "NEW-REFRESH"
        audits = [a for a in s.execute(select(AuditLog)).scalars() if a.action == "token.refresh_success"]
        assert audits
        blob = json.dumps([a.detail for a in audits], ensure_ascii=False)
        assert "NEW-ACCESS" not in blob and "OLD-ACCESS" not in blob


def test_locked_skips(engine) -> None:
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s, ACCT, CredentialType.ACCESS_TOKEN)
        lock = InMemoryLockManager()
        assert lock.acquire(f"lock:token_refresh:{rid}", 60) is not None  # 他人持有
        res = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="X")), lock=lock).refresh_credential(rid)
        s.commit()
        assert res["status"] == "skipped_locked"
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "token.refresh_skipped_locked" in acts


def test_atomic_no_overwrite(engine) -> None:
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s, ACCT, CredentialType.ACCESS_TOKEN)
        cred = s.get(PlatformCredential, rid)
        observed = cred.rotated_at
        # 模拟并发：另一 worker 已更新 rotated_at
        cred.rotated_at = (observed or datetime.utcnow()) + timedelta(seconds=5)
        s.commit()
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="SHOULD-NOT-WIN")))
        applied = svc.apply_refresh_result(rid, observed, access_token="SHOULD-NOT-WIN",
                                           access_expires_in=3600)
        s.commit()
        assert applied is False  # 旧 observed 不匹配 -> 拒绝覆盖
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(
            ACCT, CredentialType.ACCESS_TOKEN) == "OLD-ACCESS"
        # 用最新 rotated_at 才能更新
        s.expire_all()
        current = s.get(PlatformCredential, rid).rotated_at
        assert svc.apply_refresh_result(rid, current, access_token="NEW-WIN", access_expires_in=3600) is True
        s.commit()
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(
            ACCT, CredentialType.ACCESS_TOKEN) == "NEW-WIN"


def test_invalid_grant_expires_credential_and_store(engine) -> None:
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s, ACCT, CredentialType.ACCESS_TOKEN)
        res = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="invalid_grant"))).refresh_credential(rid)
        s.commit()
        assert res["status"] == "failed" and res["reason"] == "invalid_grant"
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            c = s.get(PlatformCredential, _cred_id(s, ACCT, ctype))
            assert c.status.value == "expired"
        assert s.get(Store, STORE).status == StoreStatus.EXPIRED
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "token.refresh_failed" in acts


def test_backoff_and_state(engine) -> None:
    with Session(engine) as s:
        _save(s)
        rid = _cred_id(s, ACCT, CredentialType.ACCESS_TOKEN)
        state = InMemoryRefreshStateStore()
        svc = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="server_error")), state=state)
        r1 = svc.refresh_credential(rid)
        s.commit()
        r2 = svc.refresh_credential(rid)
        s.commit()
        assert r1["attempts"] == 1 and r2["attempts"] == 2
        assert r2["backoff_seconds"] >= r1["backoff_seconds"]  # 指数退避
        assert state.get(rid)["failure_reason"] == "server_error"
        assert "next_retry_at" in state.get(rid)


def test_scan_refreshes_only_due(engine) -> None:
    with Session(engine) as s:
        _save(s, ACCT, access="A1", refresh="R1", access_expires_in=10)     # 临期
        _save(s, ACCT2, access="A2", refresh="R2", access_expires_in=7200)  # 未到期
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="NEW", refresh_token="NEWR")))
        res = svc.scan_and_refresh()
        s.commit()
        assert res["scanned"] == 1
        assert res["results"][0]["status"] == "success"
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(
            ACCT2, CredentialType.ACCESS_TOKEN) == "A2"  # 未到期未动


def test_unconfigured_refresher_fails_closed() -> None:
    r = UnconfiguredRefresher().refresh("any")
    assert r.ok is False and r.error_type == "refresher_not_configured"
