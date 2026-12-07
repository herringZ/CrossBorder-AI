"""TASK-01（P2.9）Shopee 真实调用链路证据：业务请求确经 ``HttpShopeeClient``。

本模块的目的（区别于既有工厂/HTTP 单测）：

- 既有 ``test_shopee_client_factory.py`` 只证明「工厂在 live 模式**返回** HttpShopeeClient」；
- 既有 ``test_shopee_http_client.py`` 从 **Adapter 层**驱动 ``HttpShopeeClient``。

本模块从**业务层**（``CatalogQueryService`` / ``SyncService``，即真实业务入口）出发，
注入一个**真实 ``HttpShopeeClient``**（底层用 ``RecordingTransport`` 假传输层，无网络），
断言：

1. 业务请求确实走到该 ``HttpShopeeClient`` 的 transport（请求构造发生在业务链内）；
2. 发出的 URL **带 Shop API 公共参数 + 正确 HMAC-SHA256 签名**（partner_id / timestamp /
   sign / access_token / shop_id + 业务参数），且签名可用官方算法在测试内**独立重算一致**；
3. 平台响应被**解析为 DTO 并落库**（商品/SKU/订单/明细/库存），响应解析正确；
4. 业务依赖 ``get_shopee_client`` 在 live 配置下**返回 HttpShopeeClient 且业务确实使用它**
   （不是"仅工厂返回"）。

说明（不伪造）：本模块使用**假传输层 + 合成响应 + MOCK 凭证**，不联网、不接触真实
Shopee。**真实 Shopee 联调 = NOT VERIFIED**（无真实 Partner 凭证/店铺授权）；本模块证明的是
"如果给了真实凭证，业务请求会经 HttpShopeeClient 以正确的签名/解析发出"的**链路正确性**，
不等价于真实联调成功。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  （注册全部元数据）
from app.adapters.platforms.shopee.config import ShopeeApiConfig
from app.adapters.platforms.shopee.factory import build_shopee_client
from app.adapters.platforms.shopee.http_client import (
    HttpShopeeClient,
    TransportResponse,
)
from app.adapters.platforms.shopee.mock import MockShopeeClient
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.adapters.platforms.shopee.signer import SHOP, build_base_string, sign
from app.api.biz_deps import get_shopee_client
from app.core.config import get_settings
from app.db.base import Base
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
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.tenant import TenantContext
from app.services.catalog_query_service import CatalogQueryService
from app.services.sync_service import SyncService

# --- ad-hoc 合成凭证（仅测试内存/DB；非真实）---
PARTNER_ID = "600001"
PARTNER_KEY = "MOCK_PARTNER_KEY_P28_NOT_REAL"
ACCESS_TOKEN = "MOCK_ACCESS_TOKEN_P28_NOT_REAL"
SHOP_ID = 9001

ORG_A = 1
USER = 7
STORE_A = 101
ACCT_A = 1
CRED_A = 9001

PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"


# ---------------------------------------------------------------------------
# 假传输层：按 api_path 返回合成官方包络，并记录真实发出的 URL/头/方法
# ---------------------------------------------------------------------------
def _envelope(response: dict, *, request_id: str = "SYNTH-RID") -> dict:
    return {"error": "", "message": "", "request_id": request_id, "response": response}


class RecordingTransport:
    """记录每次 HTTP 请求；按路径返回预置的官方响应包络（无网络）。"""

    def __init__(self, routes: dict[str, dict]) -> None:
        self._routes = dict(routes)
        self.requests: list[dict] = []

    def request(self, method, url, headers, timeout):  # noqa: ANN001
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers), "timeout": timeout}
        )
        path = urlparse(url).path
        payload = self._routes.get(path, _envelope({}))
        return TransportResponse(
            status_code=200,
            headers={"X-Request-Id": "SYNTH-RID"},
            body=json.dumps(payload).encode("utf-8"),
        )

    def paths(self) -> list[str]:
        return [urlparse(r["url"]).path for r in self.requests]


# ---------------------------------------------------------------------------
# 业务数据夹具（org / store / account / 加密凭证）
# ---------------------------------------------------------------------------
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p29-chain-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p29-chain-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", PARTNER_ID)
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
                User(id=USER, email="u@example.com"),
                OrganizationMember(
                    id=1,
                    organization_id=ORG_A,
                    user_id=USER,
                    role=MemberRole.ADMIN,
                    status=MemberStatus.ACTIVE,
                ),
                Store(
                    id=STORE_A,
                    organization_id=ORG_A,
                    platform=Platform.SHOPEE,
                    name="S A",
                    external_store_id=str(SHOP_ID),
                    region="TW",
                    status=StoreStatus.AUTHORIZED,
                    shop_type=ShopType.CROSS_BORDER,
                    merchant_id="81001",
                ),
                PlatformAccount(
                    id=ACCT_A,
                    organization_id=ORG_A,
                    store_id=STORE_A,
                    platform=Platform.SHOPEE,
                    account_type=AccountType.SHOP,
                    external_account_id=str(SHOP_ID),
                    status=AccountStatus.CONNECTED,
                ),
                PlatformCredential(
                    id=CRED_A,
                    organization_id=ORG_A,
                    platform_account_id=ACCT_A,
                    credential_type=CredentialType.ACCESS_TOKEN,
                    secret_value=ACCESS_TOKEN,
                    encryption_key_version=1,
                    expires_at=now + timedelta(hours=1),
                    rotated_at=now,
                    status=AccountStatus.CONNECTED,
                    scopes="product,order",
                ),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def _ctx() -> TenantContext:
    return TenantContext(organization_id=ORG_A, user_id=USER, role="admin")


# ---------------------------------------------------------------------------
# 合成响应路由（覆盖商品/SKU/订单/明细/库存）
# ---------------------------------------------------------------------------
def _product_routes() -> dict[str, dict]:
    return {
        PATH_ITEM_LIST: _envelope(
            {
                "item": [
                    {"item_id": 1, "item_status": "NORMAL", "update_time": 1700000000},
                    {"item_id": 2, "item_status": "NORMAL", "update_time": 1700000005},
                ],
                "has_next_page": False,
                "next_offset": 0,
                "total_count": 2,
            }
        ),
        PATH_ITEM_BASE: _envelope(
            {
                "item_list": [
                    {
                        "item_id": 1,
                        "item_name": "T-Shirt",
                        "item_sku": "TS",
                        "item_status": "NORMAL",
                        "has_model": True,
                        "category_id": 10,
                        "stock_info_v2": {
                            "summary_info": {
                                "total_available_stock": 5,
                                "total_reserved_stock": 1,
                            }
                        },
                    },
                    {
                        "item_id": 2,
                        "item_name": "Cap",
                        "item_sku": "CAP",
                        "item_status": "NORMAL",
                        "has_model": False,
                        "stock_info_v2": {"summary_info": {"total_available_stock": 3}},
                    },
                ]
            }
        ),
        PATH_MODEL_LIST: _envelope(
            {
                "tier_variation": [],
                "model": [
                    {
                        "item_id": 1,
                        "model_id": 11,
                        "model_sku": "TS-RED",
                        "model_status": "NORMAL",
                        "price_info": [],
                        "stock_info_v2": {"summary_info": {"total_available_stock": 5}},
                    }
                ],
            }
        ),
        PATH_ORDER_LIST: _envelope(
            {"order_list": [{"order_sn": "SN1", "order_status": "READY_TO_SHIP"}], "more": False}
        ),
        PATH_ORDER_DETAIL: _envelope(
            {
                "order_list": [
                    {
                        "order_sn": "SN1",
                        "order_status": "READY_TO_SHIP",
                        "currency": "TWD",
                        "total_amount": 100.0,
                        "create_time": 1700000000,
                        "update_time": 1700000100,
                        "recipient_address": {
                            "name": "Alice",
                            "phone": "0900000000",
                            "full_address": "Taipei 101",
                        },
                        "item_list": [
                            {
                                "item_id": 1,
                                "model_id": 11,
                                "model_sku": "TS-RED",
                                "item_name": "T-Shirt",
                                "quantity_purchased": 2,
                            }
                        ],
                    }
                ]
            }
        ),
    }


def _http_client(routes: dict[str, dict]) -> tuple[HttpShopeeClient, RecordingTransport]:
    transport = RecordingTransport(routes)
    client = HttpShopeeClient(
        config=ShopeeApiConfig(region="TW", environment="sandbox", base_url="https://api.test"),
        transport=transport,
    )
    return client, transport


# ---------------------------------------------------------------------------
# 签名断言：业务链发出的每个请求都必须是正确的 Shop API 签名
# ---------------------------------------------------------------------------
def _assert_signed_shop_request(req: dict, *, path: str, partner_id: int, partner_key: str,
                                access_token: str, shop_id: int) -> dict:
    assert req["method"] == "GET"
    assert req["headers"].get("Accept") == "application/json"
    parsed = urlparse(req["url"])
    assert parsed.path == path, f"请求路径应为 {path}，实际 {parsed.path}"
    q = parse_qs(parsed.query)
    for key in ("partner_id", "timestamp", "sign", "access_token", "shop_id"):
        assert key in q and q[key], f"缺少公共参数 {key}"
    assert q["partner_id"][0] == str(partner_id)
    assert q["access_token"][0] == access_token  # 凭证在服务端被正确解引用用于签名
    assert q["shop_id"][0] == str(shop_id)
    ts = int(q["timestamp"][0])
    # 用官方 base string 规则独立重算签名，必须与请求中的 sign 一致（证明签名正确）
    base = build_base_string(
        SHOP, partner_id, path, ts, access_token=access_token, shop_id=shop_id
    )
    expected = sign(partner_key, base)
    assert q["sign"][0] == expected, "签名与官方 HMAC-SHA256 重算不一致"
    assert len(q["sign"][0]) == 64
    return q


# ---------------------------------------------------------------------------
# 1) 业务依赖 get_shopee_client 在 live 下返回 HttpShopeeClient，且业务确实使用它
# ---------------------------------------------------------------------------
def test_business_dependency_returns_http_client_and_is_used(
    factory, engine, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SHOPEE_CLIENT_MODE", "live")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", PARTNER_ID)
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", PARTNER_KEY)
    get_settings.cache_clear()

    client = get_shopee_client()  # 默认业务依赖（真实接线）
    assert isinstance(client, HttpShopeeClient)
    assert not isinstance(client, MockShopeeClient)

    # 用假传输层避免真实网络；业务随后必须通过 **这个** HttpShopeeClient 发请求
    transport = RecordingTransport(
        {
            PATH_ITEM_LIST: _envelope(
                {"item": [{"item_id": 42, "item_status": "NORMAL", "update_time": 1700000000}],
                 "has_next_page": False, "total_count": 1}
            )
        }
    )
    client.transport = transport

    session = factory()
    try:
        svc = CatalogQueryService(session, _ctx(), client=client, registry=CapabilityRegistry())
        out = svc.list_products(STORE_A)
    finally:
        session.close()

    assert [i["item_id"] for i in out["items"]] == [42]
    assert transport.paths() == [PATH_ITEM_LIST], "业务请求未经过该 HttpShopeeClient 的传输层"
    _assert_signed_shop_request(
        transport.requests[0],
        path=PATH_ITEM_LIST,
        partner_id=int(PARTNER_ID),
        partner_key=PARTNER_KEY,
        access_token=ACCESS_TOKEN,
        shop_id=SHOP_ID,
    )


# ---------------------------------------------------------------------------
# 2) 商品只读业务查询经 HttpShopeeClient：请求构造 + 签名 + 响应解析
# ---------------------------------------------------------------------------
def test_catalog_query_products_goes_through_http_client(factory, engine):
    client, transport = _http_client(_product_routes())
    session = factory()
    try:
        svc = CatalogQueryService(session, _ctx(), client=client, registry=CapabilityRegistry())
        out = svc.list_products(STORE_A)
    finally:
        session.close()

    assert [i["item_id"] for i in out["items"]] == [1, 2]
    assert out["page"]["more"] is False
    assert transport.paths() == [PATH_ITEM_LIST]
    q = _assert_signed_shop_request(
        transport.requests[0],
        path=PATH_ITEM_LIST,
        partner_id=int(PARTNER_ID),
        partner_key=PARTNER_KEY,
        access_token=ACCESS_TOKEN,
        shop_id=SHOP_ID,
    )
    # 业务参数（来自 ProductListQuery）确已进入请求
    assert q["offset"][0] == "0"
    assert q["page_size"][0] == "20"
    assert q["item_status"][0] == "NORMAL"


# ---------------------------------------------------------------------------
# 3) 商品 / SKU 同步经 HttpShopeeClient：请求构造 + 签名 + 响应解析 + 落库
# ---------------------------------------------------------------------------
def test_product_sync_chain_through_http_client_persists(factory, engine):
    client, transport = _http_client(_product_routes())
    session = factory()
    try:
        svc = SyncService(session, _ctx(), client=client, registry=CapabilityRegistry())
        job, _ = svc.create_job(STORE_A, "products", job_type="full")
        res = svc.run_job(job.id)
    finally:
        session.close()

    assert res["status"] == "success", res
    # 落库：2 商品 + 1 SKU
    s = factory()
    try:
        assert s.execute(select(func.count()).select_from(CatalogProduct)).scalar() == 2
        assert s.execute(select(func.count()).select_from(CatalogProductSku)).scalar() == 1
        product = s.execute(
            select(CatalogProduct).where(CatalogProduct.external_item_id == 1)
        ).scalars().first()
        assert product.item_name == "T-Shirt"
        assert product.has_model is True
        assert product.item_sku == "TS"
    finally:
        s.close()

    # 请求构造：确实发出 get_item_list / get_item_base_info / get_model_list
    paths = transport.paths()
    assert PATH_ITEM_LIST in paths
    assert PATH_ITEM_BASE in paths
    assert PATH_MODEL_LIST in paths
    for req in transport.requests:
        _assert_signed_shop_request(
            req,
            path=urlparse(req["url"]).path,
            partner_id=int(PARTNER_ID),
            partner_key=PARTNER_KEY,
            access_token=ACCESS_TOKEN,
            shop_id=SHOP_ID,
        )


# ---------------------------------------------------------------------------
# 4) 订单同步经 HttpShopeeClient：响应解析 + 明细 + PII 脱敏落库
# ---------------------------------------------------------------------------
def test_order_sync_chain_through_http_client_persists_and_masks(factory, engine):
    client, transport = _http_client(_product_routes())
    session = factory()
    try:
        svc = SyncService(session, _ctx(), client=client, registry=CapabilityRegistry())
        job, _ = svc.create_job(STORE_A, "orders", job_type="full")
        res = svc.run_job(job.id)
    finally:
        session.close()

    assert res["status"] == "success", res
    s = factory()
    try:
        assert s.execute(select(func.count()).select_from(CatalogOrder)).scalar() == 1
        assert s.execute(select(func.count()).select_from(CatalogOrderItem)).scalar() == 1
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.external_order_sn == "SN1"
        assert order.currency == "TWD"
        # PII 明文绝不落库
        assert "Alice" not in (order.buyer_name_masked or "")
        assert "0900000000" not in (order.buyer_phone_masked or "")
    finally:
        s.close()

    paths = transport.paths()
    assert PATH_ORDER_LIST in paths and PATH_ORDER_DETAIL in paths
    # 订单时间窗 ≤15 天（契约 §2.4）
    for req in transport.requests:
        if urlparse(req["url"]).path == PATH_ORDER_LIST:
            q = parse_qs(urlparse(req["url"]).query)
            span = int(q["time_to"][0]) - int(q["time_from"][0])
            assert span <= 15 * 24 * 3600
    for req in transport.requests:
        _assert_signed_shop_request(
            req,
            path=urlparse(req["url"]).path,
            partner_id=int(PARTNER_ID),
            partner_key=PARTNER_KEY,
            access_token=ACCESS_TOKEN,
            shop_id=SHOP_ID,
        )


# ---------------------------------------------------------------------------
# 5) 库存同步经 HttpShopeeClient：响应解析 + 落库
# ---------------------------------------------------------------------------
def test_inventory_sync_chain_through_http_client_persists(factory, engine):
    client, transport = _http_client(_product_routes())
    session = factory()
    try:
        svc = SyncService(session, _ctx(), client=client, registry=CapabilityRegistry())
        job, _ = svc.create_job(STORE_A, "inventory", job_type="full")
        res = svc.run_job(job.id)
    finally:
        session.close()

    assert res["status"] == "success", res
    s = factory()
    try:
        rows = {
            r.external_item_id: r
            for r in s.execute(select(CatalogInventory)).scalars().all()
        }
        assert rows[1].available == 5 and rows[2].available == 3
    finally:
        s.close()

    paths = transport.paths()
    assert PATH_ITEM_LIST in paths and PATH_ITEM_BASE in paths
    for req in transport.requests:
        _assert_signed_shop_request(
            req,
            path=urlparse(req["url"]).path,
            partner_id=int(PARTNER_ID),
            partner_key=PARTNER_KEY,
            access_token=ACCESS_TOKEN,
            shop_id=SHOP_ID,
        )


# ---------------------------------------------------------------------------
# 6) build_shopee_client(mode=live) 产出的真实客户端可被业务链驱动（工厂→业务闭环）
# ---------------------------------------------------------------------------
def test_factory_live_client_drives_business_chain(factory, engine):
    from types import SimpleNamespace

    settings = SimpleNamespace(
        app_env="development",
        shopee_partner_id=PARTNER_ID,
        shopee_partner_key=PARTNER_KEY,
        shopee_client_mode="live",
    )
    transport = RecordingTransport(_product_routes())
    client = build_shopee_client(
        mode="live",
        settings=settings,
        config=ShopeeApiConfig(region="TW", environment="sandbox", base_url="https://api.test"),
        transport=transport,
    )
    assert isinstance(client, HttpShopeeClient)

    session = factory()
    try:
        svc = CatalogQueryService(session, _ctx(), client=client, registry=CapabilityRegistry())
        out = svc.list_products(STORE_A)
    finally:
        session.close()

    assert [i["item_id"] for i in out["items"]] == [1, 2]
    assert transport.paths() == [PATH_ITEM_LIST]
