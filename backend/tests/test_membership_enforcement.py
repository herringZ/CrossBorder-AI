"""SEC-1 组织成员实时校验测试。

覆盖：JWT role/org 不可信（以 DB 为准）、禁用/退组/角色降级即时生效、组织非激活、
组织不存在(404)、跨租户/伪造头忽略、缓存残留与失效、缺少 user_id 401。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.enums import MemberRole, MemberStatus, OrganizationStatus
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.jwt import encode_hs256
from app.security.membership import TokenIdentity, membership_cache, resolve_tenant_context
from app.security.tenant import TenantAccessError

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A, ORG_B, ORG_SUSPENDED = 1, 2, 3
USER_OP, USER_ADMIN = 7, 8


@pytest.fixture()
def env_engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    monkeypatch.setenv("MEMBERSHIP_CACHE_ENABLED", "false")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_B, name="Org B", slug="org-b", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_SUSPENDED, name="Org C", slug="org-c", status=OrganizationStatus.SUSPENDED),
                User(id=USER_OP, email="op@example.com"),
                User(id=USER_ADMIN, email="admin@example.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_OP,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=USER_ADMIN,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_B, user_id=USER_OP,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=4, organization_id=ORG_SUSPENDED, user_id=USER_OP,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
            ]
        )
        s.commit()
    membership_cache.clear()
    yield engine
    membership_cache.clear()
    engine.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(env_engine):
    def _override_get_db():
        db = Session(env_engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def token(org=None, user=USER_OP, role="operator", include_sub=True) -> str:
    now = int(time.time())
    claims = {"iat": now, "exp": now + 600, "role": role}
    if include_sub:
        claims["sub"] = str(user)
    if org is not None:
        claims["org"] = org
    return encode_hs256(claims, TEST_SECRET)


def hdr(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def test_jwt_role_is_not_trusted_active_member_ok(client: TestClient) -> None:
    # token 自称 role=owner，但 DB 成员为 operator -> 以 DB 为准
    r = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A, user=USER_OP, role="owner")))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["organization_id"] == ORG_A
    assert body["role"] == "operator"  # 来自 organization_members，而非 JWT
    assert body["user_id"] == USER_OP


def test_disabled_member_immediately_403(client: TestClient, env_engine) -> None:
    assert client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A))).status_code == 200
    with Session(env_engine) as s:
        m = s.get(OrganizationMember, 1)
        m.status = MemberStatus.DISABLED
        s.commit()
    r = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A)))
    assert r.status_code == 403


def test_removed_member_immediately_403(client: TestClient, env_engine) -> None:
    with Session(env_engine) as s:
        s.delete(s.get(OrganizationMember, 1))
        s.commit()
    r = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A)))
    assert r.status_code == 403


def test_role_downgrade_immediately_reflected(client: TestClient, env_engine) -> None:
    r1 = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A, user=USER_ADMIN, role="admin")))
    assert r1.status_code == 200 and r1.json()["role"] == "admin"
    with Session(env_engine) as s:
        m = s.get(OrganizationMember, 2)
        m.role = MemberRole.VIEWER
        s.commit()
    r2 = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A, user=USER_ADMIN, role="admin")))
    assert r2.status_code == 200
    assert r2.json()["role"] == "viewer"  # 即时降级生效


def test_suspended_org_403(client: TestClient) -> None:
    r = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_SUSPENDED)))
    assert r.status_code == 403


def test_organization_not_found_404(client: TestClient) -> None:
    r = client.get("/api/v1/whoami", headers=hdr(token(org=9999)))
    assert r.status_code == 404
    assert r.json()["code"] == "organization_not_found"


def test_client_org_header_ignored(client: TestClient) -> None:
    h = hdr(token(org=ORG_A))
    h["X-Organization-Id"] = str(ORG_B)
    r = client.get("/api/v1/whoami", headers=h)
    assert r.status_code == 200
    assert r.json()["organization_id"] == ORG_A  # 忽略客户端头，org 以 token+DB 校验为准


def test_single_membership_without_org_claim(client: TestClient) -> None:
    # user 8 只在 org A 有成员关系 -> 可解析
    r = client.get("/api/v1/whoami", headers=hdr(token(org=None, user=USER_ADMIN, role="admin")))
    assert r.status_code == 200 and r.json()["organization_id"] == ORG_A


def test_multi_membership_without_org_claim_403(client: TestClient) -> None:
    # user 7 在 A/B 都有成员关系，未指定 org -> 403（歧义）
    r = client.get("/api/v1/whoami", headers=hdr(token(org=None, user=USER_OP)))
    assert r.status_code == 403


def test_missing_user_id_401(client: TestClient) -> None:
    r = client.get("/api/v1/whoami", headers=hdr(token(org=ORG_A, include_sub=False)))
    assert r.status_code == 401


def test_no_token_401(client: TestClient) -> None:
    assert client.get("/api/v1/whoami").status_code == 401


def test_cache_residual_and_invalidation(env_engine) -> None:
    settings = get_settings()
    assert settings.membership_cache_ttl_seconds <= 30  # 短 TTL 约束
    membership_cache.clear()
    identity = TokenIdentity(user_id=USER_OP, org_id=ORG_A)
    with Session(env_engine) as s:
        ctx = resolve_tenant_context(s, identity, use_cache=True)
        assert ctx.role == "operator"
        # 禁用成员
        m = s.get(OrganizationMember, 1)
        m.status = MemberStatus.DISABLED
        s.commit()
        # 未失效前命中缓存（残留）——证明缓存生效
        cached = resolve_tenant_context(s, identity, use_cache=True)
        assert cached.role == "operator"
        # 主动失效后立即拒绝（避免权限残留）
        membership_cache.invalidate(organization_id=ORG_A, user_id=USER_OP)
        with pytest.raises(TenantAccessError):
            resolve_tenant_context(s, identity, use_cache=True)
    membership_cache.clear()
