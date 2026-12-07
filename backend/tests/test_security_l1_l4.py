"""P2.9-05 安全收口测试：L1 日志脱敏白名单 / L2 identity 限流 Redis / L3 同步 API 去内部主键 / L4 登出令牌策略。

对应 P2.8 Reviews 的 L1–L4 低危项收口（任务 t03 验收「L1-L4 修复有测试」）：
- L1：``known_secret_values`` 纳入 ``AUTH_TOKEN_PEPPER`` / ``SHOPEE_PARTNER_KEY``，脱敏过滤器可抹除。
- L2：``identity_service._rate_limit`` 走 ``get_auth_rate_limit_store()``（尊重 AUTH_RATE_LIMIT_BACKEND=redis）。
- L3：同步任务/商品/订单/库存序列化不再暴露内部主键（organization_id/requested_by_user_id/行 id），提供 job_ref。
- L4：登出即时撤销当前访问令牌 jti（黑名单到 exp）；认证中间件命中黑名单即 401。

真实 Redis = NOT VERIFIED（伪 Redis / 进程内 + 契约测试）。
"""
from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import Settings, get_settings
from app.core.redaction import REDACTED, SecretRedactionFilter, known_secret_values
from app.db.base import Base
from app.middleware.auth import AuthMiddleware
from app.models.catalog import CatalogInventory, CatalogOrder, CatalogProduct
from app.models.enums import Platform, SyncJobStatus, SyncJobType, SyncResource
from app.models.sync import SyncJob
from app.security.jwt import encode_hs256
from app.security.token_revocation import (
    InMemoryTokenRevocationStore,
    is_token_revoked,
    reset_token_revocation_store_for_tests,
    revoke_access_token,
)
from app.services.auth_service import AuthService
from app.services.sync_service import serialize_job
from app.services.catalog_sync import (
    serialize_inventory,
    serialize_order,
    serialize_product,
)
import app.services.identity_service as identity_service_module
from app.services.identity_service import IdentityService
from app.services.rate_limit import RateLimitedError, RedisRateLimitStore, get_auth_rate_limit_store


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "unit-test-jwt-secret-l4")
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    get_settings.cache_clear()
    reset_token_revocation_store_for_tests()
    yield
    reset_token_revocation_store_for_tests()
    get_settings.cache_clear()


# ===========================================================================
# L1 · 日志脱敏白名单
# ===========================================================================
def test_l1_known_secret_values_include_new_secrets():
    s = Settings(
        _env_file=None,
        credential_encryption_key="enc-key-xyz",
        license_code_pepper="lic-pepper-xyz",
        auth_jwt_secret="jwt-secret-xyz",
        auth_token_pepper="AUTH_TOKEN_PEPPER_VALUE",
        shopee_partner_key="SHOPEE_PARTNER_KEY_VALUE",
    )
    values = known_secret_values(s)
    assert "AUTH_TOKEN_PEPPER_VALUE" in values
    assert "SHOPEE_PARTNER_KEY_VALUE" in values


def test_l1_redaction_filter_masks_new_secrets():
    flt = SecretRedactionFilter(["AUTH_TOKEN_PEPPER_VALUE", "SHOPEE_PARTNER_KEY_VALUE"])
    import logging
    rec = logging.LogRecord(
        "t", logging.INFO, __file__, 1,
        "pepper=%s key=%s",
        ("AUTH_TOKEN_PEPPER_VALUE", "SHOPEE_PARTNER_KEY_VALUE"), None,
    )
    flt.filter(rec)
    msg = rec.getMessage()
    assert "AUTH_TOKEN_PEPPER_VALUE" not in msg
    assert "SHOPEE_PARTNER_KEY_VALUE" not in msg
    assert msg.count(REDACTED) == 2


# ===========================================================================
# L2 · identity 限流尊重 AUTH_RATE_LIMIT_BACKEND=redis
# ===========================================================================
class _FakeRedisRL:
    def __init__(self):
        self.counts: dict[str, int] = {}

    def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def expire(self, key, secs):
        return True


def test_l2_get_auth_rate_limit_store_respects_redis(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_RATE_LIMIT_BACKEND", "redis")
    get_settings.cache_clear()
    import app.redis_client as redis_module
    monkeypatch.setattr(redis_module, "get_redis", lambda: _FakeRedisRL())
    store = get_auth_rate_limit_store()
    assert isinstance(store, RedisRateLimitStore)


class _RecordingStore:
    def __init__(self):
        self.calls = 0

    def incr(self, key, window):
        self.calls += 1
        return self.calls


def test_l2_identity_rate_limit_uses_auth_store(monkeypatch: pytest.MonkeyPatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        svc = IdentityService(s)
        monkeypatch.setattr(svc.settings, "identity_rate_limit_per_window", 2, raising=False)
        monkeypatch.setattr(svc.settings, "identity_rate_limit_window_seconds", 60, raising=False)
        rec = _RecordingStore()
        # L2 关键断言：_rate_limit 走 get_auth_rate_limit_store（而非恒用进程内 get_rate_limit_store）。
        monkeypatch.setattr(identity_service_module, "get_auth_rate_limit_store", lambda: rec)
        svc._rate_limit("pairing_code", 123)
        svc._rate_limit("pairing_code", 123)
        assert rec.calls == 2
        with pytest.raises(RateLimitedError):
            svc._rate_limit("pairing_code", 123)
    eng.dispose()


# ===========================================================================
# L3 · 同步 API 去内部主键
# ===========================================================================
def test_l3_serialize_job_removes_internal_keys():
    job = SyncJob(
        id=42, organization_id=1, requested_by_user_id=7,
        store_id=101, platform=Platform.SHOPEE,
        resource=SyncResource.PRODUCTS, job_type=SyncJobType.FULL,
        status=SyncJobStatus.SUCCESS, idempotency_key="k", job_ref="sj_abc123",
        request_id="req_xyz",
        stats={"resource": "products", "organization_id": 1, "fetched": 3},
    )
    out = serialize_job(job)
    assert "organization_id" not in out
    assert "requested_by_user_id" not in out
    assert "organization_id" not in out["stats"]  # stats 内也剔除
    assert out["job_ref"] == "sj_abc123"
    assert out["request_id"] == "req_xyz"


def test_l3_catalog_serializers_drop_row_id():
    prod = CatalogProduct(id=5, organization_id=1, store_id=101, platform=Platform.SHOPEE,
                          external_item_id=1001, item_name="P", item_status="NORMAL")
    prod.skus = []
    p = serialize_product(prod)
    assert "id" not in p and p["item_id"] == 1001

    order = CatalogOrder(id=6, organization_id=1, store_id=101, platform=Platform.SHOPEE,
                         external_order_sn="SN1", order_status="COMPLETED", currency="TWD")
    order.items = []
    o = serialize_order(order)
    assert "id" not in o and o["order_sn"] == "SN1"

    inv = CatalogInventory(id=7, organization_id=1, store_id=101, platform=Platform.SHOPEE,
                           stock_key="1:1", external_item_id=1, external_model_id=1, available=5)
    i = serialize_inventory(inv)
    assert "id" not in i and i["item_id"] == 1


# ===========================================================================
# L4 · 登出令牌策略（jti 撤销 + 中间件拒绝）
# ===========================================================================
def test_l4_token_revocation_store_memory():
    store = InMemoryTokenRevocationStore()
    assert store.is_revoked("jti-1") is False
    store.revoke("jti-1", 60)
    assert store.is_revoked("jti-1") is True
    # TTL 到期后自动失效
    store._data["jti-2"] = time.monotonic() - 1
    assert store.is_revoked("jti-2") is False


def _make_access_token(jti: str = "jti-logout-1", ttl: int = 300) -> str:
    settings = get_settings()
    claims = {
        "sub": "7", "org": 1, "role": "admin", "typ": "access",
        "jti": jti, "exp": int(time.time()) + ttl, "iat": int(time.time()),
    }
    return encode_hs256(claims, settings.auth_jwt_secret, algorithm=settings.auth_jwt_algorithm)


def test_l4_logout_revokes_current_access_token():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        token = _make_access_token("jti-logout-abc")
        assert is_token_revoked("jti-logout-abc") is False
        result = AuthService(s).logout(refresh_token=None, authorization=f"Bearer {token}")
        assert result["status"] == "logged_out"
        assert result["access_token_revoked"] is True
        assert is_token_revoked("jti-logout-abc") is True
    eng.dispose()


def test_l4_middleware_rejects_revoked_jti():
    app = FastAPI()
    app.add_middleware(AuthMiddleware)

    @app.get("/probe")
    def probe() -> dict:  # pragma: no cover - 简单探针
        return {"ok": True}

    client = TestClient(app)
    token = _make_access_token("jti-mw-1")
    # 未撤销：正常放行
    r = client.get("/probe", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    # 登出撤销 jti 后：中间件拒绝 401
    revoke_access_token("jti-mw-1", 300)
    r2 = client.get("/probe", headers={"Authorization": f"Bearer {token}"})
    assert r2.status_code == 401, r2.text
