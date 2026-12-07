"""P2.6-002-06 店铺解绑/重授权 API 测试。

覆盖：归属校验（跨租户 403/不存在 404）、解绑撤销凭证且立即不可用、幂等（Idempotency-Key）、
状态查询、重授权进入 AUTHORIZING。真实 MySQL/Shopee revoke = NOT VERIFIED。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.enums import (
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.jwt import encode_hs256
from app.security.membership import membership_cache
from app.security.tenant import TenantContext
from app.services import idempotency as idem_module
from app.services.idempotency import InMemoryIdempotencyStore
from app.services.platform_credential_service import (
    CredentialUnusableError,
    PlatformCredentialService,
)

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2

_cred_seq = {"v": 7000}


@event.listens_for(Session, "before_flush")
def _assign_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_seq["v"] += 1
            obj.id = _cred_seq["v"]


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-6-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-6-pepper")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            User(id=USER, email="u@example.com"),
            OrganizationMember(id=1, organization_id=ORG_A, user_id=USER,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            OrganizationMember(id=2, organization_id=ORG_B, user_id=USER,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                  external_store_id="sa", status=StoreStatus.AUTHORIZED,
                  shop_type=ShopType.CROSS_BORDER, merchant_id="M-A"),
            Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                  external_store_id="sb", status=StoreStatus.AUTHORIZED),
            PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                            platform=Platform.SHOPEE, account_type=AccountType.MERCHANT,
                            external_account_id="m-a"),
            PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                            platform=Platform.SHOPEE, account_type=AccountType.MERCHANT,
                            external_account_id="m-b"),
        ])
        s.commit()
    # 为 org1 账号写加密凭证
    with Session(eng) as s:
        PlatformCredentialService(s, TenantContext(organization_id=ORG_A, user_id=USER, role="admin")).save_tokens(
            ACCT_A, access_token="ACCESS-SECRET", refresh_token="REFRESH-SECRET",
            access_expires_in=3600, refresh_expires_in=7200,
        )
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(engine, monkeypatch: pytest.MonkeyPatch):
    idem_store = InMemoryIdempotencyStore()
    idem_module.reset_idempotency_store_for_tests(idem_store)

    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[idem_module.get_idempotency_store] = lambda: idem_store
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    idem_module.reset_idempotency_store_for_tests(None)


def token(org: int = ORG_A, user: int = USER, role: str = "admin") -> str:
    now = int(time.time())
    return encode_hs256({"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600}, TEST_SECRET)


def hdr(org: int = ORG_A) -> dict:
    return {"Authorization": f"Bearer {token(org)}"}


def test_get_authorization(engine, client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}/authorization", headers=hdr(ORG_A))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "authorized"
    assert body["shop_type"] == "cross_border"
    assert body["has_merchant_id"] is True


def test_get_authorization_cross_tenant_403(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}/authorization", headers=hdr(ORG_B))
    assert r.status_code == 403


def test_get_authorization_not_found_404(client: TestClient) -> None:
    r = client.get("/api/v1/stores/99999/authorization", headers=hdr(ORG_A))
    assert r.status_code == 404


def test_unbind_revokes_and_blocks_credentials(engine, client: TestClient) -> None:
    r = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers={**hdr(ORG_A), "Idempotency-Key": "k1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unauthorized"
    assert body["credentials_revoked"] >= 2
    assert body["platform_revoke"] == "NOT_VERIFIED"

    # 状态查询
    g = client.get(f"/api/v1/stores/{STORE_A}/authorization", headers=hdr(ORG_A))
    assert g.json()["status"] == "unauthorized"

    with Session(engine) as s:
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            cred = s.execute(select(PlatformCredential).where(
                PlatformCredential.platform_account_id == ACCT_A,
                PlatformCredential.credential_type == ctype,
            )).scalar_one()
            assert cred.status.value == "revoked"
            raw = s.execute(text("SELECT secret_value FROM platform_credentials WHERE id=:i"), {"i": cred.id}).scalar_one()
            assert "ACCESS-SECRET" not in str(raw) and "REFRESH-SECRET" not in str(raw)
        # 解绑后凭证不可用
        with pytest.raises(CredentialUnusableError):
            PlatformCredentialService(s, TenantContext(ORG_A, USER, "admin")).get_plaintext_internal(
                ACCT_A, CredentialType.ACCESS_TOKEN)
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "store.unbind" in acts


def test_unbind_cross_tenant_403(client: TestClient) -> None:
    r = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=hdr(ORG_B))
    assert r.status_code == 403


def test_unbind_idempotent(client: TestClient) -> None:
    h = {**hdr(ORG_A), "Idempotency-Key": "same-key"}
    r1 = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=h)
    r2 = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=h)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json() == r2.json()  # 幂等返回同一结果


def test_reauth_and_idempotent(engine, client: TestClient) -> None:
    # 先解绑，再重授权
    client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=hdr(ORG_A))
    h = {**hdr(ORG_A), "Idempotency-Key": "reauth-1"}
    r = client.post(f"/api/v1/stores/{STORE_A}/reauth", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "authorizing"
    assert body["authorize_endpoint"] == "/api/v1/oauth/authorize"
    assert body["platform_oauth"] == "NOT_VERIFIED"
    g = client.get(f"/api/v1/stores/{STORE_A}/authorization", headers=hdr(ORG_A))
    assert g.json()["status"] == "authorizing"
    # 幂等
    r2 = client.post(f"/api/v1/stores/{STORE_A}/reauth", headers=h)
    assert r2.json() == r.json()
