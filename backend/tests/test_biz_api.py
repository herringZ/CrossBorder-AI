"""P2.6-BIZ：商品 / 订单 / 库存只读 REST API 测试（合成数据，内存 SQLite + Mock 客户端）。

覆盖（任务验收要求）：
- 正常查 / 分页 / 状态筛选 / 名称或 ID 过滤 / 店铺维度
- 订单时间窗（≤15 天；超限 422）与默认最近 15 天
- 店铺不存在 404 / 跨租户 403 / 店铺未授权 409
- ID 越权：商品/订单/SKU 均绑定到 store 授权上下文，跨店/不存在 -> 404，不串店
- 凭证失效 401 / 能力未授予 403 / 未验证 403 / 禁用 403
- 上游限流 429 / 超时 503（Adapter 错误映射）
- PII 默认脱敏 / Secret 不泄露
- 只读：写方法（POST/PUT/DELETE）不在业务路由内 -> 405（禁止 Phase 3 写能力）

真实 Shopee Open Platform / 真实 MySQL8 / Redis = NOT VERIFIED（本机无 Docker）。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.biz_deps import get_capability_registry, get_shopee_client
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.adapters.platforms.shopee.mock import MockShopeeClient, rate_limit, transient
from app.adapters.platforms.shopee.models import Capability, VerificationStatus
from app.adapters.platforms.shopee.registry import CapabilityMeta, CapabilityRegistry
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
PARTNER_ID = 600001
PARTNER_KEY = "MOCK_PARTNER_KEY_P26_BIZ_NOT_REAL"
ACCESS_TOKEN = "MOCK_ACCESS_TOKEN_P26_BIZ_NOT_REAL"

ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
STORE_NOAUTH, STORE_SCOPE = 102, 103
ACCT_A, ACCT_B, ACCT_SCOPE = 1, 2, 3
CRED_A, CRED_SCOPE = 9001, 9003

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
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p26-biz-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p26-biz-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", str(PARTNER_ID))
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", PARTNER_KEY)
    get_settings.cache_clear()

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    now = datetime.utcnow()
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=USER, email="u@example.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                      external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id="81001"),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                      external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.LOCAL),
                # 已授权状态但无平台账号/凭证 -> 店铺未授权 409
                Store(id=STORE_NOAUTH, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="S NoAuth", external_store_id="9002", region="TW",
                      status=StoreStatus.AUTHORIZED, shop_type=ShopType.LOCAL),
                # 能力受限店铺（缺 order 权限）
                Store(id=STORE_SCOPE, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="S Scope", external_store_id="9003", region="TW",
                      status=StoreStatus.AUTHORIZED, shop_type=ShopType.LOCAL),
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9201", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_SCOPE, organization_id=ORG_A, store_id=STORE_SCOPE,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9003", status=AccountStatus.CONNECTED),
                PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=1), rotated_at=now,
                                   status=AccountStatus.CONNECTED,
                                   scopes="product,order,logistics"),
                PlatformCredential(id=CRED_SCOPE, organization_id=ORG_A,
                                   platform_account_id=ACCT_SCOPE,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_SCOPE_NOT_REAL",
                                   encryption_key_version=1,
                                   expires_at=now + timedelta(hours=1), rotated_at=now,
                                   status=AccountStatus.CONNECTED,
                                   scopes="product,logistics"),
            ]
        )
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def mock_client() -> MockShopeeClient:
    return MockShopeeClient()


@pytest.fixture()
def registry() -> CapabilityRegistry:
    return CapabilityRegistry()


@pytest.fixture()
def client(engine, mock_client: MockShopeeClient, registry: CapabilityRegistry):
    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_shopee_client] = lambda: mock_client
    app.dependency_overrides[get_capability_registry] = lambda: registry
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def token(org: int = ORG_A, user: int = USER, role: str = "admin") -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + 600},
        TEST_SECRET,
    )


def hdr(org: int = ORG_A) -> dict:
    return {"Authorization": f"Bearer {token(org)}"}


def _seed_product_mock(mock: MockShopeeClient) -> None:
    mock.pages[PATH_ITEM_LIST] = [
        [{"item_id": 1, "item_status": "NORMAL"}, {"item_id": 2, "item_status": "NORMAL"}],
        [{"item_id": 3, "item_status": "NORMAL"}],
    ]
    mock.static[PATH_ITEM_BASE] = {
        "item_list": [
            {"item_id": 1, "item_name": "T-Shirt", "item_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 5,
                                                "total_reserved_stock": 1}}},
            {"item_id": 2, "item_name": "Cap", "item_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 3}}},
            {"item_id": 3, "item_name": "Mug", "item_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 0}}},
        ]
    }


def _seed_order_mock(mock: MockShopeeClient) -> None:
    mock.static[PATH_ORDER_LIST] = {
        "mock": True,
        "order_list": [
            {"order_sn": "SN1", "order_status": "READY_TO_SHIP"},
            {"order_sn": "SN2", "order_status": "COMPLETED"},
        ],
        "more": False,
    }
    mock.static[PATH_ORDER_DETAIL] = {
        "order_list": [
            {
                "order_sn": "SN1",
                "order_status": "READY_TO_SHIP",
                "currency": "TWD",
                "total_amount": 100.0,
                "create_time": 1700000000,
                "update_time": 1700000100,
                "recipient_address": {"name": "Alice", "phone": "0900000000",
                                      "full_address": "Taipei 101"},
                "item_list": [{"item_id": 1, "item_name": "T-Shirt",
                               "quantity_purchased": 2}],
            }
        ]
    }


def _base(store_id: int) -> str:
    return f"/api/v1/stores/{store_id}"


# ---------------------------------------------------------------------------
# 商品
# ---------------------------------------------------------------------------
def test_products_list_and_pagination(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/products?page_size=2&offset=0", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["item_id"] for i in body["items"]] == [1, 2]
    assert body["page"]["more"] is True
    assert body["page"]["next_offset"] == 2
    assert body["page"]["mock"] is True

    r2 = client.get(f"{_base(STORE_A)}/products?page_size=2&offset=2", headers=hdr())
    body2 = r2.json()
    assert [i["item_id"] for i in body2["items"]] == [3]
    assert body2["page"]["more"] is False


def test_products_status_filter_passed_to_adapter(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/products?item_status=BANNED", headers=hdr())
    assert r.status_code == 200, r.text
    list_calls = [c for c in mock_client.calls if c["api_path"] == PATH_ITEM_LIST]
    assert list_calls and list_calls[-1]["params"]["item_status"] == "BANNED"


def test_products_item_id_filter(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/products?item_id=2", headers=hdr())
    assert r.status_code == 200, r.text
    assert [i["item_id"] for i in r.json()["items"]] == [2]


def test_products_keyword_name_filter(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/products?keyword=shirt", headers=hdr())
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["item_id"] for i in items] == [1]
    assert items[0]["item_name"] == "T-Shirt"


def test_products_page_size_validation(client: TestClient) -> None:
    r = client.get(f"{_base(STORE_A)}/products?page_size=101", headers=hdr())
    assert r.status_code == 422


def test_product_detail(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/products/1", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["item_id"] == 1
    assert body["item_name"] == "T-Shirt"
    assert body["stock_info_v2"]["summary_info"]["total_available_stock"] == 5


def test_product_detail_not_found_404(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/products/999999", headers=hdr())
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# 订单
# ---------------------------------------------------------------------------
def test_orders_list_within_window(client: TestClient, mock_client) -> None:
    _seed_order_mock(mock_client)
    now = int(time.time())
    r = client.get(
        f"{_base(STORE_A)}/orders?time_range_field=create_time&time_from={now - 3600}&time_to={now}",
        headers=hdr(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert [o["order_sn"] for o in body["items"]] == ["SN1", "SN2"]
    assert body["page"]["mock"] is True


def test_orders_time_range_over_15_days_422(client: TestClient, mock_client) -> None:
    _seed_order_mock(mock_client)
    r = client.get(
        f"{_base(STORE_A)}/orders?time_from=0&time_to={16 * 24 * 3600}",
        headers=hdr(),
    )
    assert r.status_code == 422, r.text


def test_order_detail_pii_masked(client: TestClient, mock_client) -> None:
    _seed_order_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/orders/SN1", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order_sn"] == "SN1"
    addr = body["recipient_address"]
    assert addr is not None and addr["masked"] is True
    assert addr["name"] == "***MASKED***"
    # 明文 PII 绝不出现在响应体
    text = r.text
    assert "Alice" not in text and "0900000000" not in text


def test_order_detail_not_found_404(client: TestClient, mock_client) -> None:
    _seed_order_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/orders/SN-DOES-NOT-EXIST", headers=hdr())
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# 库存
# ---------------------------------------------------------------------------
def test_inventory_list(client: TestClient, mock_client) -> None:
    # MockClient 静态响应不按 item_id_list 过滤；这里让静态 item_list 与本页 item_ids([1,2]) 一致。
    mock_client.pages[PATH_ITEM_LIST] = [
        [{"item_id": 1, "item_status": "NORMAL"}, {"item_id": 2, "item_status": "NORMAL"}],
        [{"item_id": 3, "item_status": "NORMAL"}],
    ]
    mock_client.static[PATH_ITEM_BASE] = {
        "item_list": [
            {"item_id": 1, "item_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 5,
                                                "total_reserved_stock": 1}}},
            {"item_id": 2, "item_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 3}}},
        ]
    }
    r = client.get(f"{_base(STORE_A)}/inventory?page_size=2", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["item_id"] for i in body["items"]] == [1, 2]
    assert body["items"][0]["available"] == 5
    assert body["page"]["more"] is True


def test_inventory_item(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    r = client.get(f"{_base(STORE_A)}/inventory/1", headers=hdr())
    assert r.status_code == 200, r.text
    assert r.json()["item_id"] == 1


def test_inventory_by_sku_and_not_found(client: TestClient, mock_client) -> None:
    mock_client.static[PATH_MODEL_LIST] = {
        "model": [
            {"item_id": 1, "model_id": 9, "model_sku": "SKU-A", "model_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 4,
                                                "total_reserved_stock": 1}}}
        ]
    }
    r = client.get(f"{_base(STORE_A)}/inventory/sku/SKU-A", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model_id"] == 9 and body["available"] == 4

    r2 = client.get(f"{_base(STORE_A)}/inventory/sku/SKU-MISSING", headers=hdr())
    assert r2.status_code == 404, r2.text


# ---------------------------------------------------------------------------
# 多租户 / 越权 / 店铺状态
# ---------------------------------------------------------------------------
def test_store_not_found_404(client: TestClient) -> None:
    r = client.get(f"{_base(999999)}/products", headers=hdr())
    assert r.status_code == 404, r.text


def test_cross_tenant_store_forbidden_403(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    # org B token 访问 org A 的店 -> 403（TenantAccessError）
    r = client.get(f"{_base(STORE_A)}/products", headers=hdr(ORG_B))
    assert r.status_code == 403, r.text


def test_store_not_authorized_409(client: TestClient) -> None:
    # 已授权状态但无平台账号/凭证 -> 409 store_not_authorized
    r = client.get(f"{_base(STORE_NOAUTH)}/products", headers=hdr())
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "store_not_authorized"


def test_capability_not_granted_order_403(client: TestClient, mock_client) -> None:
    # STORE_SCOPE 凭证 scopes 不含 order -> 订单能力未授予，fail-closed 403
    now = int(time.time())
    r = client.get(
        f"{_base(STORE_SCOPE)}/orders?time_from={now - 3600}&time_to={now}", headers=hdr()
    )
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "capability_not_supported"


def _unverify(registry: CapabilityRegistry, cap: Capability) -> None:
    meta = registry.get(cap)
    registry.matrix[cap] = CapabilityMeta(
        capability=meta.capability,
        shop_types=meta.shop_types,
        regions=meta.regions,
        required_scopes=meta.required_scopes,
        required_credentials=meta.required_credentials,
        verification_status=VerificationStatus.UNVERIFIED,
        enabled=True,
    )


def _disable(registry: CapabilityRegistry, cap: Capability) -> None:
    meta = registry.get(cap)
    registry.matrix[cap] = CapabilityMeta(
        capability=meta.capability,
        shop_types=meta.shop_types,
        regions=meta.regions,
        required_scopes=meta.required_scopes,
        required_credentials=meta.required_credentials,
        verification_status=meta.verification_status,
        enabled=False,
    )


def test_capability_unverified_403(client: TestClient, mock_client, registry) -> None:
    _unverify(registry, Capability.INVENTORY_READ)
    r = client.get(f"{_base(STORE_A)}/inventory/1", headers=hdr())
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "capability_not_supported"


def test_capability_disabled_403(client: TestClient, mock_client, registry) -> None:
    _disable(registry, Capability.ORDER_READ)
    now = int(time.time())
    r = client.get(
        f"{_base(STORE_A)}/orders?time_from={now - 3600}&time_to={now}", headers=hdr()
    )
    assert r.status_code == 403, r.text


def test_credential_revoked_401(client: TestClient, engine, mock_client) -> None:
    _seed_product_mock(mock_client)
    # 撤销凭证后读取 -> 401 credential_unavailable（fail-closed）
    with Session(engine) as s:
        cred = s.get(PlatformCredential, CRED_A)
        cred.status = AccountStatus.REVOKED
        s.commit()
    r = client.get(f"{_base(STORE_A)}/products", headers=hdr())
    assert r.status_code == 401, r.text
    assert r.json()["code"] == "credential_unavailable"


# ---------------------------------------------------------------------------
# 上游限流 / 超时（Adapter 错误映射）
# ---------------------------------------------------------------------------
def test_upstream_rate_limit_429(client: TestClient, mock_client) -> None:
    mock_client.fail_script[PATH_ITEM_LIST] = [rate_limit() for _ in range(5)]
    r = client.get(f"{_base(STORE_A)}/products", headers=hdr())
    assert r.status_code == 429, r.text
    assert r.json()["code"] == "rate_limited"


def test_upstream_timeout_503(client: TestClient, mock_client) -> None:
    mock_client.fail_script[PATH_ITEM_LIST] = [transient() for _ in range(5)]
    r = client.get(f"{_base(STORE_A)}/products", headers=hdr())
    assert r.status_code == 503, r.text
    assert r.json()["code"] == "upstream_unavailable"


# ---------------------------------------------------------------------------
# 安全：Secret 不泄露 / 只读
# ---------------------------------------------------------------------------
def test_no_secret_leak_in_responses(client: TestClient, mock_client) -> None:
    _seed_product_mock(mock_client)
    _seed_order_mock(mock_client)
    blob = ""
    for path in (
        f"{_base(STORE_A)}/products",
        f"{_base(STORE_A)}/products/1",
        f"{_base(STORE_A)}/orders/SN1",
    ):
        resp = client.get(path, headers=hdr())
        assert resp.status_code == 200, resp.text
        blob += resp.text
    assert PARTNER_KEY not in blob
    assert ACCESS_TOKEN not in blob
    assert "MOCK_ACCESS_TOKEN" not in blob


def test_write_methods_absent(client: TestClient) -> None:
    # 只读：业务路由仅提供 GET；写方法不存在 -> 405（禁止 Phase 3 写能力）
    for method in ("post", "put", "delete", "patch"):
        resp = getattr(client, method)(f"{_base(STORE_A)}/products", headers=hdr())
        assert resp.status_code == 405, f"{method}: {resp.status_code}"


def test_products_require_auth_401(client: TestClient) -> None:
    r = client.get(f"{_base(STORE_A)}/products")
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# P2.7-003 安全整改：L1（scopes 空不回退 env + 四集合求交）/ L2（不返回内部主键）/ L3（package_list 白名单）
# ---------------------------------------------------------------------------
def test_l1_empty_scopes_fail_closed_ignores_env(
    client: TestClient, engine, mock_client: MockShopeeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L1：credential.scopes 为空 -> 能力 fail-closed；**不得**回退全局 env 权限。"""
    _seed_product_mock(mock_client)
    now = datetime.utcnow()
    with Session(engine) as s:
        s.add(Store(id=104, organization_id=ORG_A, platform=Platform.SHOPEE, name="S Empty",
                    external_store_id="9004", region="TW", status=StoreStatus.AUTHORIZED,
                    shop_type=ShopType.LOCAL))
        s.add(PlatformAccount(id=4, organization_id=ORG_A, store_id=104, platform=Platform.SHOPEE,
                              account_type=AccountType.SHOP, external_account_id="9004",
                              status=AccountStatus.CONNECTED))
        s.add(PlatformCredential(id=9004, organization_id=ORG_A, platform_account_id=4,
                                 credential_type=CredentialType.ACCESS_TOKEN,
                                 secret_value="MOCK_EMPTY_SCOPE_TOKEN_NOT_REAL",
                                 encryption_key_version=1, expires_at=now + timedelta(hours=1),
                                 rotated_at=now, status=AccountStatus.CONNECTED, scopes=""))
        s.commit()
    # 显式设置全局 env 权限，验证也不生效（L1 已删除 env 回退）
    monkeypatch.setenv("SHOPEE_GRANTED_APP_PERMISSIONS", "product,order,logistics")
    r = client.get(f"{_base(104)}/products", headers=hdr())
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "capability_not_supported"


def test_l1_four_set_intersection_unit() -> None:
    """L1 纯函数：能力 = 平台支持 ∩ 店铺快照 ∩ 组织授权 ∩ 系统启用。"""
    from app.adapters.platforms.shopee.models import ShopType as AdapterShopType
    from app.services.shopee_biz_access import compute_effective_capabilities

    reg = CapabilityRegistry()
    full = frozenset({"product", "order", "logistics"})
    eff = compute_effective_capabilities(reg, AdapterShopType.LOCAL, "TW", full)
    assert {Capability.PRODUCT_READ, Capability.ORDER_READ, Capability.INVENTORY_READ} <= eff
    assert Capability.PRODUCT_WRITE not in eff  # 系统启用(disabled) 维度 fail-closed
    # 店铺快照缺 order -> ORDER_READ 不授予（店铺快照维度）
    eff2 = compute_effective_capabilities(reg, AdapterShopType.LOCAL, "TW", frozenset({"product"}))
    assert Capability.ORDER_READ not in eff2 and Capability.PRODUCT_READ in eff2
    # 组织未授权 -> 空集（组织授权维度）
    assert compute_effective_capabilities(
        reg, AdapterShopType.LOCAL, "TW", full, store_authorized=False
    ) == frozenset()
    # 系统停用 -> 空集（系统启用维度）
    assert compute_effective_capabilities(
        reg, AdapterShopType.LOCAL, "TW", full, system_enabled=False
    ) == frozenset()
    # 空快照(无 scopes) -> 空集，绝不回退 env（fail-closed）
    assert compute_effective_capabilities(reg, AdapterShopType.LOCAL, "TW", frozenset()) == frozenset()


def test_l2_store_list_no_organization_id(client: TestClient) -> None:
    """L2：/api/v1/stores 默认不返回内部 organization_id（MCP 复用之，最小暴露）。"""
    r = client.get("/api/v1/stores", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] >= 1
    for item in body["items"]:
        assert "organization_id" not in item
        assert "credential_id" not in item


def test_l3_package_list_projected_and_sensitive_redacted(
    client: TestClient, mock_client: MockShopeeClient
) -> None:
    """L3：订单 package_list 白名单投影；面单/追踪/买家/收件等敏感字段不得透传。"""
    mock_client.static[PATH_ORDER_DETAIL] = {
        "order_list": [{
            "order_sn": "SNX", "order_status": "READY_TO_SHIP",
            "package_list": [{
                "package_number": "PKG-1",
                "logistics_status": "LOGISTICS_PICKUP_DONE",
                "shipping_carrier": "SPX",
                # 以下敏感字段必须被白名单投影丢弃（不透传原始 dict）
                "tracking_number": "TRK-SECRET-123",
                "shipping_label_url": "https://secret/label.pdf",
                "buyer_phone": "0900000000",
                "recipient_address": {"name": "Alice", "phone": "0900000000"},
                "item_list": [{"item_id": 1, "model_id": 2, "quantity": 3,
                               "item_name": "T-Shirt", "buyer_note": "secret note"}],
            }],
        }]
    }
    r = client.get(f"{_base(STORE_A)}/orders/SNX", headers=hdr())
    assert r.status_code == 200, r.text
    pl = r.json()["package_list"]
    assert len(pl) == 1
    pkg = pl[0]
    assert pkg["package_number"] == "PKG-1"
    assert pkg["logistics_status"] == "LOGISTICS_PICKUP_DONE"
    for forbidden in ("tracking_number", "shipping_label_url", "buyer_phone", "recipient_address"):
        assert forbidden not in pkg
    assert pkg["item_list"][0]["item_id"] == 1 and pkg["item_list"][0]["quantity"] == 3
    assert "buyer_note" not in pkg["item_list"][0]
    # 全响应体不得出现敏感明文（面单/追踪号/买家电话/姓名/私密备注）
    text = r.text
    for secret in ("TRK-SECRET-123", "secret/label.pdf", "0900000000", "Alice", "secret note"):
        assert secret not in text
