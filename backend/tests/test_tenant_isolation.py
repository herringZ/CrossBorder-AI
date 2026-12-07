"""跨租户隔离与认证中间件自动化测试。

覆盖：
- 同租户访问 200
- 跨租户访问 403（TenantAccessError -> 403）
- 不存在 404（与 403 可区分）
- 缺少/非法/过期 token -> 401
- 列表强制按租户过滤
- contextvar 注入（whoami 返回 contextvar 中的 org）
- 客户端伪造租户头无效（org 只来自 token）
使用内存 SQLite，无需 MySQL/Redis。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  注册全部模型
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.enums import MemberRole, MemberStatus, Platform, StoreStatus
from app.models.organization import Organization, OrganizationMember
from app.models.store import Store
from app.security.jwt import encode_hs256
from app.security.membership import membership_cache

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A = 1
ORG_B = 2
STORE_A = 101
STORE_B = 201


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    # 启动期 fail-closed 校验需要关键密钥齐全
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                # SEC-1：user 7 在 A/B 均为 ACTIVE operator（供成员实时校验）
                OrganizationMember(
                    id=1, organization_id=ORG_A, user_id=7,
                    role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE,
                ),
                OrganizationMember(
                    id=2, organization_id=ORG_B, user_id=7,
                    role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE,
                ),
                Store(
                    id=STORE_A,
                    organization_id=ORG_A,
                    platform=Platform.SHOPEE,
                    name="Store A",
                    external_store_id="shop-a",
                    status=StoreStatus.ACTIVE,
                ),
                Store(
                    id=STORE_B,
                    organization_id=ORG_B,
                    platform=Platform.SHOPEE,
                    name="Store B",
                    external_store_id="shop-b",
                    status=StoreStatus.ACTIVE,
                ),
            ]
        )
        s.commit()
    membership_cache.clear()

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
    membership_cache.clear()
    engine.dispose()
    get_settings.cache_clear()


def make_token(org: int, user: int = 7, role: str = "operator", exp_delta: int = 600) -> str:
    now = int(time.time())
    return encode_hs256(
        {
            "sub": str(user),
            "org": org,
            "role": role,
            "iat": now,
            "exp": now + exp_delta,
        },
        TEST_SECRET,
    )


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_whoami_returns_tenant_and_contextvar(client: TestClient) -> None:
    r = client.get("/api/v1/whoami", headers=auth_header(make_token(ORG_A)))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["organization_id"] == ORG_A
    assert body["user_id"] == 7
    assert body["role"] == "operator"
    # 证明 contextvar 也被中间件注入
    assert body["contextvar_organization_id"] == ORG_A


def test_list_stores_only_own_tenant(client: TestClient) -> None:
    r = client.get("/api/v1/stores", headers=auth_header(make_token(ORG_A)))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert [i["id"] for i in body["items"]] == [STORE_A]
    # L2（P2.7-003）：店铺列表默认不返回内部 organization_id（最小暴露）；隔离已由 id 归属保证。
    assert all("organization_id" not in i for i in body["items"])

    r2 = client.get("/api/v1/stores", headers=auth_header(make_token(ORG_B)))
    assert [i["id"] for i in r2.json()["items"]] == [STORE_B]


def test_get_store_same_tenant_200(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}", headers=auth_header(make_token(ORG_A)))
    assert r.status_code == 200, r.text
    assert r.json()["id"] == STORE_A


def test_get_store_cross_tenant_403(client: TestClient) -> None:
    # org A 的 token 访问 org B 的店铺 -> 403
    r = client.get(f"/api/v1/stores/{STORE_B}", headers=auth_header(make_token(ORG_A)))
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "forbidden"


def test_get_store_not_found_404(client: TestClient) -> None:
    r = client.get("/api/v1/stores/99999", headers=auth_header(make_token(ORG_A)))
    assert r.status_code == 404, r.text


def test_client_cannot_override_tenant_via_header(client: TestClient) -> None:
    # 即使客户端伪造 X-Organization-Id，org 仍以 token 为准 -> 403
    headers = auth_header(make_token(ORG_A))
    headers["X-Organization-Id"] = str(ORG_B)
    r = client.get(f"/api/v1/stores/{STORE_B}", headers=headers)
    assert r.status_code == 403


def test_missing_token_401(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}")
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"


def test_invalid_token_401(client: TestClient) -> None:
    r = client.get(
        f"/api/v1/stores/{STORE_A}",
        headers={"Authorization": "Bearer not-a-valid-jwt"},
    )
    assert r.status_code == 401


def test_tampered_signature_401(client: TestClient) -> None:
    token = make_token(ORG_A)
    tampered = token[:-3] + ("aaa" if not token.endswith("aaa") else "bbb")
    r = client.get(f"/api/v1/stores/{STORE_A}", headers=auth_header(tampered))
    assert r.status_code == 401


def test_expired_token_401(client: TestClient) -> None:
    r = client.get(
        f"/api/v1/stores/{STORE_A}",
        headers=auth_header(make_token(ORG_A, exp_delta=-120)),
    )
    assert r.status_code == 401
