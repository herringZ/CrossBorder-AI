"""P2.6-002-08 QA · SEC-1 Membership 实时校验（QA-OWNED）。

独立复核 CTO §五/契约 §2：JWT 仅 user_id 可信；org/role 以 DB（organization_members）为准；
禁用/退组/角色降级后旧 JWT **立即失效**；缓存短 TTL 且可失效不残留；组织非激活 403、
组织不存在 404；伪造 X-Organization-Id 无效。真实 MySQL = NOT VERIFIED（SQLite 替身）。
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

SECRET = "p2-6-qa-jwt-secret"
ORG_A, ORG_B, ORG_SUSP = 1, 2, 3
USER_OP, USER_ADMIN = 7, 8


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-qa-enc-pass")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-qa-pepper")
    monkeypatch.setenv("MEMBERSHIP_CACHE_ENABLED", "false")
    get_settings.cache_clear()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_B, name="Org B", slug="org-b", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_SUSP, name="Org C", slug="org-c", status=OrganizationStatus.SUSPENDED),
                User(id=USER_OP, email="op@x.com"),
                User(id=USER_ADMIN, email="admin@x.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_OP,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=USER_ADMIN,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_B, user_id=USER_OP,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=4, organization_id=ORG_SUSP, user_id=USER_OP,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
            ]
        )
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


def _token(org=None, user=USER_OP, role="operator", sub=True) -> str:
    now = int(time.time())
    claims = {"iat": now, "exp": now + 600, "role": role}
    if sub:
        claims["sub"] = str(user)
    if org is not None:
        claims["org"] = org
    return encode_hs256(claims, SECRET)


def _hdr(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def test_jwt_role_not_trusted_db_role_wins(client):
    r = client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A, USER_OP, role="owner")))
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "operator"  # 以 DB 为准，不信任 JWT 自称 owner
    assert r.json()["organization_id"] == ORG_A


def test_old_jwt_invalid_after_role_downgrade(client, engine):
    r1 = client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A, USER_ADMIN, role="admin")))
    assert r1.status_code == 200 and r1.json()["role"] == "admin"
    with Session(engine) as s:
        s.get(OrganizationMember, 2).role = MemberRole.VIEWER
        s.commit()
    # 同一旧 JWT（未过期）——下一次请求即反映降级
    r2 = client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A, USER_ADMIN, role="admin")))
    assert r2.status_code == 200 and r2.json()["role"] == "viewer"


def test_disabled_and_removed_member_immediately_403(client, engine):
    assert client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A))).status_code == 200
    with Session(engine) as s:
        s.get(OrganizationMember, 1).status = MemberStatus.DISABLED
        s.commit()
    assert client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A))).status_code == 403
    with Session(engine) as s:
        s.delete(s.get(OrganizationMember, 1))
        s.commit()
    assert client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A))).status_code == 403


def test_suspended_org_403_and_org_not_found_404(client):
    assert client.get("/api/v1/whoami", headers=_hdr(_token(ORG_SUSP))).status_code == 403
    r = client.get("/api/v1/whoami", headers=_hdr(_token(9999)))
    assert r.status_code == 404 and r.json()["code"] == "organization_not_found"


def test_forged_org_header_ignored(client):
    h = _hdr(_token(ORG_A))
    h["X-Organization-Id"] = str(ORG_B)
    r = client.get("/api/v1/whoami", headers=h)
    assert r.status_code == 200 and r.json()["organization_id"] == ORG_A  # 忽略伪造头


def test_missing_user_id_401(client):
    assert client.get("/api/v1/whoami", headers=_hdr(_token(ORG_A, sub=False))).status_code == 401


def test_membership_cache_short_ttl_and_invalidation(engine):
    assert get_settings().membership_cache_ttl_seconds <= 30
    identity = TokenIdentity(user_id=USER_OP, org_id=ORG_A)
    with Session(engine) as s:
        ctx = resolve_tenant_context(s, identity, use_cache=True)
        assert ctx.role == "operator"
        s.get(OrganizationMember, 1).status = MemberStatus.DISABLED
        s.commit()
        # 缓存未失效前残留（证明缓存生效）
        assert resolve_tenant_context(s, identity, use_cache=True).role == "operator"
        # 主动失效后立即拒绝（无权限残留）
        membership_cache.invalidate(organization_id=ORG_A, user_id=USER_OP)
        with pytest.raises(TenantAccessError):
            resolve_tenant_context(s, identity, use_cache=True)
    membership_cache.clear()
