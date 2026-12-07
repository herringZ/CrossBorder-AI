"""P2.8-03 商品/订单/库存只读同步：Service / Celery / Beat / API / 迁移 测试。

覆盖（验收要求）：
- 商品+SKU / 订单+明细 / 库存 落库与数据关系正确
- 幂等：重复执行不重复记录（外部 ID 唯一）
- 跨租户隔离：org B 看不到 org A 任务/数据；跨租户建任务 403
- Worker 复验：店铺归属被篡改 -> FAILED；凭证失效 -> FAILED
- 状态机 PENDING→RUNNING→SUCCESS / PARTIAL_SUCCESS / FAILED / CANCELLED
- 范围上限（max_items 截断 -> PARTIAL_SUCCESS）、订单时间窗 ≤15 天分页
- 失败重试（有上限）：瞬时限流重试后成功 / 重试耗尽失败
- 超时（timeout_seconds<=0 -> PARTIAL_SUCCESS，error=timeout）
- 去重（防重复任务）：PENDING/RUNNING 期间重复创建返回同一任务
- PII 脱敏：订单仅存脱敏占位，无明文
- API：创建/列/详情/执行/取消/读取本地镜像；viewer 禁写；跨租户 403
- Celery 任务 / Beat 调度扫描
- 迁移 0011 可升级/降级

真实 Shopee / 真实 MySQL8 / Redis / Celery Worker = NOT VERIFIED（本机无这些环境，Mock 跑通端到端）。
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.biz_deps import get_capability_registry, get_shopee_client
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.adapters.platforms.shopee.mock import MockShopeeClient, transient
from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType,
    StoreStatus,
    SyncJobStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.sync import SyncJob
from app.models.sync_config import SyncConfig
from app.models.user import User
from app.security.jwt import encode_hs256
from app.security.membership import membership_cache
from app.security.tenant import TenantAccessError, TenantContext
from app.services.catalog_sync import PII_MASK
from app.services.sync_service import SyncError, SyncJobNotFound, SyncService

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A, ORG_B = 1, 2
USER, VIEWER = 7, 8
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2
CRED_A, CRED_B = 9001, 9002

PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p28-sync-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p28-sync-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P28_NOT_REAL")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    now = datetime.utcnow()
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=USER, email="u@example.com"),
                User(id=VIEWER, email="v@example.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_A, user_id=VIEWER,
                                   role=MemberRole.VIEWER, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                      external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id="81001"),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                      external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.LOCAL),
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9201", status=AccountStatus.CONNECTED),
                PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_P28_NOT_REAL",
                                   encryption_key_version=1, expires_at=now + timedelta(hours=1),
                                   rotated_at=now, status=AccountStatus.CONNECTED,
                                   scopes="product,order"),
                PlatformCredential(id=CRED_B, organization_id=ORG_B, platform_account_id=ACCT_B,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_P28_B_NOT_REAL",
                                   encryption_key_version=1, expires_at=now + timedelta(hours=1),
                                   rotated_at=now, status=AccountStatus.CONNECTED,
                                   scopes="product,order"),
            ]
        )
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


@pytest.fixture()
def mock_client() -> MockShopeeClient:
    return MockShopeeClient()


@pytest.fixture()
def client(engine, mock_client, factory):
    def _override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_shopee_client] = lambda: mock_client
    app.dependency_overrides[get_capability_registry] = lambda: __import__(
        "app.adapters.platforms.shopee.registry", fromlist=["CapabilityRegistry"]
    ).CapabilityRegistry()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def token(org: int = ORG_A, user: int = USER) -> str:
    now = int(time.time())
    return encode_hs256({"sub": str(user), "org": org, "role": "admin", "iat": now, "exp": now + 600}, TEST_SECRET)


def hdr(org: int = ORG_A, user: int = USER) -> dict:
    return {"Authorization": f"Bearer {token(org, user)}"}


def _svc(factory, mock, *, org=ORG_A, user=USER, role="admin") -> tuple[SyncService, Session]:
    s = factory()
    return SyncService(s, TenantContext(organization_id=org, user_id=user, role=role), client=mock), s


def _count(factory, model) -> int:
    s = factory()
    try:
        return s.execute(select(func.count()).select_from(model)).scalar()
    finally:
        s.close()


def _seed_products(mock: MockShopeeClient) -> None:
    mock.pages[PATH_ITEM_LIST] = [[
        {"item_id": 1, "item_status": "NORMAL", "update_time": 1700000000},
        {"item_id": 2, "item_status": "NORMAL", "update_time": 1700000005},
    ]]
    mock.static[PATH_ITEM_BASE] = {
        "item_list": [
            {"item_id": 1, "item_name": "T-Shirt", "item_sku": "TS", "item_status": "NORMAL",
             "has_model": True, "category_id": 10,
             "stock_info_v2": {"summary_info": {"total_available_stock": 5, "total_reserved_stock": 1}}},
            {"item_id": 2, "item_name": "Cap", "item_sku": "CAP", "item_status": "NORMAL",
             "has_model": False,
             "stock_info_v2": {"summary_info": {"total_available_stock": 3}}},
        ]
    }
    mock.static[PATH_MODEL_LIST] = {
        "model": [
            {"item_id": 1, "model_id": 11, "model_sku": "TS-RED", "model_status": "NORMAL",
             "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 5}}},
        ]
    }


def _seed_orders(mock: MockShopeeClient) -> None:
    mock.static[PATH_ORDER_LIST] = {
        "mock": True,
        "order_list": [{"order_sn": "SN1", "order_status": "READY_TO_SHIP"}],
        "more": False,
    }
    mock.static[PATH_ORDER_DETAIL] = {
        "order_list": [{
            "order_sn": "SN1", "order_status": "READY_TO_SHIP", "currency": "TWD",
            "total_amount": 100.0, "create_time": 1700000000, "update_time": 1700000100,
            "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei 101"},
            "item_list": [{"item_id": 1, "model_id": 11, "model_sku": "TS-RED",
                           "item_name": "T-Shirt", "quantity_purchased": 2}],
        }]
    }


def _run(factory, mock, resource, *, org=ORG_A, job_type="full", scope=None):
    svc, s = _svc(factory, mock, org=org)
    try:
        job, dedup = svc.create_job(STORE_A, resource, job_type=job_type, scope=scope)
        job_id = job.id
        created_platform = job.platform
        res = svc.run_job(job_id)
        return res, job_id, created_platform, dedup
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 1) 商品 + SKU 落库
# ---------------------------------------------------------------------------
def test_full_product_sync_persists_products_and_skus(factory, mock_client):
    _seed_products(mock_client)
    res, job_id, platform, dedup = _run(factory, mock_client, "products")
    assert platform == Platform.SHOPEE
    assert res["status"] == "success", res
    assert res["attempts"] == 1
    assert res["started_at"] and res["finished_at"]
    # created 为「写入行数」：2 个商品 + 1 个 SKU = 3
    assert res["stats"]["created"] == 3
    assert _count(factory, CatalogProduct) == 2
    assert _count(factory, CatalogProductSku) == 1
    # 商品-SKU 关系正确
    s = factory()
    try:
        sku = s.execute(select(CatalogProductSku)).scalars().first()
        product = s.get(CatalogProduct, sku.product_id)
        assert product.external_item_id == 1
        assert sku.external_model_id == 11
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 2) 幂等：重复执行不重复记录
# ---------------------------------------------------------------------------
def test_idempotent_repeat_no_duplicates(factory, mock_client):
    _seed_products(mock_client)
    _run(factory, mock_client, "products")
    res2, _, _, _ = _run(factory, mock_client, "products")
    assert res2["status"] == "success"
    # 第二次应全部为 update（不新增）
    assert res2["stats"]["created"] == 0
    assert res2["stats"]["updated"] >= 2
    assert _count(factory, CatalogProduct) == 2
    assert _count(factory, CatalogProductSku) == 1


# ---------------------------------------------------------------------------
# 3) 订单 + 明细，PII 脱敏
# ---------------------------------------------------------------------------
def test_order_sync_persists_orders_items_and_masks_pii(factory, mock_client):
    _seed_orders(mock_client)
    res, _, _, _ = _run(factory, mock_client, "orders")
    assert res["status"] == "success", res
    assert _count(factory, CatalogOrder) == 1
    assert _count(factory, CatalogOrderItem) == 1
    s = factory()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.external_order_sn == "SN1"
        assert order.buyer_name_masked == PII_MASK
        assert order.buyer_phone_masked == PII_MASK
        assert order.buyer_address_masked == PII_MASK
        # 明文 PII 绝不应写库
        assert "Alice" not in (order.buyer_name_masked or "")
        assert "0900000000" not in (order.buyer_phone_masked or "")
        item = s.execute(select(CatalogOrderItem)).scalars().first()
        assert item.order_id == order.id
        assert item.quantity_purchased == 2
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 4) 库存（库存-SKU）
# ---------------------------------------------------------------------------
def test_inventory_sync_persists_inventory(factory, mock_client):
    _seed_products(mock_client)
    res, _, _, _ = _run(factory, mock_client, "inventory")
    assert res["status"] == "success", res
    assert _count(factory, CatalogInventory) == 2
    s = factory()
    try:
        rows = {r.external_item_id: r for r in s.execute(select(CatalogInventory)).scalars().all()}
        assert rows[1].available == 5
        assert rows[2].available == 3
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 5) 状态机 + 去重（防重复任务）
# ---------------------------------------------------------------------------
def test_status_pending_then_success_and_dedup(factory, mock_client):
    _seed_products(mock_client)
    svc, s = _svc(factory, mock_client)
    try:
        job1, d1 = svc.create_job(STORE_A, "products")
        assert job1.status == SyncJobStatus.PENDING
        # 未执行前重复创建 -> 去重返回同一任务
        job2, d2 = svc.create_job(STORE_A, "products")
        assert d2 is True and job1.id == job2.id
        res = svc.run_job(job1.id)
        assert res["status"] == "success"
        # 已结束 -> 再次创建为新任务
        job3, d3 = svc.create_job(STORE_A, "products")
        assert d3 is False and job3.id != job1.id
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 6) 跨租户隔离
# ---------------------------------------------------------------------------
def test_cross_tenant_isolation(factory, mock_client):
    _seed_products(mock_client)
    res, job_a, _, _ = _run(factory, mock_client, "products", org=ORG_A)
    assert res["status"] == "success"
    svc_b, s = _svc(factory, mock_client, org=ORG_B)
    try:
        # org B 看不到 org A 的任务
        with pytest.raises(SyncJobNotFound):
            svc_b.get_job(job_a)
        assert svc_b.list_jobs() == []
        # org B 不能对 org A 的店面创建任务（跨租户 403）
        with pytest.raises(TenantAccessError):
            svc_b.create_job(STORE_A, "products")
    finally:
        s.close()
    # org B 读取本地镜像也看不到 org A 数据
    svc_b2, s2 = _svc(factory, mock_client, org=ORG_B)
    try:
        with pytest.raises(TenantAccessError):
            svc_b2.list_synced(STORE_A, "products")
    finally:
        s2.close()


# ---------------------------------------------------------------------------
# 7) Worker 复验：店铺归属被篡改 / 凭证失效
# ---------------------------------------------------------------------------
def test_worker_reverify_store_ownership(factory, mock_client):
    _seed_products(mock_client)
    svc, s = _svc(factory, mock_client, org=ORG_A)
    try:
        job, _ = svc.create_job(STORE_A, "products")
        job_id = job.id
    finally:
        s.close()
    # 篡改店铺归属（模拟异常/越权数据），任务 org 仍为 A -> 复验失败
    s = factory()
    try:
        st = s.get(Store, STORE_A)
        st.organization_id = ORG_B
        s.commit()
    finally:
        s.close()
    svc2, s2 = _svc(factory, mock_client, org=ORG_A)
    try:
        res = svc2.run_job(job_id)
        assert res["status"] == "failed"
        assert "store_not_owned" in (res["error"] or "")
    finally:
        s2.close()


def test_worker_reverify_credential_invalid(factory, mock_client):
    _seed_products(mock_client)
    svc, s = _svc(factory, mock_client, org=ORG_A)
    try:
        job, _ = svc.create_job(STORE_A, "products")
        job_id = job.id
    finally:
        s.close()
    # 使凭证过期
    s = factory()
    try:
        cred = s.get(PlatformCredential, CRED_A)
        cred.expires_at = datetime.utcnow() - timedelta(hours=1)
        s.commit()
    finally:
        s.close()
    svc2, s2 = _svc(factory, mock_client, org=ORG_A)
    try:
        res = svc2.run_job(job_id)
        assert res["status"] == "failed"
        assert "Credential" in (res["error"] or "") or "credential" in (res["error"] or "")
    finally:
        s2.close()


# ---------------------------------------------------------------------------
# 8) 范围上限（max_items 截断 -> PARTIAL_SUCCESS）
# ---------------------------------------------------------------------------
def test_scope_max_items_truncation_partial(factory, mock_client):
    _seed_products(mock_client)
    res, _, _, _ = _run(factory, mock_client, "products", scope={"max_items": 1})
    assert res["status"] == "partial_success", res
    assert res["stats"]["truncated"] is True
    assert res["stats"]["fetched"] == 1
    assert _count(factory, CatalogProduct) == 1


# ---------------------------------------------------------------------------
# 9) 订单时间窗 ≤15 天分页
# ---------------------------------------------------------------------------
def test_order_time_window_split(factory, mock_client):
    _seed_orders(mock_client)
    now = int(time.time())
    res, _, _, _ = _run(factory, mock_client, "orders",
                        scope={"time_range_days": 30, "time_to": now})
    assert res["status"] == "success", res
    list_calls = [c for c in mock_client.calls if c["api_path"] == PATH_ORDER_LIST]
    assert len(list_calls) == 2  # 30 天 -> 两个 ≤15 天窗口
    for c in list_calls:
        span = int(c["params"]["time_to"]) - int(c["params"]["time_from"])
        assert span <= 15 * 24 * 3600


# ---------------------------------------------------------------------------
# 10) 失败重试（有上限）
# ---------------------------------------------------------------------------
def test_retry_then_success(factory, mock_client):
    _seed_products(mock_client)
    mock_client.fail_script[PATH_ITEM_LIST] = [transient(), transient()]
    res, _, _, _ = _run(factory, mock_client, "products")
    assert res["status"] == "success", res
    assert _count(factory, CatalogProduct) == 2


def test_retry_exhausted_fails(factory, mock_client):
    _seed_products(mock_client)
    mock_client.fail_script[PATH_ITEM_LIST] = [transient() for _ in range(30)]
    res, _, _, _ = _run(factory, mock_client, "products")
    assert res["status"] == "failed"
    assert res["error"]


# ---------------------------------------------------------------------------
# 11) 超时
# ---------------------------------------------------------------------------
def test_timeout_partial(factory, mock_client):
    _seed_products(mock_client)
    res, _, _, _ = _run(factory, mock_client, "products", scope={"timeout_seconds": 0})
    assert res["status"] == "partial_success", res
    assert "timeout" in (res["error"] or "")


# ---------------------------------------------------------------------------
# 12) 取消
# ---------------------------------------------------------------------------
def test_cancel_job(factory, mock_client):
    _seed_products(mock_client)
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(STORE_A, "products")
        cancelled = svc.cancel_job(job.id)
        assert cancelled.status == SyncJobStatus.CANCELLED
        # 已取消任务执行直接返回 cancelled，不再跑
        res = svc.run_job(job.id)
        assert res["status"] == "cancelled"
        # 再次取消终态任务 -> 报错
        with pytest.raises(SyncError):
            svc.cancel_job(job.id)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 13) API 端到端
# ---------------------------------------------------------------------------
def test_api_create_run_and_read(client, mock_client):
    _seed_products(mock_client)
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": STORE_A, "resources": ["products"], "run_immediately": True},
        headers=hdr(),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["items"][0]["status"] == "success", body
    assert body["items"][0]["platform"] == "shopee"

    r2 = client.get("/api/v1/sync/jobs", headers=hdr())
    assert r2.status_code == 200
    assert len(r2.json()["items"]) >= 1

    job_id = body["items"][0]["id"]
    r3 = client.get(f"/api/v1/sync/jobs/{job_id}", headers=hdr())
    assert r3.status_code == 200 and r3.json()["id"] == job_id

    r4 = client.get(f"/api/v1/sync/stores/{STORE_A}/synced/products", headers=hdr())
    assert r4.status_code == 200, r4.text
    assert len(r4.json()["items"]) == 2


def test_api_cross_tenant_forbidden(client, mock_client):
    _seed_products(mock_client)
    # org B 对 org A 店面创建任务 -> 403（TenantAccessError）
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": STORE_A, "resources": ["products"]},
        headers=hdr(org=ORG_B),
    )
    assert r.status_code == 403, r.text


def test_api_viewer_cannot_write(client, mock_client):
    _seed_products(mock_client)
    r = client.post(
        "/api/v1/sync/jobs",
        json={"store_id": STORE_A, "resources": ["products"]},
        headers=hdr(user=VIEWER),
    )
    assert r.status_code == 403, r.text
    # 读取允许
    r2 = client.get("/api/v1/sync/jobs", headers=hdr(user=VIEWER))
    assert r2.status_code == 200


# ---------------------------------------------------------------------------
# 14) Celery 任务执行 / Beat 调度扫描
# ---------------------------------------------------------------------------
def test_celery_task_executes_job(factory, mock_client, engine, monkeypatch):
    _seed_products(mock_client)
    # 先在库中创建任务
    svc, s = _svc(factory, mock_client, org=ORG_A)
    try:
        job, _ = svc.create_job(STORE_A, "products")
        job_id = job.id
    finally:
        s.close()

    import app.db.session as db_session
    import app.adapters.platforms.shopee.factory as factory_mod
    from app.tasks.catalog_sync import run_catalog_sync

    monkeypatch.setattr(db_session, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
    monkeypatch.setattr(factory_mod, "build_shopee_client", lambda: mock_client)

    result = run_catalog_sync.apply(args=(job_id, ORG_B)).get()  # 消息 org 故意错，验证不采信
    assert result["status"] == "success", result
    assert result["organization_mismatch"] is True
    assert _count(factory, CatalogProduct) == 2


def test_scheduler_run_due(factory, mock_client, engine, monkeypatch):
    _seed_products(mock_client)
    # 建一个到期配置
    svc, s = _svc(factory, mock_client, org=ORG_A)
    try:
        cfg = svc.upsert_config(STORE_A, "products", enabled=True, interval_minutes=60)
        cfg.next_run_at = datetime.utcnow() - timedelta(minutes=1)
        svc.session.commit()
    finally:
        s.close()

    import app.db.session as db_session
    import app.adapters.platforms.shopee.factory as factory_mod
    from app.tasks.sync_scheduler import run_due_syncs

    monkeypatch.setattr(db_session, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
    monkeypatch.setattr(factory_mod, "build_shopee_client", lambda: mock_client)

    out = run_due_syncs.apply().get()
    assert out["executed"] >= 1, out
    assert _count(factory, CatalogProduct) == 2


# ---------------------------------------------------------------------------
# 15) 迁移 0011 可升级 / 降级
# ---------------------------------------------------------------------------
def test_migration_0011_upgrade_downgrade(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    from alembic import command
    from alembic.config import Config

    db_path = tmp_path / "mig.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", "unit-test-pairing-code-pepper")
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", "unit-test-device-credential-pepper")
    get_settings.cache_clear()

    backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config()
    cfg.set_main_option("script_location", os.path.join(backend_root, "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    def _tables() -> set[str]:
        con = sqlite3.connect(str(db_path))
        try:
            return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        finally:
            con.close()

    def _cols(table: str) -> set[str]:
        con = sqlite3.connect(str(db_path))
        try:
            return {r[1] for r in con.execute(f"pragma table_info({table})")}
        finally:
            con.close()

    command.upgrade(cfg, "head")
    names_up = _tables()
    assert {
        "shopee_products", "shopee_product_skus", "shopee_orders",
        "shopee_order_items", "shopee_inventory",
    }.issubset(names_up)
    assert {"platform", "scope"}.issubset(_cols("sync_jobs"))

    command.downgrade(cfg, "0010_web_identity")
    names_down = _tables()
    assert not ({"shopee_products", "shopee_product_skus", "shopee_orders",
                 "shopee_order_items", "shopee_inventory"} & names_down)
    assert not ({"platform", "scope"} & _cols("sync_jobs"))
    get_settings.cache_clear()
