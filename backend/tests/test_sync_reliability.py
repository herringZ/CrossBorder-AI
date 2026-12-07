"""P2.9-02/03/04 同步可靠性与数据正确性测试。

覆盖（验收要求：增量不漏（游标不早推）、重复同步不重复、缺失不误删、库存唯一快照、测试覆盖）：

商品 / SKU（TASK-02）
- 唯一约束（org + store + external_id / sku_key）DB 级强约束；
- 全量分页分批内存控制（详情批量 ≤ page_size）；
- 增量游标「数据落库且完整无错」后才推进；截断/出错不推进（不早推、不漏）；
- 重复同步不重复记录；
- 下架/删除安全对账：单次缺失不删，达阈值仅软删除（绝不物理删除），可复活。

订单（TASK-03）
- 时间窗 ≤15 天分片；状态映射（未知→UNKNOWN 且保留原值 order_status_raw）；
- 明细一致（详情收缩时清理陈旧明细，仅针对该订单）；PII 走既有脱敏机制。

库存（TASK-04）
- 唯一快照（非累加）；真实 0 如实存 0；缺失存 None（绝不伪装 0）；缺失不覆盖已有已知值；
- SKU 删除安全对账（单次缺失不删，达阈值软删除）；
- 低库存阈值（店铺默认 / SKU 覆盖 / 未设置不误判）。

真实 Shopee / 真实 MySQL8 / Redis = NOT VERIFIED（本机无凭证/无联网；本文件为 Mock 端到端）。
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.adapters.platforms.shopee.mock import MockShopeeClient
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
from app.models.inventory_threshold import InventoryThreshold
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.sync import SyncCursor
from app.models.user import User
from app.security.membership import membership_cache
from app.security.tenant import TenantContext
from app.services import low_stock
from app.services.catalog_sync import PII_MASK
from app.services.order_status import normalize_order_status
from app.services.sync_service import SyncService

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2
CRED_A, CRED_B = 9001, 9002

PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"


# ---------------------------------------------------------------------------
# 夹具（沿用 P2.8 同步测试风格：内存 SQLite + Mock 客户端）
# ---------------------------------------------------------------------------
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p29-rel-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p29-rel-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P29_NOT_REAL")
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
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9201", status=AccountStatus.CONNECTED),
                PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_P29_NOT_REAL",
                                   encryption_key_version=1, expires_at=now + timedelta(hours=1),
                                   rotated_at=now, status=AccountStatus.CONNECTED,
                                   scopes="product,order"),
                PlatformCredential(id=CRED_B, organization_id=ORG_B, platform_account_id=ACCT_B,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_P29_B_NOT_REAL",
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


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _svc(factory, mock, *, org=ORG_A, user=USER, role="admin") -> tuple[SyncService, Session]:
    s = factory()
    return SyncService(s, TenantContext(organization_id=org, user_id=user, role=role), client=mock), s


def _run(factory, mock, resource, *, job_type="full", scope=None) -> dict:
    svc, s = _svc(factory, mock)
    try:
        job, _ = svc.create_job(STORE_A, resource, job_type=job_type, scope=scope)
        return svc.run_job(job.id)
    finally:
        s.close()


def _count(factory, model) -> int:
    s = factory()
    try:
        return s.execute(select(func.count()).select_from(model)).scalar()
    finally:
        s.close()


def _cursor_value(factory, resource="products") -> str | None:
    s = factory()
    try:
        stmt = select(SyncCursor).where(
            SyncCursor.organization_id == ORG_A,
            SyncCursor.store_id == STORE_A,
            SyncCursor.resource == resource,
        )
        row = s.execute(stmt).scalars().first()
        return row.cursor_value if row else None
    finally:
        s.close()


def _seed_product_pages(mock, pages, *, avail=None, has_model=()) -> None:
    """按「页列表」构造商品分页与详情静态响应。avail: {item_id: available}（None 表示缺失）。"""
    mock.pages[PATH_ITEM_LIST] = [
        [{"item_id": i, "item_status": "NORMAL", "update_time": 1700000000 + i} for i in page]
        for page in pages
    ]
    all_ids = [i for page in pages for i in page]
    item_list = []
    for i in all_ids:
        entry = {
            "item_id": i,
            "item_name": f"P{i}",
            "item_sku": f"SKU{i}",
            "item_status": "NORMAL",
            "has_model": i in has_model,
        }
        if avail is not None and avail.get(i) is not None:
            entry["stock_info_v2"] = {"summary_info": {"total_available_stock": avail[i]}}
        item_list.append(entry)
    mock.static[PATH_ITEM_BASE] = {"item_list": item_list}


def _seed_orders(mock, *, order_status="READY_TO_SHIP", items=None) -> None:
    if items is None:
        items = [{"item_id": 1, "model_id": 11, "model_sku": "TS-RED",
                  "item_name": "T-Shirt", "quantity_purchased": 2}]
    mock.static[PATH_ORDER_LIST] = {
        "mock": True,
        "order_list": [{"order_sn": "SN1", "order_status": order_status}],
        "more": False,
    }
    mock.static[PATH_ORDER_DETAIL] = {
        "order_list": [{
            "order_sn": "SN1", "order_status": order_status, "currency": "TWD",
            "total_amount": 100.0, "create_time": 1700000000, "update_time": 1700000100,
            "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei 101"},
            "item_list": items,
        }]
    }


# ===========================================================================
# TASK-02 商品 / SKU
# ===========================================================================
def test_product_unique_constraint_db_level(factory, mock_client):
    """唯一约束（org + store + external_item_id）由 DB 强约束，重复写入抛 IntegrityError。"""
    _seed_product_pages(mock_client, [[1]])
    _run(factory, mock_client, "products")
    s = factory()
    try:
        s.add(CatalogProduct(organization_id=ORG_A, store_id=STORE_A,
                             platform=Platform.SHOPEE, external_item_id=1))
        with pytest.raises(IntegrityError):
            s.commit()
    finally:
        s.rollback()
        s.close()


def test_sku_unique_constraint_db_level(factory, mock_client):
    """SKU 唯一约束（org + store + sku_key）由 DB 强约束。"""
    _seed_product_pages(mock_client, [[1]], has_model=(1,))
    mock_client.static[PATH_MODEL_LIST] = {
        "model": [{"item_id": 1, "model_id": 11, "model_sku": "TS-RED", "model_status": "NORMAL",
                   "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 5}}}]
    }
    _run(factory, mock_client, "products")
    s = factory()
    try:
        product = s.execute(select(CatalogProduct)).scalars().first()
        s.add(CatalogProductSku(organization_id=ORG_A, store_id=STORE_A, product_id=product.id,
                                platform=Platform.SHOPEE, sku_key="1:11"))
        with pytest.raises(IntegrityError):
            s.commit()
    finally:
        s.rollback()
        s.close()


def test_full_pagination_detail_batch_within_page_size(factory, mock_client):
    """全量分页 + 分批内存控制：多页逐页拉取，详情批量 item_id_list 数量 ≤ page_size。"""
    _seed_product_pages(mock_client, [[1, 2], [3, 4], [5]], avail={1: 1, 2: 2, 3: 3, 4: 4, 5: 5})
    res = _run(factory, mock_client, "products", scope={"page_size": 2})
    assert res["status"] == "success", res
    assert _count(factory, CatalogProduct) == 5
    detail_calls = [c for c in mock_client.calls if c["api_path"] == PATH_ITEM_BASE]
    assert detail_calls, "应至少发起一次详情批量请求"
    for c in detail_calls:
        ids = [x for x in str(c["params"].get("item_id_list", "")).split(",") if x]
        assert len(ids) <= 2, f"详情批量 {len(ids)} 超过 page_size=2"


def test_cursor_not_advanced_on_truncation(factory, mock_client):
    """增量游标：截断（max_items 上限）时绝不推进游标（否则漏数据）。"""
    _seed_product_pages(mock_client, [[1, 2, 3]])
    res = _run(factory, mock_client, "products", job_type="incremental", scope={"max_items": 1})
    assert res["status"] == "partial_success", res
    assert res["stats"]["truncated"] is True
    assert _cursor_value(factory) is None, "截断时游标不应推进"


def test_cursor_advanced_after_clean_incremental_persisted(factory, mock_client):
    """增量游标：完整无错后才推进，且数据与游标同时落库（新会话可见）。"""
    _seed_product_pages(mock_client, [[1, 2], [3]])
    res = _run(factory, mock_client, "products", job_type="incremental")
    assert res["status"] == "success", res
    # 数据已持久化（新会话可见）
    assert _count(factory, CatalogProduct) == 3
    # 游标推进到最大 update_time（1700000003）
    assert _cursor_value(factory) == "1700000003"


def test_duplicate_sync_does_not_duplicate(factory, mock_client):
    """重复同步不重复：二次全量全部 update，不新增。"""
    _seed_product_pages(mock_client, [[1, 2]], avail={1: 5, 2: 3})
    _seed_orders(mock_client)
    _run(factory, mock_client, "products")
    _run(factory, mock_client, "orders")
    _run(factory, mock_client, "inventory")
    p_res = _run(factory, mock_client, "products")
    o_res = _run(factory, mock_client, "orders")
    i_res = _run(factory, mock_client, "inventory")
    assert p_res["stats"]["created"] == 0
    assert o_res["stats"]["created"] == 0
    assert i_res["stats"]["created"] == 0
    assert _count(factory, CatalogProduct) == 2
    assert _count(factory, CatalogOrder) == 1
    assert _count(factory, CatalogInventory) == 2


def test_product_single_missing_not_deleted(factory, mock_client):
    """下架/删除安全对账：单次全量缺失 -> 只累加计数，绝不删除/软删。"""
    _seed_product_pages(mock_client, [[1, 2]])
    _run(factory, mock_client, "products")
    # 第二次全量只返回 item 1（item 2 单次缺失）
    _seed_product_pages(mock_client, [[1]])
    _run(factory, mock_client, "products")
    s = factory()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2 is not None, "单次缺失不得删除商品行"
        assert p2.is_deleted is False, "单次缺失不得软删除"
        assert p2.missing_count == 1
        assert _count(factory, CatalogProduct) == 2
    finally:
        s.close()


def test_product_threshold_soft_delete_and_resurrect(factory, mock_client):
    """达阈值仅软删除（不物理删）；重新出现则复活（missing_count 归零、is_deleted=False）。"""
    _seed_product_pages(mock_client, [[1, 2]])
    _run(factory, mock_client, "products")
    # 连续 3 次全量缺失 item 2（默认阈值 3）
    for _ in range(3):
        _seed_product_pages(mock_client, [[1]])
        _run(factory, mock_client, "products")
    s = factory()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2 is not None, "软删除不得物理删除"
        assert p2.is_deleted is True
        assert p2.missing_count >= 3
        assert _count(factory, CatalogProduct) == 2
    finally:
        s.close()
    # 商品重新出现 -> 复活
    _seed_product_pages(mock_client, [[1, 2]])
    _run(factory, mock_client, "products")
    s = factory()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2.is_deleted is False and p2.missing_count == 0
    finally:
        s.close()


def test_incremental_does_not_reconcile_missing(factory, mock_client):
    """增量同步不得做删除对账（增量只覆盖变更子集，未出现不代表删除）。"""
    _seed_product_pages(mock_client, [[1, 2]])
    _run(factory, mock_client, "products", job_type="full")
    _seed_product_pages(mock_client, [[1]])  # 增量只返回变更的 item 1
    _run(factory, mock_client, "products", job_type="incremental")
    s = factory()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2 is not None and p2.is_deleted is False and p2.missing_count == 0
    finally:
        s.close()


# ===========================================================================
# TASK-03 订单
# ===========================================================================
def test_order_status_mapping_unit():
    """纯函数：已知状态原样大写；未知 -> UNKNOWN 保留原值；缺失 -> None。"""
    assert normalize_order_status("READY_TO_SHIP") == ("READY_TO_SHIP", "READY_TO_SHIP")
    assert normalize_order_status("ready_to_ship") == ("READY_TO_SHIP", "ready_to_ship")
    assert normalize_order_status("BRAND_NEW_STATUS") == ("UNKNOWN", "BRAND_NEW_STATUS")
    assert normalize_order_status(None) == (None, None)
    assert normalize_order_status("") == (None, "")


def test_order_unknown_status_preserves_raw(factory, mock_client):
    """订单状态未知 -> UNKNOWN，同时 order_status_raw 保留平台原值。"""
    _seed_orders(mock_client, order_status="BRAND_NEW_STATUS")
    _run(factory, mock_client, "orders")
    s = factory()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.order_status == "UNKNOWN"
        assert order.order_status_raw == "BRAND_NEW_STATUS"
    finally:
        s.close()


def test_order_known_status_mapping(factory, mock_client):
    """已知状态映射为规范值，raw 同步保留。"""
    _seed_orders(mock_client, order_status="READY_TO_SHIP")
    _run(factory, mock_client, "orders")
    s = factory()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.order_status == "READY_TO_SHIP"
        assert order.order_status_raw == "READY_TO_SHIP"
    finally:
        s.close()


def test_order_item_consistency_reconciles_stale(factory, mock_client):
    """明细一致：订单详情收缩时，陈旧明细被清理（仅针对该订单），且不重复。"""
    _seed_orders(mock_client, items=[
        {"item_id": 1, "model_id": 11, "model_sku": "A", "item_name": "A", "quantity_purchased": 1},
        {"item_id": 2, "model_id": 22, "model_sku": "B", "item_name": "B", "quantity_purchased": 2},
    ])
    _run(factory, mock_client, "orders")
    assert _count(factory, CatalogOrderItem) == 2
    # 第二次详情只剩 item 1
    _seed_orders(mock_client, items=[
        {"item_id": 1, "model_id": 11, "model_sku": "A", "item_name": "A", "quantity_purchased": 1},
    ])
    _run(factory, mock_client, "orders")
    assert _count(factory, CatalogOrderItem) == 1
    s = factory()
    try:
        it = s.execute(select(CatalogOrderItem)).scalars().first()
        assert it.external_item_id == 1
    finally:
        s.close()


def test_order_pii_masked_never_plaintext(factory, mock_client):
    """PII 走既有脱敏机制：仅存 ***MASKED***，绝无明文。"""
    _seed_orders(mock_client)
    _run(factory, mock_client, "orders")
    s = factory()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.buyer_name_masked == PII_MASK
        assert order.buyer_phone_masked == PII_MASK
        assert order.buyer_address_masked == PII_MASK
        assert "Alice" not in (order.buyer_name_masked or "")
        assert "0900000000" not in (order.buyer_phone_masked or "")
    finally:
        s.close()


def test_order_time_window_split_within_15_days(factory, mock_client):
    """订单时间窗 ≤15 天分片（30 天 -> 2 个窗口，每窗 ≤15 天）。"""
    _seed_orders(mock_client)
    now = int(time.time())
    res = _run(factory, mock_client, "orders", scope={"time_range_days": 30, "time_to": now})
    assert res["status"] == "success", res
    list_calls = [c for c in mock_client.calls if c["api_path"] == PATH_ORDER_LIST]
    assert len(list_calls) == 2
    for c in list_calls:
        span = int(c["params"]["time_to"]) - int(c["params"]["time_from"])
        assert span <= 15 * 24 * 3600


# ===========================================================================
# TASK-04 库存
# ===========================================================================
def test_inventory_unique_snapshot_not_accumulate(factory, mock_client):
    """唯一快照（非累加）：库存由 5 -> 3 替换为 3（不是 8），每 stock_key 仅 1 行。"""
    _seed_product_pages(mock_client, [[1]], avail={1: 5})
    _run(factory, mock_client, "inventory")
    assert _count(factory, CatalogInventory) == 1
    _seed_product_pages(mock_client, [[1]], avail={1: 3})
    _run(factory, mock_client, "inventory")
    s = factory()
    try:
        rows = s.execute(select(CatalogInventory)).scalars().all()
        assert len(rows) == 1
        assert rows[0].available == 3
    finally:
        s.close()


def test_inventory_explicit_zero_stored_as_zero(factory, mock_client):
    """真实 0（上游明确 total_available_stock=0）应如实存 0，不丢成 None。"""
    _seed_product_pages(mock_client, [[1]], avail={1: 0})
    _run(factory, mock_client, "inventory")
    s = factory()
    try:
        row = s.execute(select(CatalogInventory)).scalars().first()
        assert row.available == 0
    finally:
        s.close()


def test_inventory_missing_not_disguised_as_zero(factory, mock_client):
    """缺失（无 stock_info_v2）新建 -> available 为 None（绝不伪装成 0）。"""
    _seed_product_pages(mock_client, [[1]], avail={1: None})
    _run(factory, mock_client, "inventory")
    s = factory()
    try:
        row = s.execute(select(CatalogInventory)).scalars().first()
        assert row.available is None, "缺失不应写成 0"
    finally:
        s.close()


def test_inventory_missing_preserves_last_known(factory, mock_client):
    """缺失不覆盖已有已知值：5 -> 缺失 仍保留 5（既不写 0 也不清空）。"""
    _seed_product_pages(mock_client, [[1]], avail={1: 5})
    _run(factory, mock_client, "inventory")
    _seed_product_pages(mock_client, [[1]], avail={1: None})
    _run(factory, mock_client, "inventory")
    s = factory()
    try:
        row = s.execute(select(CatalogInventory)).scalars().first()
        assert row.available == 5, "缺失不应覆盖已有已知库存值"
    finally:
        s.close()


def test_inventory_sku_deleted_safe_reconcile(factory, mock_client):
    """SKU 删除安全对账：单次缺失不删；达阈值软删除（行保留，不物理删）。

    注：库存为整店快照，删除对账不依赖 job_type；此处用默认 incremental 验证真实调度场景。
    """
    _seed_product_pages(mock_client, [[1, 2]], avail={1: 5, 2: 3})
    _run(factory, mock_client, "inventory", job_type="incremental")
    assert _count(factory, CatalogInventory) == 2
    # item2 单次缺失（列表与库存都不再返回 item2）
    _seed_product_pages(mock_client, [[1]], avail={1: 5})
    _run(factory, mock_client, "inventory", job_type="incremental")
    s = factory()
    try:
        row2 = s.execute(select(CatalogInventory).where(CatalogInventory.external_item_id == 2)).scalars().first()
        assert row2 is not None and row2.is_deleted is False and row2.missing_count == 1
    finally:
        s.close()
    # 连续缺失达阈值 3 -> 软删除，但行仍在
    for _ in range(2):
        _seed_product_pages(mock_client, [[1]], avail={1: 5})
        _run(factory, mock_client, "inventory", job_type="incremental")
    s = factory()
    try:
        row2 = s.execute(select(CatalogInventory).where(CatalogInventory.external_item_id == 2)).scalars().first()
        assert row2 is not None, "软删除不得物理删除"
        assert row2.is_deleted is True
        assert _count(factory, CatalogInventory) == 2
    finally:
        s.close()


def test_low_stock_threshold_store_sku_and_unset(factory):
    """低库存阈值：店铺默认 / SKU 覆盖 / 未设置不误判。"""
    s = factory()
    try:
        # 未设置 -> None -> 不误判
        assert low_stock.resolve_threshold(s, ORG_A, STORE_A, "1:11") is None
        ev = low_stock.evaluate_inventory_row(s, ORG_A, STORE_A, "1:11", 1)
        assert ev["is_low_stock"] is False and ev["reason"] == "no_threshold"
        # 店铺默认阈值 5
        low_stock.set_threshold(s, ORG_A, STORE_A, scope_key=low_stock.STORE_SCOPE, threshold=5)
        s.commit()
        assert low_stock.resolve_threshold(s, ORG_A, STORE_A, "1:11") == 5
        assert low_stock.resolve_threshold(s, ORG_A, STORE_A, "9:99") == 5  # 任意 SKU 走店铺默认
        # SKU 覆盖阈值 10
        low_stock.set_threshold(s, ORG_A, STORE_A, scope_key="1:11", threshold=10)
        s.commit()
        assert low_stock.resolve_threshold(s, ORG_A, STORE_A, "1:11") == 10
        assert low_stock.resolve_threshold(s, ORG_A, STORE_A, "9:99") == 5  # 其它 SKU 仍店铺默认
        # 评估口径：available <= threshold 视为低
        assert low_stock.evaluate_low_stock(4, 5)["is_low_stock"] is True
        assert low_stock.evaluate_low_stock(5, 5)["is_low_stock"] is True
        assert low_stock.evaluate_low_stock(6, 5)["is_low_stock"] is False
        assert low_stock.evaluate_low_stock(None, 5)["reason"] == "no_available"
        assert low_stock.evaluate_low_stock(3, None)["is_low_stock"] is False
    finally:
        s.close()


def test_low_stock_threshold_isolated_per_store(factory):
    """阈值按店隔离：不同店配置互不影响（未配置店不误判）。"""
    s = factory()
    try:
        low_stock.set_threshold(s, ORG_A, STORE_A, scope_key=low_stock.STORE_SCOPE, threshold=5)
        s.commit()
        assert low_stock.resolve_threshold(s, ORG_A, STORE_A, "1:11") == 5
        # 另一个店未配置 -> None（不误判）
        assert low_stock.resolve_threshold(s, ORG_B, STORE_B, "1:11") is None
    finally:
        s.close()
