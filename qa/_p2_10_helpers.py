"""P2.10 QA 测试共享工装（TASK-12）。

仅用于测试，不修改后端源码。提供：

- ``make_factory()``：内存 SQLite + 全部 ORM 模型 + 两个组织/店铺 + 目录种子数据；
- ``seed_catalog``：商品/SKU/订单(多币种)/库存(含缺失)/阈值/同步任务 的确定性种子；
- ``make_app``：挂载 P2.10 REST 路由（stats / analytics / agent /
  operation-suggestions / operation-reports）并用依赖覆盖注入 内存 DB、TenantContext、LLM 客户端；
- ``mock_llm`` / ``disabled_llm``：MockProvider（离线确定性）与不可用 provider（触发降级）。

强制口径（测试断言基线，见 app.analytics.definitions）：
- 订单总额按币种隔离：TWD 150(2 笔) / USD 10(1 笔)，无跨币种合计；
- 商品 total=4 / active=3 / soft_deleted=1，SKU=2；
- 库存：low_stock=2 / evaluated=3 / no_available=1（available=None 缺失≠0）；
- 真实模型 / 真实平台 / Celery Worker = NOT VERIFIED（本工装全部 Mock + 本地镜像）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import app.models  # noqa: F401  注册全部 ORM 模型到 Base.metadata
from app.ai.client import LLMClient
from app.ai.config import LLMProviderConfig
from app.ai.providers.mock import MockProvider
from app.db.base import Base
from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.enums import Platform, StoreStatus, SyncJobStatus, SyncJobType, SyncResource
from app.models.inventory_threshold import InventoryThreshold
from app.models.organization import Organization
from app.models.store import Store
from app.models.sync import SyncJob
from app.security.tenant import TenantContext
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# --- 固定标识与时间（确定性） ---
ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201  # STORE_B 属于 ORG_B（用于跨租户拒绝）
USER, OTHER_USER = 7, 8

#: 最近成功同步时间（naive UTC）；报告 data_cutoff 基线。
CUTOFF = datetime(2026, 12, 7, 12, 0, 0)
#: 报表服务时钟基线（UTC 2026-12-08 01:00 == Asia/Shanghai 09:00，本地日期 2026-12-08）。
NOW = datetime(2026, 12, 8, 1, 0, 0, tzinfo=timezone.utc)

#: 种子数据的期望基线（供断言复用）。
EXPECT = {
    "product_total": 4,
    "product_active": 3,
    "product_soft_deleted": 1,
    "sku_total": 2,
    "order_total": 3,
    "twd_amount": 150.0,
    "twd_count": 2,
    "usd_amount": 10.0,
    "usd_count": 1,
    "low_stock": 2,
    "evaluated": 3,
    "no_available": 1,
}


def make_factory(*, seed: bool = True):
    """创建内存 SQLite 工厂（sessionmaker）。返回 ``(factory, engine)``。"""
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                Store(
                    id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="Store A",
                    external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                ),
                Store(
                    id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="Store B",
                    external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                ),
            ]
        )
        s.commit()
    factory = sessionmaker(bind=eng, expire_on_commit=False, class_=Session)
    if seed:
        seed_catalog(factory)
    return factory, eng


def seed_catalog(factory) -> None:
    """ORG_A / STORE_A 的确定性种子数据（多币种订单、缺失库存、低库存样本）。"""
    s = factory()
    try:
        # 商品：4（active=3 含 1 banned；soft_deleted=1）-> total 4 / active 3 / soft 1
        s.add_all(
            [
                CatalogProduct(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                               external_item_id=1, item_name="P1", item_status="NORMAL", is_deleted=False),
                CatalogProduct(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                               external_item_id=2, item_name="P2", item_status="NORMAL", is_deleted=False),
                CatalogProduct(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                               external_item_id=3, item_name="P3", item_status="BANNED", is_deleted=False),
                CatalogProduct(id=4, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                               external_item_id=4, item_name="P4", item_status="NORMAL", is_deleted=True),
                # SKU：2（均属商品1）
                CatalogProductSku(id=1, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                                  platform=Platform.SHOPEE, sku_key="1:11", external_item_id=1, external_model_id=11),
                CatalogProductSku(id=2, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                                  platform=Platform.SHOPEE, sku_key="1:12", external_item_id=1, external_model_id=12),
            ]
        )
        # 订单：TWD 100(COMPLETED) + TWD 50(READY_TO_SHIP) + USD 10(COMPLETED) -> total 3
        s.add_all(
            [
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
            ]
        )
        # 库存：1:11 available=2(低) / 1:12 available=10(非低) / 2: available=3(低) / 3: available=None(缺失)
        s.add_all(
            [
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
            ]
        )
        # 店铺默认阈值 5（低库存判定基线）
        s.add(InventoryThreshold(id=1, organization_id=ORG_A, store_id=STORE_A, scope_key="",
                                 low_stock_threshold=5))
        # 同步任务：1 成功（最近成功=CUTOFF）
        s.add(SyncJob(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                      resource=SyncResource.PRODUCTS, job_type=SyncJobType.FULL,
                      status=SyncJobStatus.SUCCESS, idempotency_key="k1", job_ref="sj_1",
                      finished_at=CUTOFF))
        s.commit()
    finally:
        s.close()


def ctx(org: int = ORG_A, user: int = USER, role: str = "admin") -> TenantContext:
    return TenantContext(organization_id=org, user_id=user, role=role)


def mock_llm(json_response=None, **kwargs):
    """MockProvider（离线确定性）客户端；``structured`` 模式下返回 ``json_response``。"""
    config = LLMProviderConfig(name="mock", provider_type="mock")
    provider = MockProvider(config, json_response=json_response, **kwargs)
    return LLMClient(provider), provider


def disabled_llm() -> LLMClient:
    """不可用 provider（触发 AI 降级路径，确定性、无网络）。"""
    config = LLMProviderConfig(
        name="offline", provider_type="openai_compatible",
        base_url="http://127.0.0.1:1", model="m", enabled=False,
    )
    return LLMClient(MockProvider(config))


def make_app(factory, tenant: TenantContext, llm_client=None):
    """挂载 P2.10 REST 路由的 FastAPI 应用（依赖注入：DB / tenant / LLM 客户端）。"""
    from fastapi import FastAPI

    from app.api.agent import get_agent_llm_client, router as agent_router
    from app.api.analytics import get_analytics_llm_client, router as analytics_router
    from app.api.operation_reports import get_reports_llm_client, router as reports_router
    from app.api.operation_suggestions import get_suggestions_llm_client, router as suggestions_router
    from app.api.stats import router as stats_router
    from app.db.session import get_db
    from app.security.deps import get_tenant_context

    app = FastAPI()
    for r in (stats_router, analytics_router, agent_router, suggestions_router, reports_router):
        app.include_router(r)

    def _db():
        sess = factory()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant_context] = lambda: tenant
    app.dependency_overrides[get_analytics_llm_client] = lambda: llm_client
    app.dependency_overrides[get_agent_llm_client] = lambda: llm_client
    app.dependency_overrides[get_suggestions_llm_client] = lambda: llm_client
    app.dependency_overrides[get_reports_llm_client] = lambda: llm_client
    return app


__all__ = [
    "ORG_A", "ORG_B", "STORE_A", "STORE_B", "USER", "OTHER_USER", "CUTOFF", "NOW", "EXPECT",
    "make_factory", "seed_catalog", "ctx", "mock_llm", "disabled_llm", "make_app",
]
