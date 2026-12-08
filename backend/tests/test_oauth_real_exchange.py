"""P2.12.1-TASK-01 OAuth HTTP 路由：真实 TokenExchanger 接线 / 生产 fail-closed 测试。

覆盖（真实平台 = NOT VERIFIED，全程无网络）：
- 真实适配器接线：注入受控实盘 exchanger（is_mock=False）→ 回调返回 ``mock: false``，
  Token 经既有 ``PlatformCredentialService`` 加密落库、响应无明文；Store/Account 正确关联；
- 生产 fail-closed：``APP_ENV=production`` 且缺 ``SHOPEE_PARTNER_KEY`` → 回调 **503**（不回退 Mock），
  且在消费 state/code 前失败（state 仍 pending、无 Store 落库）；
- exchange 失败：受控 exchanger 抛错 → 502，响应不含 token；
- 参数透传：callback 将 shop_id / main_account_id 传给 exchanger（真实 token/get 需要）；
- code 一次性：真实路径下同码重放仍 409；跨租户回调仍拒绝（400 invalid_state）。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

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
    StoreStatus,
)
from app.models.oauth import OAuthState
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.jwt import encode_hs256

import app.api.oauth as oauth_module
from crossborder_oauth.errors import TokenExchangeError

TEST_SECRET = "p2121-oauth-real-jwt"
REDIRECT = "https://app.example.com/oauth/callback"
ORG_A, ORG_B = 1, 2
USER_A, USER_B = 7, 8


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "INTEGER"


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", crypto.generate_encryption_key())
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2121-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "123456")
    monkeypatch.delenv("SHOPEE_PARTNER_KEY", raising=False)
    monkeypatch.setenv("PLATFORM_OAUTH_REDIRECT_URI", REDIRECT)
    monkeypatch.setenv("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS", REDIRECT)
    monkeypatch.setenv("PLATFORM_OAUTH_REQUIRE_HTTPS", "true")
    monkeypatch.setenv("SHOPEE_CLIENT_MODE", "")  # 未显式配置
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


def _authorize(client, headers, redirect: str = REDIRECT) -> str:
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": redirect}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["state"]


class FakeRealExchanger:
    """受控“真实”兑换器（is_mock=False），无网络。"""

    is_mock = False

    def __init__(self, *, pair=None, error=None):
        self.pair = pair or SimpleNamespace(
            access_token="REAL_ACCESS_TOKEN_1",
            refresh_token="REAL_REFRESH_TOKEN_1",
            access_expires_in=14400,
            refresh_expires_in=2592000,
            external_account_id="777001",
        )
        self.error = error
        self.calls: list[dict] = []

    def exchange_code(self, code, redirect_uri, code_verifier=None, *, shop_id=None, main_account_id=None):
        self.calls.append(
            {"code": code, "redirect_uri": redirect_uri, "shop_id": shop_id, "main_account_id": main_account_id}
        )
        if self.error is not None:
            raise self.error
        return self.pair

    def refresh(self, *a, **k):  # pragma: no cover - 不使用
        raise NotImplementedError


# ---------------- 真实适配器接线（mock=false，加密落库，无泄漏） ----------------

def test_callback_real_adapter_path_encrypts_and_reports_non_mock(client, engine, monkeypatch):
    fake = FakeRealExchanger()
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: fake)

    state = _authorize(client, auth())
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("real"), "state": state, "shop_id": "777001"},
        headers=auth(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mock"] is False
    assert body["status"] == "authorized"
    assert "REAL_ACCESS_TOKEN_1" not in r.text and "REAL_REFRESH_TOKEN_1" not in r.text

    # 参数透传：shop_id 传给 exchanger
    assert fake.calls and fake.calls[0]["shop_id"] == "777001"

    with Session(engine) as s:
        store = s.execute(select(Store).where(Store.external_store_id == "777001")).scalar_one()
        assert store.organization_id == ORG_A
        assert store.status.value == StoreStatus.AUTHORIZED.value
        acct = s.execute(
            select(PlatformAccount).where(PlatformAccount.external_account_id == "777001")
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
            assert "REAL_ACCESS_TOKEN_1" not in str(raw)
            assert "REAL_REFRESH_TOKEN_1" not in str(raw)
            assert cred.secret_value.startswith(("REAL_ACCESS_TOKEN", "REAL_REFRESH_TOKEN"))


def test_callback_passes_main_account_id(client, monkeypatch):
    fake = FakeRealExchanger(
        pair=SimpleNamespace(
            access_token="A", refresh_token="R", access_expires_in=14400,
            refresh_expires_in=2592000, external_account_id="9000",
        )
    )
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: fake)
    state = _authorize(client, auth())
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("main"), "state": state, "main_account_id": "9000"},
        headers=auth(),
    )
    assert r.status_code == 200, r.text
    assert fake.calls[0]["main_account_id"] == "9000"


# ---------------- 生产 fail-closed ----------------

def test_callback_production_missing_key_fail_closed_503(client, engine, monkeypatch):
    # 生产 + 缺 partner_key -> 真实 exchanger 构造失败 -> 503；绝不回退 Mock
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    state = _authorize(client, auth())
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("prod"), "state": state, "shop_id": "888001"},
        headers=auth(),
    )
    assert r.status_code == 503, r.text
    assert r.json()["code"] == "exchange_not_configured"
    assert "MOCK_" not in r.text

    # 缺配置在消费 state 前失败：state 仍 pending，无 Store/Account 落库
    with Session(engine) as s:
        rec = s.execute(select(OAuthState)).scalars().all()
        assert any(x.status.value == "pending" for x in rec)
        assert s.execute(select(Store).where(Store.external_store_id == "888001")).scalar_one_or_none() is None


# ---------------- exchange 失败 ----------------

def test_callback_exchange_failure_502_no_leak(client, monkeypatch):
    fake = FakeRealExchanger(error=TokenExchangeError("boom-should-not-leak-token"))
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: fake)
    state = _authorize(client, auth())
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("bad"), "state": state, "shop_id": "999001"},
        headers=auth(),
    )
    assert r.status_code == 502, r.text
    assert r.json()["code"] == "exchange_failed"
    assert "boom-should-not-leak-token" not in r.text
    assert "ACCESS" not in r.text and "REFRESH" not in r.text


# ---------------- code 一次性 / 跨租户（真实路径） ----------------

def test_callback_real_path_code_replay_409(client, monkeypatch):
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: FakeRealExchanger())
    code = _code("samecode")
    s1 = _authorize(client, auth())
    r1 = client.get("/api/v1/oauth/callback",
                    params={"code": code, "state": s1, "shop_id": "777001"}, headers=auth())
    assert r1.status_code == 200, r1.text
    s2 = _authorize(client, auth())
    r2 = client.get("/api/v1/oauth/callback",
                    params={"code": code, "state": s2, "shop_id": "777001"}, headers=auth())
    assert r2.status_code == 409
    assert r2.json()["code"] == "code_replayed"


def test_callback_cross_tenant_state_rejected(client, monkeypatch):
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: FakeRealExchanger())
    state = _authorize(client, auth(ORG_A, USER_A))
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("xt"), "state": state, "shop_id": "777001"},
        headers=auth(ORG_B, USER_B),
    )
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_state"
