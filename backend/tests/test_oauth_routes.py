"""P2.6-002-04 OAuth HTTP 路由测试（authorize/callback/status，Mock）。

覆盖：
- authorize 生成一次性 state（仅存 Hash）、返回 authorize_url/state、**无 Token**；需认证；非法 redirect 400。
- callback Mock 全流程：state 校验（一次性/未过期/绑定一致）→ code 一次性 → 加密保存 Token →
  绑定/更新 Store；响应无 Token 明文；DB 内 Token 为密文。
- 重放：state 重放 409、code 重放 409；state 非法/过期 400；跨租户 state 400。
- status：pending→consumed。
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
    AccountType,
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

TEST_SECRET = "p2-6-4-jwt-secret"
REDIRECT = "https://app.example.com/oauth/callback"
ORG_A, ORG_B = 1, 2
USER_A, USER_B = 7, 8


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):  # noqa: ANN001, ARG001
    """SQLite 下 BigInteger→INTEGER，使主键可自增（MySQL 生产不受影响）。"""
    return "INTEGER"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", crypto.generate_encryption_key())
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-4-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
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
                User(id=USER_A, email="ua@example.com"),
                User(id=USER_B, email="ub@example.com"),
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


def token(org: int, user: int = USER_A, role: str = "admin", exp_delta: int = 600) -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + exp_delta},
        TEST_SECRET,
    )


def auth(org: int = ORG_A, user: int = USER_A) -> dict:
    return {"Authorization": f"Bearer {token(org, user)}"}


def _code(name: str) -> str:
    return f"{name}-{uuid.uuid4().hex}"


def _authorize(client, headers, redirect: str = REDIRECT) -> tuple[str, dict]:
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": redirect}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["state"], body


# ---------------- authorize ----------------

def test_authorize_returns_state_and_no_token(client, engine):
    state, body = _authorize(client, auth())
    assert body["authorize_url"].startswith("https://open.shopee.com/auth?")
    assert "partner_id=123456" in body["authorize_url"]
    assert "response_type=code" in body["authorize_url"]
    assert f"state={state}" in body["authorize_url"]
    # 不返回任何 token/secret
    assert set(body.keys()) == {"authorize_url", "state"}
    assert "access_token" not in json.dumps(body) and "refresh_token" not in json.dumps(body)
    with Session(engine) as s:
        rec = s.execute(select(OAuthState)).scalars().one()
        assert rec.state_token_hash != state
        assert state not in rec.state_token_hash  # 只存 Hash


def test_authorize_requires_auth(client):
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": REDIRECT})
    assert r.status_code == 401


def test_authorize_invalid_redirect_400(client):
    r = client.get("/api/v1/oauth/authorize",
                   params={"redirect_uri": "https://evil.example.net/cb"}, headers=auth())
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_redirect_uri"


# ---------------- callback mock happy path ----------------

def test_callback_mock_creates_store_and_encrypted_tokens(client, engine):
    state, _ = _authorize(client, auth())
    code = _code("go od".replace(" ", ""))
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": code, "state": state, "shop_id": "555001"},
        headers=auth(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == {"store_id", "status", "mock"}
    assert body["status"] == "authorized"
    assert body["mock"] is True
    assert "MOCK_ACCESS" not in r.text  # 响应无 Token 明文

    with Session(engine) as s:
        store = s.execute(select(Store).where(Store.external_store_id == "555001")).scalar_one()
        assert store.organization_id == ORG_A
        assert store.status.value == StoreStatus.AUTHORIZED.value
        assert store.shop_type.value == ShopType.UNKNOWN.value
        acct = s.execute(
            select(PlatformAccount).where(PlatformAccount.external_account_id == "555001")
        ).scalar_one()
        assert acct.store_id == store.id
        creds = s.execute(
            select(PlatformCredential).where(PlatformCredential.platform_account_id == acct.id)
        ).scalars().all()
        assert len(creds) >= 2
        for cred in creds:
            raw = s.execute(
                text("SELECT secret_value FROM platform_credentials WHERE id=:i"), {"i": cred.id}
            ).scalar_one()
            assert "MOCK_ACCESS" not in str(raw)
            assert "MOCK_REFRESH" not in str(raw)
            # ORM 读回为明文（内部），但绝不外泄
            assert cred.secret_value.startswith(("MOCK_ACCESS", "MOCK_REFRESH"))


def test_callback_state_replay_409(client):
    state, _ = _authorize(client, auth())
    code = _code("replayA")
    r1 = client.get("/api/v1/oauth/callback",
                    params={"code": code, "state": state, "shop_id": "555002"}, headers=auth())
    assert r1.status_code == 200, r1.text
    r2 = client.get("/api/v1/oauth/callback",
                    params={"code": _code("replayB"), "state": state, "shop_id": "555002"}, headers=auth())
    assert r2.status_code == 409
    assert r2.json()["code"] == "state_replayed"


def test_callback_invalid_state_400(client):
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("x"), "state": "bogus-state", "shop_id": "1"}, headers=auth())
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_state"


def test_callback_code_replay_409(client):
    code = _code("samecode")
    s1, _ = _authorize(client, auth())
    r1 = client.get("/api/v1/oauth/callback",
                    params={"code": code, "state": s1, "shop_id": "555003"}, headers=auth())
    assert r1.status_code == 200, r1.text
    s2, _ = _authorize(client, auth())
    r2 = client.get("/api/v1/oauth/callback",
                    params={"code": code, "state": s2, "shop_id": "555003"}, headers=auth())
    assert r2.status_code == 409
    assert r2.json()["code"] == "code_replayed"


def test_callback_expired_state_400(client, engine):
    state, _ = _authorize(client, auth())
    with Session(engine) as s:
        s.execute(update(OAuthState).values(expires_at=datetime.utcnow() - timedelta(seconds=5)))
        s.commit()
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("exp"), "state": state, "shop_id": "555004"}, headers=auth())
    assert r.status_code == 400
    assert r.json()["code"] == "state_expired"


def test_callback_cross_tenant_state_400(client):
    state, _ = _authorize(client, auth(ORG_A, USER_A))
    # org B 用户尝试消费 org A 的 state（绑定会话不同 org）→ 400
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("xt"), "state": state, "shop_id": "555005"},
                   headers=auth(ORG_B, USER_B))
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_state"


# ---------------- status ----------------

def test_status_pending_then_consumed(client):
    state, _ = _authorize(client, auth())
    r1 = client.get("/api/v1/oauth/status", params={"state": state}, headers=auth())
    assert r1.status_code == 200
    assert r1.json()["state_status"] == "pending"
    assert r1.json()["authorized"] is False

    rc = client.get("/api/v1/oauth/callback",
                    params={"code": _code("st"), "state": state, "shop_id": "555006"}, headers=auth())
    assert rc.status_code == 200, rc.text

    r2 = client.get("/api/v1/oauth/status", params={"state": state}, headers=auth())
    assert r2.status_code == 200
    assert r2.json()["state_status"] == "consumed"
    assert r2.json()["authorized"] is True


def test_callback_exchange_failure_502(client):
    """Mock 兑换失败（code=REVOKED）→ 502，且不泄露敏感。"""
    state, _ = _authorize(client, auth())
    r = client.get("/api/v1/oauth/callback",
                   params={"code": "REVOKED", "state": state, "shop_id": "555007"},
                   headers=auth())
    assert r.status_code == 502
    assert r.json()["code"] == "exchange_failed"
    assert "MOCK_ACCESS" not in r.text and "MOCK_REFRESH" not in r.text


def test_status_unknown_404(client):
    r = client.get("/api/v1/oauth/status", params={"state": "no-such"}, headers=auth())
    assert r.status_code == 404
