"""P2.6-002-08 QA · OAuth State/Callback（Mock 全流程）+ Token 加密落库（QA-OWNED）。

复核契约 §4 与 CTO §五：authorize 只返回 state 且仅存 Hash、无 Token；callback Mock 全流程
创建/更新 Store + 加密保存 Token（库内密文、ORM 明文）；state/code 重放 409、非法/过期 400；
响应不含任何 token/secret 明文。
真实 Shopee OAuth = NOT VERIFIED（Mock）。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import BigInteger, create_engine, select, text, update
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import crypto
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.enums import (
    MemberRole,
    MemberStatus,
    OrganizationStatus,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.oauth import OAuthState
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.jwt import encode_hs256

SECRET = "p2-6-qa-oauth-jwt"
REDIRECT = "https://app.example.com/oauth/callback"
ORG_A, ORG_B = 1, 2
USER_A, USER_B = 7, 8


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "INTEGER"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", crypto.generate_encryption_key())
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-qa-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "123456")
    monkeypatch.setenv("PLATFORM_OAUTH_REDIRECT_URI", REDIRECT)
    monkeypatch.setenv("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS", REDIRECT)
    monkeypatch.setenv("PLATFORM_OAUTH_REQUIRE_HTTPS", "true")
    get_settings.cache_clear()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_B, name="Org B", slug="org-b", status=OrganizationStatus.ACTIVE),
                User(id=USER_A, email="ua@x.com"),
                User(id=USER_B, email="ub@x.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_A,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER_B,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(engine):
    from fastapi.testclient import TestClient

    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _token(org=ORG_A, user=USER_A, role="admin") -> str:
    now = int(time.time())
    return encode_hs256({"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600}, SECRET)


def _auth(org=ORG_A, user=USER_A) -> dict:
    return {"Authorization": f"Bearer {_token(org, user)}"}


def _code(name="c") -> str:
    return f"{name}-{uuid.uuid4().hex}"


def _authorize(client, headers) -> str:
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": REDIRECT}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["state"]


def test_authorize_state_hash_only_and_no_token(client, engine):
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": REDIRECT}, headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == {"authorize_url", "state"}
    assert body["authorize_url"].startswith("https://open.shopee.com/auth?")
    assert "access_token" not in json.dumps(body) and "refresh_token" not in json.dumps(body)
    with Session(engine) as s:
        rec = s.execute(select(OAuthState)).scalars().one()
        assert rec.state_token_hash != body["state"] and body["state"] not in rec.state_token_hash


def test_callback_mock_creates_store_and_encrypts_tokens(client, engine):
    state = _authorize(client, _auth())
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("good"), "state": state, "shop_id": "660001"}, headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == {"store_id", "status", "mock"} and body["mock"] is True
    assert "MOCK_ACCESS" not in r.text and "MOCK_REFRESH" not in r.text  # 响应无明文
    with Session(engine) as s:
        store = s.execute(select(Store).where(Store.external_store_id == "660001")).scalar_one()
        assert store.status.value == StoreStatus.AUTHORIZED.value
        assert store.shop_type.value == ShopType.UNKNOWN.value  # 无真实 get_shop_info，不猜测
        acct = s.execute(select(PlatformAccount).where(PlatformAccount.external_account_id == "660001")).scalar_one()
        creds = s.execute(select(PlatformCredential).where(PlatformCredential.platform_account_id == acct.id)).scalars().all()
        assert len(creds) >= 2
        for c in creds:
            raw = s.execute(text("SELECT secret_value FROM platform_credentials WHERE id=:i"), {"i": c.id}).scalar_one()
            assert "MOCK_ACCESS" not in str(raw) and "MOCK_REFRESH" not in str(raw)  # 库内密文
            assert c.secret_value.startswith(("MOCK_ACCESS", "MOCK_REFRESH"))       # ORM 内部明文


def test_callback_state_replay_409(client):
    state = _authorize(client, _auth())
    r1 = client.get("/api/v1/oauth/callback", params={"code": _code("a"), "state": state, "shop_id": "660002"}, headers=_auth())
    assert r1.status_code == 200, r1.text
    r2 = client.get("/api/v1/oauth/callback", params={"code": _code("b"), "state": state, "shop_id": "660002"}, headers=_auth())
    assert r2.status_code == 409 and r2.json()["code"] == "state_replayed"


def test_callback_code_replay_409(client):
    code = _code("same")
    s1 = _authorize(client, _auth())
    assert client.get("/api/v1/oauth/callback", params={"code": code, "state": s1, "shop_id": "660003"}, headers=_auth()).status_code == 200
    s2 = _authorize(client, _auth())
    r2 = client.get("/api/v1/oauth/callback", params={"code": code, "state": s2, "shop_id": "660003"}, headers=_auth())
    assert r2.status_code == 409 and r2.json()["code"] == "code_replayed"


def test_invalid_and_expired_and_cross_tenant_state_rejected(client, engine):
    bad = client.get("/api/v1/oauth/callback", params={"code": _code(), "state": "bogus", "shop_id": "1"}, headers=_auth())
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_state"

    state = _authorize(client, _auth())
    with Session(engine) as s:
        s.execute(update(OAuthState).values(expires_at=datetime.utcnow() - timedelta(seconds=5)))
        s.commit()
    exp = client.get("/api/v1/oauth/callback", params={"code": _code(), "state": state, "shop_id": "660004"}, headers=_auth())
    assert exp.status_code == 400 and exp.json()["code"] == "state_expired"

    state2 = _authorize(client, _auth(ORG_A, USER_A))
    cross = client.get("/api/v1/oauth/callback", params={"code": _code(), "state": state2, "shop_id": "660005"},
                       headers=_auth(ORG_B, USER_B))
    assert cross.status_code == 400 and cross.json()["code"] == "invalid_state"


def test_callback_exchange_failure_no_secret_leak(client):
    state = _authorize(client, _auth())
    r = client.get("/api/v1/oauth/callback", params={"code": "REVOKED", "state": state, "shop_id": "660006"}, headers=_auth())
    assert r.status_code == 502 and r.json()["code"] == "exchange_failed"
    assert "MOCK_ACCESS" not in r.text and "MOCK_REFRESH" not in r.text and "Traceback" not in r.text
