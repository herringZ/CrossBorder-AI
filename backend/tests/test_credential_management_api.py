"""P2.8-02 店铺凭证管理 API 测试（合成数据，内存 SQLite；Mock 客户端）。

覆盖：
- 创建/更新凭证：加密落库（库内密文）、响应仅掩码（**不回读明文**）。
- 授权状态：掩码安全视图，无明文。
- 失效提醒：临期/过期判定 + 是否应刷新。
- 测试连接（Mock 模式）：返回 ok/mode=mock/mock=true + 非敏感诊断，无 Secret 泄漏。
- 只写不可回读：任何响应体不含明文 token。
- 权限/租户：写操作需 admin（viewer -> 403）；跨租户 403；店铺不存在 404。
- 测试连接无账号 -> 409。

真实 Shopee 联调 = NOT VERIFIED（无凭证/无网络证据）。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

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
from app.models.enums import (
    AccountStatus,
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

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A, ORG_B = 1, 2
ADMIN_USER, VIEWER_USER = 7, 8
STORE_A, STORE_B, STORE_C, STORE_NOACC, STORE_NEW = 101, 201, 103, 104, 105
ACCT_A, ACCT_C = 1, 3
CRED_A = 9001
SEED_ACCESS = "SEED-ACCESS-SECRET-VALUE"
NEW_ACCESS = "NEW-ACCESS-SECRET-XYZ"
NEW_REFRESH = "NEW-REFRESH-SECRET-ABC"

_cred_seq = {"v": 50000}
_acct_seq = {"v": 60000}


@event.listens_for(Session, "before_flush")
def _assign_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_seq["v"] += 1
            obj.id = _cred_seq["v"]
        elif isinstance(obj, PlatformAccount) and getattr(obj, "id", None) is None:
            _acct_seq["v"] += 1
            obj.id = _acct_seq["v"]


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p28-02-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p28-02-pepper")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    now = datetime.utcnow()
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            User(id=ADMIN_USER, email="admin@example.com"),
            User(id=VIEWER_USER, email="viewer@example.com"),
            OrganizationMember(id=1, organization_id=ORG_A, user_id=ADMIN_USER,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            OrganizationMember(id=2, organization_id=ORG_A, user_id=VIEWER_USER,
                               role=MemberRole.VIEWER, status=MemberStatus.ACTIVE),
            OrganizationMember(id=3, organization_id=ORG_B, user_id=ADMIN_USER,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                  external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ShopType.LOCAL),
            Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                  external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ShopType.LOCAL),
            Store(id=STORE_C, organization_id=ORG_A, platform=Platform.SHOPEE, name="S C",
                  external_store_id="9003", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ShopType.LOCAL),
            Store(id=STORE_NOACC, organization_id=ORG_A, platform=Platform.SHOPEE, name="S D",
                  external_store_id="9004", region="TW", status=StoreStatus.UNAUTHORIZED,
                  shop_type=ShopType.LOCAL),
            Store(id=STORE_NEW, organization_id=ORG_A, platform=Platform.SHOPEE, name="S E",
                  external_store_id="9005", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ShopType.LOCAL),
            PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                            platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                            external_account_id="9001", status=AccountStatus.CONNECTED),
            PlatformAccount(id=ACCT_C, organization_id=ORG_A, store_id=STORE_C,
                            platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                            external_account_id="9003", status=AccountStatus.CONNECTED),
            PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                               credential_type=CredentialType.ACCESS_TOKEN,
                               secret_value=SEED_ACCESS, encryption_key_version=1,
                               expires_at=now + timedelta(hours=1), rotated_at=now,
                               status=AccountStatus.CONNECTED, scopes="product,order"),
        ])
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(engine):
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


def token(user: int = ADMIN_USER, org: int = ORG_A, role: str = "admin") -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600}, TEST_SECRET
    )


def hdr(user: int = ADMIN_USER, org: int = ORG_A, role: str = "admin") -> dict:
    return {"Authorization": f"Bearer {token(user, org, role)}"}


# ---------------------------------------------------------------------------
# 创建/更新 + 加密落库 + 掩码
# ---------------------------------------------------------------------------
def test_upsert_credentials_encrypted_and_masked(client: TestClient, engine) -> None:
    r = client.post(
        f"/api/v1/stores/{STORE_C}/credentials",
        json={"access_token": NEW_ACCESS, "refresh_token": NEW_REFRESH,
              "access_expires_in": 3600, "scopes": "product,order"},
        headers=hdr(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # 响应绝不含明文
    assert NEW_ACCESS not in r.text and NEW_REFRESH not in r.text
    assert body["has_access_token"] is True
    assert body["has_refresh_token"] is True
    types = {c["credential_type"] for c in body["credentials"]}
    assert types == {"access_token", "refresh_token"}
    for c in body["credentials"]:
        assert c["masked_value"].startswith("***")
        assert NEW_ACCESS not in str(c) and NEW_REFRESH not in str(c)

    # 库内为密文，非明文
    with Session(engine) as s:
        raw = s.execute(text(
            "SELECT secret_value FROM platform_credentials WHERE platform_account_id=:a AND credential_type='access_token'"
        ), {"a": ACCT_C}).scalar_one()
        assert NEW_ACCESS not in str(raw)

    # 状态查询同样仅掩码
    g = client.get(f"/api/v1/stores/{STORE_C}/credentials", headers=hdr())
    assert g.status_code == 200
    assert NEW_ACCESS not in g.text and NEW_REFRESH not in g.text


def test_upsert_creates_account_when_missing(client: TestClient, engine) -> None:
    """凭证保存时若店铺尚无平台账号，则按 store 幂等创建（绑定 org/store）。"""
    r = client.post(
        f"/api/v1/stores/{STORE_NEW}/credentials",
        json={"access_token": NEW_ACCESS, "scopes": "product"},
        headers=hdr(),
    )
    assert r.status_code == 200, r.text
    assert NEW_ACCESS not in r.text
    with Session(engine) as s:
        acct = s.execute(
            select(PlatformAccount).where(
                PlatformAccount.organization_id == ORG_A,
                PlatformAccount.store_id == STORE_NEW,
            )
        ).scalar_one()
        assert acct.external_account_id == "9005"
        cred = s.execute(
            select(PlatformCredential).where(
                PlatformCredential.platform_account_id == acct.id,
                PlatformCredential.credential_type == CredentialType.ACCESS_TOKEN,
            )
        ).scalar_one()
        assert cred is not None


def test_get_credentials_masked_no_plaintext(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}/credentials", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["present"] is True
    assert body["has_access_token"] is True
    assert SEED_ACCESS not in r.text
    access = next(c for c in body["credentials"] if c["credential_type"] == "access_token")
    assert access["status"] == "connected"
    assert access["masked_value"].startswith("***")


def test_get_credentials_no_account_present_false(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_NOACC}/credentials", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["present"] is False
    assert body["credentials"] == []


# ---------------------------------------------------------------------------
# 失效提醒
# ---------------------------------------------------------------------------
def test_expiry_reminder_lists_expiring(client: TestClient) -> None:
    r = client.get(
        f"/api/v1/stores/{STORE_A}/credentials/expiry?within_seconds=86400", headers=hdr()
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["threshold_seconds"] == 86400
    assert body["has_expiring"] is True
    access = next(c for c in body["credentials"] if c["credential_type"] == "access_token")
    assert access["expiring_soon"] is True
    assert SEED_ACCESS not in r.text


# ---------------------------------------------------------------------------
# 测试连接（Mock）
# ---------------------------------------------------------------------------
def test_connection_mock_ok_and_no_secret(client: TestClient) -> None:
    r = client.post(f"/api/v1/stores/{STORE_A}/credentials/test", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["mode"] == "mock"
    assert body["mock"] is True
    assert body["request_id"]  # 诊断字段保留
    assert body["latency_ms"] is not None
    assert SEED_ACCESS not in r.text
    # 明确非真实联调
    assert body["mode"] != "live"


def test_connection_no_account_409(client: TestClient) -> None:
    r = client.post(f"/api/v1/stores/{STORE_NOACC}/credentials/test", headers=hdr())
    assert r.status_code == 409, r.text


# ---------------------------------------------------------------------------
# 权限 / 租户
# ---------------------------------------------------------------------------
def test_upsert_requires_admin(client: TestClient) -> None:
    r = client.post(
        f"/api/v1/stores/{STORE_C}/credentials",
        json={"access_token": NEW_ACCESS},
        headers=hdr(user=VIEWER_USER, role="viewer"),
    )
    assert r.status_code == 403, r.text


def test_upsert_cross_tenant_403(client: TestClient) -> None:
    r = client.post(
        f"/api/v1/stores/{STORE_A}/credentials",
        json={"access_token": NEW_ACCESS},
        headers=hdr(org=ORG_B),
    )
    assert r.status_code == 403, r.text


def test_get_credentials_cross_tenant_403(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}/credentials", headers=hdr(org=ORG_B))
    assert r.status_code == 403, r.text


def test_get_credentials_store_not_found_404(client: TestClient) -> None:
    r = client.get("/api/v1/stores/99999/credentials", headers=hdr())
    assert r.status_code == 404, r.text


def test_credentials_require_auth_401(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}/credentials")
    assert r.status_code == 401, r.text
