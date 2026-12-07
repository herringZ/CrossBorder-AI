"""Phase 1 统一认证中间件 + 多租户越权 自动化回归（QA-OWNED）。

复用阶段 0 ``qa/test_tenant_isolation.py`` 的思路，但针对 **Phase 1 真实后端**
（``app.main.app`` 的 ``AuthMiddleware`` + ``/api/v1/stores`` + ``get_tenant_context``）做
端到端接口级回归，而不是参考应用：

① 多租户越权：同租户 200 / 跨租户 403 / 不存在 404；
② 统一认证中间件：缺 token / 非法 / 篡改 / 过期 → 401；org 只来自 token；
   ``/health/live`` 公共路由无需 token 即可 200；客户端伪造 ``X-Organization-Id`` 无效；
   ``/api/v1/whoami`` 证明 request.state 与 contextvar 均被注入。

DB 用内存 SQLite（dependency_overrides 替换 get_db），无需 MySQL/Redis。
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
from app.models.user import User
from app.security.jwt import encode_hs256

TEST_SECRET = "qa-phase1-jwt-secret"
ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "qa-phase1-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "qa-phase1-license-pepper")
    monkeypatch.setenv("SECURITY_CONFIG_STRICT", "true")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=7, email="op@example.com"),
                User(id=8, email="admin@example.com"),
                # SEC-1：受保护请求需实时校验 organization_members（ACTIVE），否则 403
                OrganizationMember(id=1, organization_id=ORG_A, user_id=7,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=7,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_A, user_id=8,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="Store A", external_store_id="shop-a", status=StoreStatus.ACTIVE),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE,
                      name="Store B", external_store_id="shop-b", status=StoreStatus.ACTIVE),
            ]
        )
        s.commit()

    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:  # with 触发 lifespan（fail-closed 密钥校验通过）
        yield c
    app.dependency_overrides.clear()
    engine.dispose()
    get_settings.cache_clear()


def _token(org: int, user: int = 7, role: str = "operator", exp_delta: int = 600) -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + exp_delta},
        TEST_SECRET,
    )


def _hdr(org: int, **kw) -> dict:
    return {"Authorization": f"Bearer {_token(org, **kw)}"}


# ---------------- ② 统一认证中间件 ----------------

def test_health_live_public_without_token(client: TestClient) -> None:
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_whoami_injects_state_and_contextvar(client: TestClient) -> None:
    r = client.get("/api/v1/whoami", headers=_hdr(ORG_A))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["organization_id"] == ORG_A
    assert body["contextvar_organization_id"] == ORG_A


def test_missing_token_401(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}")
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"


def test_invalid_token_401(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_tampered_token_401(client: TestClient) -> None:
    t = _token(ORG_A)
    tampered = t[:-3] + ("aaa" if not t.endswith("aaa") else "bbb")
    r = client.get(f"/api/v1/stores/{STORE_A}", headers={"Authorization": f"Bearer {tampered}"})
    assert r.status_code == 401


def test_expired_token_401(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}", headers=_hdr(ORG_A, exp_delta=-120))
    assert r.status_code == 401


# ---------------- ① 多租户越权 ----------------

def test_list_only_own_tenant(client: TestClient) -> None:
    r = client.get("/api/v1/stores", headers=_hdr(ORG_A))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert [i["id"] for i in body["items"]] == [STORE_A]
    # L2（P2.7-003）：店铺列表默认不返回内部 organization_id（最小暴露）；隔离已由 id 归属保证。
    assert all("organization_id" not in i for i in body["items"])

    r2 = client.get("/api/v1/stores", headers=_hdr(ORG_B))
    assert [i["id"] for i in r2.json()["items"]] == [STORE_B]


def test_get_same_tenant_200(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_A}", headers=_hdr(ORG_A))
    assert r.status_code == 200
    assert r.json()["id"] == STORE_A


def test_get_cross_tenant_403(client: TestClient) -> None:
    r = client.get(f"/api/v1/stores/{STORE_B}", headers=_hdr(ORG_A))
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "forbidden"


def test_get_not_found_404(client: TestClient) -> None:
    r = client.get("/api/v1/stores/99999", headers=_hdr(ORG_A))
    assert r.status_code == 404


def test_client_cannot_override_tenant_header(client: TestClient) -> None:
    headers = _hdr(ORG_A)
    headers["X-Organization-Id"] = str(ORG_B)
    r = client.get(f"/api/v1/stores/{STORE_B}", headers=headers)
    assert r.status_code == 403  # org 只来自 token，伪造头无效
