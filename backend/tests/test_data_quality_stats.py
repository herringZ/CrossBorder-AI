"""P2.9-06 数据质量（对账 + 规则）与业务统计 API 测试。

覆盖验收「统计正确 + 对账」：
- 任务级对账守恒（platform_returned == created + updated + unchanged + failed）。
- 数据质量规则：健康数据全通过；负库存/孤儿 SKU -> failed；软删除 -> 观测告警。
- 业务统计：商品/SKU/订单/状态分布/**金额按币种隔离**/低库存（阈值）/同步失败数/最近同步。
- 统计 API 端点函数（overview/products/orders/low-stock/sync/data-quality）租户隔离。

真实平台/MVP SQL 数据 = Mock 本地镜像（真实 Shopee = NOT VERIFIED）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api import stats as stats_api
from app.db.base import Base
from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.enums import (
    Platform,
    StoreStatus,
    SyncJobStatus,
    SyncJobType,
    SyncResource,
)
from app.models.inventory_threshold import InventoryThreshold
from app.models.organization import Organization
from app.models.store import Store
from app.models.sync import SyncJob
from app.security.tenant import TenantContext
from app.services.business_stats import BusinessStatsService
from app.services.data_quality import (
    build_reconciliation,
    evaluate_data_quality,
    reconciliation_from_result,
)

ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201
USER = 7


@pytest.fixture()
def factory():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                  external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED),
            Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                  external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED),
        ])
        s.commit()
    yield sessionmaker(bind=eng, expire_on_commit=False, class_=Session)
    eng.dispose()


def _ctx(org=ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=USER, role="admin")


def _seed_catalog(factory):
    s = factory()
    try:
        # 商品：1/2 NORMAL 在架，3 BANNED 在架，4 NORMAL 软删除
        s.add_all([
            CatalogProduct(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=1, item_name="P1", item_status="NORMAL", is_deleted=False),
            CatalogProduct(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=2, item_name="P2", item_status="NORMAL", is_deleted=False),
            CatalogProduct(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=3, item_name="P3", item_status="BANNED", is_deleted=False),
            CatalogProduct(id=4, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=4, item_name="P4", item_status="NORMAL", is_deleted=True),
            # SKU：item1 两个型号
            CatalogProductSku(id=1, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                              platform=Platform.SHOPEE, sku_key="1:11", external_item_id=1, external_model_id=11),
            CatalogProductSku(id=2, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                              platform=Platform.SHOPEE, sku_key="1:12", external_item_id=1, external_model_id=12),
        ])
        # 订单：TWD 100 (COMPLETED) + TWD 50 (READY_TO_SHIP) + USD 10 (COMPLETED)
        s.add_all([
            CatalogOrder(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                         external_order_sn="A1", order_status="COMPLETED", order_status_raw="COMPLETED",
                         currency="TWD", total_amount=100, create_time=1700000000, update_time=1700000100),
            CatalogOrder(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                         external_order_sn="A2", order_status="READY_TO_SHIP", order_status_raw="READY_TO_SHIP",
                         currency="TWD", total_amount=50, create_time=1700000000, update_time=1700000100),
            CatalogOrder(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                         external_order_sn="B1", order_status="COMPLETED", order_status_raw="COMPLETED",
                         currency="USD", total_amount=10, create_time=1700000000, update_time=1700000100),
            CatalogOrderItem(id=1, organization_id=ORG_A, store_id=STORE_A, order_id=1,
                             platform=Platform.SHOPEE, line_key="1:11", external_item_id=1,
                             external_model_id=11, quantity_purchased=1),
        ])
        # 库存：item1:11=2(低)；item1:12=10(不低)；item2:=3(低)；item3:=None(无法判定)
        s.add_all([
            CatalogInventory(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             stock_key="1:11", external_item_id=1, external_model_id=11,
                             available=2, is_deleted=False),
            CatalogInventory(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             stock_key="1:12", external_item_id=1, external_model_id=12,
                             available=10, is_deleted=False),
            CatalogInventory(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             stock_key="2:", external_item_id=2, external_model_id=None,
                             available=3, is_deleted=False),
            CatalogInventory(id=4, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             stock_key="3:", external_item_id=3, external_model_id=None,
                             available=None, is_deleted=False),
        ])
        # 店铺默认低库存阈值=5
        s.add(InventoryThreshold(id=1, organization_id=ORG_A, store_id=STORE_A,
                                 scope_key="", low_stock_threshold=5))
        # 同步任务：1 SUCCESS + 1 FAILED + 1 RUNNING
        now = datetime.utcnow()
        s.add_all([
            SyncJob(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                    resource=SyncResource.PRODUCTS, job_type=SyncJobType.FULL,
                    status=SyncJobStatus.SUCCESS, idempotency_key="k1", job_ref="sj_1",
                    finished_at=now - timedelta(minutes=5)),
            SyncJob(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                    resource=SyncResource.ORDERS, job_type=SyncJobType.INCREMENTAL,
                    status=SyncJobStatus.FAILED, idempotency_key="k2", job_ref="sj_2",
                    last_error_code="ShopeeAdapterError"),
            SyncJob(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                    resource=SyncResource.INVENTORY, job_type=SyncJobType.INCREMENTAL,
                    status=SyncJobStatus.RUNNING, idempotency_key="k3", job_ref="sj_3",
                    started_at=now),
        ])
        s.commit()
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 对账（纯函数）
# ---------------------------------------------------------------------------
def test_reconciliation_conservation():
    rec = build_reconciliation(platform_returned=10, created=3, updated=4, failed=1, local_total=100)
    # unchanged 由差集推导 10-3-4-1=2；守恒
    assert rec["unchanged"] == 2
    assert rec["accounted"] == 10
    assert rec["balanced"] is True
    assert rec["local_total"] == 100


def test_reconciliation_from_result():
    class _R:
        resource = SyncResource.PRODUCTS
        fetched = 5
        created = 2
        updated = 2
        errors = ["e1"]

    rec = reconciliation_from_result(_R(), local_total=42)
    assert rec["platform_returned"] == 5
    assert rec["created"] == 2 and rec["updated"] == 2 and rec["failed"] == 1
    assert rec["unchanged"] == 0
    assert rec["balanced"] is True
    assert rec["local_total"] == 42


# ---------------------------------------------------------------------------
# 数据质量规则
# ---------------------------------------------------------------------------
def test_data_quality_healthy(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        report = evaluate_data_quality(s, ORG_A)
        assert report["summary"]["failed"] == 0, report
        assert report["summary"]["healthy"] is True
        # 软删除观测应为 warn（item4 软删）
        warn_rules = [c["rule"] for c in report["checks"] if c["status"] == "warn"]
        assert "product_soft_deleted_observed" in warn_rules
    finally:
        s.close()


def test_data_quality_detects_negative_and_orphan(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        s.add(CatalogInventory(id=99, organization_id=ORG_A, store_id=STORE_A,
                               platform=Platform.SHOPEE, stock_key="9:9", external_item_id=9,
                               available=-5, is_deleted=False))
        s.add(CatalogProductSku(id=99, organization_id=ORG_A, store_id=STORE_A, product_id=999,
                                platform=Platform.SHOPEE, sku_key="999:99",
                                external_item_id=999, external_model_id=99))
        s.commit()
        report = evaluate_data_quality(s, ORG_A)
        rules = {c["rule"]: c for c in report["checks"]}
        assert rules["inventory_negative_available"]["status"] == "failed"
        assert rules["inventory_negative_available"]["count"] >= 1
        assert rules["sku_orphan_product"]["status"] == "failed"
        assert rules["sku_orphan_product"]["count"] >= 1
        assert report["summary"]["healthy"] is False
    finally:
        s.close()


def test_data_quality_isolated_per_org(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        s.add(CatalogInventory(id=98, organization_id=ORG_A, store_id=STORE_A,
                               platform=Platform.SHOPEE, stock_key="8:8", external_item_id=8,
                               available=-1, is_deleted=False))
        s.commit()
        # ORG_B 无数据 -> 健康（ORG_A 的负库存不应出现在 ORG_B）
        report_b = evaluate_data_quality(s, ORG_B)
        assert report_b["summary"]["failed"] == 0
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 业务统计 Service
# ---------------------------------------------------------------------------
def test_product_and_sku_stats(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        svc = BusinessStatsService(s, _ctx())
        p = svc.product_stats()
        assert p["total"] == 4 and p["active"] == 3 and p["soft_deleted"] == 1
        assert p["by_status"]["NORMAL"] == 3 and p["by_status"]["BANNED"] == 1
        assert svc.sku_stats()["total"] == 2
    finally:
        s.close()


def test_order_status_distribution_and_currency_isolation(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        svc = BusinessStatsService(s, _ctx())
        dist = svc.order_status_distribution()
        assert dist == {"COMPLETED": 2, "READY_TO_SHIP": 1}
        amounts = {a["currency"]: a for a in svc.amount_by_currency()}
        # 金额按币种隔离：TWD=150（两单），USD=10；绝不跨币种相加
        assert amounts["TWD"]["total_amount"] == 150.0 and amounts["TWD"]["order_count"] == 2
        assert amounts["USD"]["total_amount"] == 10.0 and amounts["USD"]["order_count"] == 1
        assert svc.order_stats()["total"] == 3
    finally:
        s.close()


def test_low_stock_stats(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        svc = BusinessStatsService(s, _ctx())
        ls = svc.low_stock_stats()
        # 1:11=2<=5 低；1:12=10>5 不低；2:=3<=5 低；3:=None 无法判定
        assert ls["low_stock_count"] == 2
        assert ls["evaluated_count"] == 3
        assert ls["no_available_count"] == 1
        assert ls["no_threshold_count"] == 0
    finally:
        s.close()


def test_sync_stats_failure_and_recent(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        svc = BusinessStatsService(s, _ctx())
        st = svc.sync_stats()
        assert st["total_jobs"] == 3
        assert st["failure_count"] == 1
        assert st["by_status"]["success"] == 1
        assert st["last_success_at"] is not None
        assert len(st["recent"]) == 3
        # recent 内不含内部组织主键
        assert all("organization_id" not in r for r in st["recent"])
    finally:
        s.close()


def test_overview_aggregates(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        ov = BusinessStatsService(s, _ctx()).overview()
        assert ov["products"]["total"] == 4
        assert ov["skus"]["total"] == 2
        assert ov["orders"]["total"] == 3
        assert ov["inventory"]["low_stock_count"] == 2
        assert ov["sync"]["failure_count"] == 1
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 统计 API 端点（直接调用处理函数，验证租户隔离与投影）
# ---------------------------------------------------------------------------
def test_stats_api_endpoints(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        ctx = _ctx()
        ov = stats_api.overview(store_id=STORE_A, ctx=ctx, db=s)
        assert ov["store_id"] == STORE_A and ov["products"]["total"] == 4
        prod = stats_api.product_stats(store_id=STORE_A, ctx=ctx, db=s)
        assert prod["total"] == 4
        orders = stats_api.order_stats(store_id=STORE_A, ctx=ctx, db=s)
        assert orders["total"] == 3
        low = stats_api.low_stock_stats(store_id=STORE_A, ctx=ctx, db=s)
        assert low["low_stock_count"] == 2
        sync = stats_api.sync_stats(store_id=STORE_A, recent_limit=5, ctx=ctx, db=s)
        assert sync["failure_count"] == 1
        dq = stats_api.data_quality(store_id=STORE_A, ctx=ctx, db=s)
        assert dq["summary"]["healthy"] is True
        # 跨租户：ORG_B 的 ctx 查不到 ORG_A 数据（空集）
        ctx_b = _ctx(ORG_B)
        ov_b = stats_api.overview(store_id=STORE_A, ctx=ctx_b, db=s)
        assert ov_b["products"]["total"] == 0
    finally:
        s.close()
