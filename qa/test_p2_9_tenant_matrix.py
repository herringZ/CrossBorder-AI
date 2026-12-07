"""P2.9 TASK-11 · QA 矩阵 —— 多租户隔离 / Membership 撤销 / 设备撤销（API 级，QA-OWNED）。

走**真实 FastAPI app / 真实路由 / 真实 Service / 真实 SEC-1 多租户**（进程内 TestClient），
数据库为内存 SQLite、平台客户端为 MockShopeeClient。覆盖（任务书「多租户」逐项）：
  跨 org 商品 / 订单 / 库存（本地镜像 + 业务读）→ 403；跨 org 同步任务（列表隔离 + 创建 403）/
  Membership 撤销后禁访 / 设备撤销后在途 JWT 立即失效（device_revoked）。

真实 Shopee / MySQL8 / Redis / Celery = NOT VERIFIED。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, create_engine, event, inspect
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.adapters.platforms.shopee.mock import MockShopeeClient
from app.api.biz_deps import get_capability_registry, get_shopee_client
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.security.membership import membership_cache
from app.services.identity_service import reset_pairing_attempts_for_tests
from app.services.rate_limit import InMemoryRateLimitStore, reset_rate_limit_store_for_tests

from _p2_8_seed import (
    ORG_A,
    ORG_B,
    PASSWORD,
    STORE_A,
    STORE_B,
    build_mock,
    seed_core,
)

REDIRECT_URI = "http://127.0.0.1:9999/callback"

_BIGINT_SEQ = {"v": 100000}


def _assign_bigint_pks(session, flush_context, instances):  # noqa: ANN001
    for obj in list(session.new):
        mapper = inspect(obj).mapper
        pk = mapper.primary_key[0]
        if isinstance(pk.type, BigInteger) and getattr(obj, pk.key, None) is None:
            _BIGINT_SEQ["v"] += 1
            setattr(obj, pk.key, _BIGINT_SEQ["v"])


@pytest.fixture()
def ctx(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "p29-qa-tenant-jwt-secret-do-not-use")
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p29-qa-tenant-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p29-qa-tenant-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", "p29-qa-tenant-pairing-pepper")
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", "p29-qa-tenant-device-pepper")
    monkeypatch.setenv("REGISTRATION_MODE", "open")
    monkeypatch.setenv("AUTH_RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_WINDOW", "100000")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P29_TENANT_NOT_REAL")
    monkeypatch.setenv("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS", REDIRECT_URI)
    monkeypatch.setenv("PLATFORM_OAUTH_REQUIRE_HTTPS", "true")
    get_settings.cache_clear()

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(Session, "before_flush", _assign_bigint_pks)
    Base.metadata.create_all(engine)
    seed_core(engine)
    mock = build_mock()

    membership_cache.clear()
    reset_pairing_attempts_for_tests()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())

    def _override_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_shopee_client] = lambda: mock
    app.dependency_overrides[get_capability_registry] = lambda: __import__(
        "app.adapters.platforms.shopee.registry", fromlist=["CapabilityRegistry"]
    ).CapabilityRegistry()

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, engine, mock

    app.dependency_overrides.clear()
    membership_cache.clear()
    reset_pairing_attempts_for_tests()
    try:
        event.remove(Session, "before_flush", _assign_bigint_pks)
    except Exception:  # noqa: BLE001
        pass
    engine.dispose()
    get_settings.cache_clear()


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str = PASSWORD) -> str:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _sync_all(client: TestClient, token: str, store_id: int) -> None:
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": store_id, "resources": ["products", "orders", "inventory"],
              "run_immediately": True},
        headers=_bearer(token),
    )
    assert r.status_code == 201, r.text
    for item in r.json()["items"]:
        assert item["status"] == "success", item


# ---------------------------------------------------------------------------
# 1) 跨 org 商品/订单/库存（本地镜像读）→ 403
# ---------------------------------------------------------------------------
def test_cross_org_synced_mirror_forbidden(ctx):
    client, _eng, _mock = ctx
    ta = _login(client, "owner-a@example.com")
    _sync_all(client, ta, STORE_A)
    tb = _login(client, "owner-b@example.com")
    for resource in ("products", "orders", "inventory"):
        r = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/{resource}", headers=_bearer(tb))
        assert r.status_code == 403, (resource, r.status_code, r.text)


# ---------------------------------------------------------------------------
# 2) 跨 org 商品/订单/库存（业务读 API）→ 403
# ---------------------------------------------------------------------------
def test_cross_org_biz_read_forbidden(ctx):
    client, _eng, _mock = ctx
    ta = _login(client, "owner-a@example.com")
    _sync_all(client, ta, STORE_A)
    tb = _login(client, "owner-b@example.com")
    for path in (f"/api/v1/stores/{STORE_A}/products",
                 f"/api/v1/stores/{STORE_A}/orders",
                 f"/api/v1/stores/{STORE_A}/inventory"):
        r = client.get(path, headers=_bearer(tb))
        assert r.status_code == 403, (path, r.status_code, r.text)


# ---------------------------------------------------------------------------
# 3) 跨 org 同步任务：列表隔离 + 创建 403
# ---------------------------------------------------------------------------
def test_cross_org_sync_jobs_isolated_and_create_forbidden(ctx):
    client, _eng, _mock = ctx
    ta = _login(client, "owner-a@example.com")
    _sync_all(client, ta, STORE_A)
    tb = _login(client, "owner-b@example.com")
    # B 看不到 A 的任务（列表隔离）
    r = client.get("/api/v1/sync/jobs", headers=_bearer(tb))
    assert r.status_code == 200
    assert r.json()["items"] == [], "跨租户任务列表应为空"
    # B 对 A 的店铺创建同步任务 -> 403
    r = client.post("/api/v1/sync/jobs",
                    json={"store_id": STORE_A, "resources": ["products"]},
                    headers=_bearer(tb))
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# 4) 同 org 数据一致（A 能看到自己的数据；PII 仍脱敏）
# ---------------------------------------------------------------------------
def test_same_org_data_visible_and_pii_masked(ctx):
    client, _eng, _mock = ctx
    ta = _login(client, "owner-a@example.com")
    _sync_all(client, ta, STORE_A)
    prods = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/products", headers=_bearer(ta)).json()["items"]
    assert {p["item_id"] for p in prods} == {1, 2, 3}
    orders = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/orders", headers=_bearer(ta)).json()["items"]
    assert {o["order_sn"] for o in orders} == {"SN1", "SN2"}
    # PII 脱敏：响应不含明文
    raw = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/orders", headers=_bearer(ta)).text
    assert "Alice Real Name" not in raw and "0900000000" not in raw


# ---------------------------------------------------------------------------
# 5) Membership 撤销后禁访
# ---------------------------------------------------------------------------
def test_membership_revoke_blocks_access(ctx):
    client, _eng, _mock = ctx
    ta = _login(client, "owner-a@example.com")
    admin_token = _login(client, "admin-a@example.com")
    # 撤销前 admin 可访问
    assert client.get("/api/v1/stores", headers=_bearer(admin_token)).status_code == 200
    # owner 删除 admin 成员
    r = client.delete("/api/v1/orgs/acme/members/mem_a_admin", headers=_bearer(ta))
    assert r.status_code == 200, r.text
    # 撤销后 admin 旧 token 立即被 SEC-1 实时校验拒绝
    assert client.get("/api/v1/stores", headers=_bearer(admin_token)).status_code == 403


# ---------------------------------------------------------------------------
# 6) 设备撤销 -> 在途 JWT 立即失效（device_revoked）
# ---------------------------------------------------------------------------
def test_device_revoke_invalidates_inflight_token(ctx):
    client, _eng, _mock = ctx
    ta = _login(client, "owner-a@example.com")
    h = _bearer(ta)
    # 配对码 -> 兑换设备凭证
    r = client.post("/api/v1/identity/devices/pairing-codes", json={}, headers=h)
    assert r.status_code == 201, r.text
    code = r.json()["pairing_code"]
    r = client.post("/api/v1/identity/devices/pair",
                    json={"pairing_code": code, "device_name": "QA Tenant Device", "platform": "dsh"})
    assert r.status_code == 201, r.text
    secret, device_ref = r.json()["device_credential"], r.json()["device_ref"]
    # 设备凭证换短期用户 JWT
    r = client.post("/api/v1/identity/mcp/token", headers={"Authorization": f"Device {secret}"})
    assert r.status_code == 200, r.text
    inflight = r.json()["access_token"]
    assert client.get("/api/v1/auth/me", headers=_bearer(inflight)).status_code == 200
    # 撤销设备 -> 在途 JWT 立即失效
    r = client.delete(f"/api/v1/identity/devices/{device_ref}", headers=h)
    assert r.status_code == 200, r.text
    r = client.get("/api/v1/auth/me", headers=_bearer(inflight))
    assert r.status_code == 401 and r.json()["code"] == "device_revoked", r.text
