"""P2.10-02/03/04/05 业务指标与分析层测试。

覆盖验收：
- 统一分析结构字段齐全（analysis_type/org/store/time_range/generated_at/data_as_of/
  data_source/is_mock/metrics/findings/warnings/evidence/limitations/ai_insight/data_sufficiency）；
- **指标与 stats API 一致**（product/order/inventory 与 BusinessStatsService 对齐）；
- **金额按币种隔离**（绝不跨币种相加；缺币种单独桶）；
- **未知状态保留 UNKNOWN**；**None ≠ 0**（缺失不参与判定、比率分母 0 -> None）；
- **无编造**：LLM 只叙述，指标隔离；防编造护栏能识别叙述中的未验证数字；
- **数据不足**：无数据时不下结论、不调用 LLM；
- **可追溯**：每个 metric 都有口径定义（metric_provenance 覆盖全部指标键）；
- 租户隔离；AI 不可用降级。

真实平台/真实模型 = NOT VERIFIED（本地镜像 + MockProvider）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai.client import LLMClient
from app.ai.config import LLMProviderConfig
from app.ai.errors import LLMUnavailableError
from app.ai.providers.mock import MockProvider
from app.analytics import METRIC_DEFINITIONS, AnalysisService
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
from app.services.business_stats import BusinessStatsService

ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201
USER = 7

REQUIRED_KEYS = {
    "analysis_type",
    "analysis_version",
    "org",
    "store",
    "time_range",
    "generated_at",
    "data_as_of",
    "data_source",
    "is_mock",
    "metrics",
    "findings",
    "warnings",
    "evidence",
    "limitations",
    "ai_insight",
    "data_sufficiency",
}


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
        s.add_all([
            CatalogProduct(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=1, item_name="P1", item_status="NORMAL", is_deleted=False),
            CatalogProduct(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=2, item_name="P2", item_status="NORMAL", is_deleted=False),
            CatalogProduct(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=3, item_name="P3", item_status="BANNED", is_deleted=False),
            CatalogProduct(id=4, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=4, item_name="P4", item_status="NORMAL", is_deleted=True),
            CatalogProductSku(id=1, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                              platform=Platform.SHOPEE, sku_key="1:11", external_item_id=1, external_model_id=11),
            CatalogProductSku(id=2, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                              platform=Platform.SHOPEE, sku_key="1:12", external_item_id=1, external_model_id=12),
        ])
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
        s.add(InventoryThreshold(id=1, organization_id=ORG_A, store_id=STORE_A,
                                 scope_key="", low_stock_threshold=5))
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
        ])
        s.commit()
    finally:
        s.close()


def _mock_client(json_response=None, **kwargs) -> tuple[LLMClient, MockProvider]:
    config = LLMProviderConfig(name="mock", provider_type="mock")
    provider = MockProvider(config, json_response=json_response, **kwargs)
    return LLMClient(provider), provider


def _disabled_client() -> LLMClient:
    """不可用 provider：触发 AI 降级路径（确定性，无网络）。"""
    config = LLMProviderConfig(
        name="offline", provider_type="openai_compatible",
        base_url="http://127.0.0.1:1", model="m", enabled=False,
    )
    return LLMClient(MockProvider(config))


def _codes(analysis) -> set[str]:
    return {f["code"] for f in analysis["findings"]}


# ---------------------------------------------------------------------------
# 1. 结构与指标一致性 / 可追溯 / 金额币种隔离
# ---------------------------------------------------------------------------
def test_structure_metrics_consistency_and_provenance(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        svc = AnalysisService(s, _ctx(), llm_client=_disabled_client())
        product = svc.analyze("product")
        order = svc.analyze("order")
        inventory = svc.analyze("inventory")

        for a in (product, order, inventory):
            assert REQUIRED_KEYS <= set(a), REQUIRED_KEYS - set(a)
            assert a["data_source"] == "stats_api"
            assert a["org"]["organization_id"] == ORG_A
            # 每个指标都必须有口径定义（可追溯）
            assert set(a["evidence"]["metric_provenance"].keys()) == set(a["metrics"].keys())
            # AI 降级（无可用 provider）时 is_mock False 且 ai_insight None
            assert a["is_mock"] is False
            assert a["ai_insight"] is None

        stats = BusinessStatsService(s, _ctx())

        # 商品：与 stats API 严格一致
        p = stats.product_stats()
        assert product["metrics"]["product.total"] == p["total"] == 4
        assert product["metrics"]["product.active"] == p["active"] == 3
        assert product["metrics"]["product.soft_deleted"] == p["soft_deleted"] == 1
        assert product["metrics"]["product.by_status"] == p["by_status"]
        assert product["metrics"]["sku.total"] == stats.sku_stats()["total"] == 2
        assert product["metrics"]["product.active_rate"] == 0.75
        assert "PRODUCT_SOFT_DELETED" in _codes(product)
        assert "PRODUCT_BANNED_PRESENT" in _codes(product)

        # 订单：状态分布/金额按币种与 stats API 一致
        o = stats.order_stats()
        assert order["metrics"]["order.total"] == o["total"] == 3
        assert order["metrics"]["order.status_distribution"] == o["status_distribution"]
        assert order["metrics"]["order.amount_by_currency"] == o["amount_by_currency"]
        assert order["metrics"]["order.completed_count"] == 2
        assert order["metrics"]["order.completion_rate"] == round(2 / 3, 6)

        # 库存：与 low_stock_stats 一致
        ls = stats.low_stock_stats()
        assert inventory["metrics"]["inventory.low_stock_count"] == ls["low_stock_count"] == 2
        assert inventory["metrics"]["inventory.evaluated_count"] == ls["evaluated_count"] == 3
        assert inventory["metrics"]["inventory.no_available_count"] == ls["no_available_count"] == 1
        assert inventory["metrics"]["inventory.low_stock_ratio"] == round(2 / 3, 6)
        assert "INVENTORY_NO_AVAILABLE" in _codes(inventory)
        assert "INVENTORY_LOW_STOCK" in _codes(inventory)
    finally:
        s.close()


def test_currency_isolation_never_sums_across_currencies(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        order = AnalysisService(s, _ctx(), llm_client=_disabled_client()).analyze("order")
        amounts = {a["currency"]: a for a in order["metrics"]["order.amount_by_currency"]}
        assert amounts["TWD"]["total_amount"] == 150.0 and amounts["TWD"]["order_count"] == 2
        assert amounts["USD"]["total_amount"] == 10.0 and amounts["USD"]["order_count"] == 1
        # 不存在跨币种合计字段
        assert "order.total_amount" not in order["metrics"]
        assert "order.amount_total" not in order["metrics"]
        assert order["metrics"]["order.currency_count"] == 2
        # 多币种 finding 且提示按币种隔离
        assert "ORDER_MULTI_CURRENCY" in _codes(order)
    finally:
        s.close()


def test_missing_currency_order_bucket(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        # 追加一笔缺币种订单
        s.add(CatalogOrder(id=9, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_order_sn="C1", order_status="COMPLETED", order_status_raw="COMPLETED",
                           currency=None, total_amount=7))
        s.commit()
        order = AnalysisService(s, _ctx(), llm_client=_disabled_client()).analyze("order")
        assert order["metrics"]["order.missing_currency_order_count"] == 1
        # 缺币种单独成桶，不计入任何币种金额
        buckets = {a["currency"]: a for a in order["metrics"]["order.amount_by_currency"]}
        assert None in buckets and buckets[None]["order_count"] == 1
        assert buckets["TWD"]["total_amount"] == 150.0  # 未被缺币种订单污染
        assert "ORDER_MISSING_CURRENCY" in _codes(order)
    finally:
        s.close()


def test_unknown_order_status_preserved(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        s.add(CatalogOrder(id=10, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_order_sn="D1", order_status="UNKNOWN", order_status_raw="BRAND_NEW_STATUS",
                           currency="TWD", total_amount=5))
        s.commit()
        order = AnalysisService(s, _ctx(), llm_client=_disabled_client()).analyze("order")
        assert order["metrics"]["order.unknown_status_count"] == 1
        assert order["metrics"]["order.status_distribution"].get("UNKNOWN") == 1
        assert "ORDER_UNKNOWN_STATUS" in _codes(order)
    finally:
        s.close()


def test_inventory_no_threshold_not_judged(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        # 删除阈值配置 -> 全部无法判定，绝不把「没配」当 0 阈值
        s.query(InventoryThreshold).delete()
        s.commit()
        inv = AnalysisService(s, _ctx(), llm_client=_disabled_client()).analyze("inventory")
        assert inv["metrics"]["inventory.no_threshold_count"] == 4
        assert inv["metrics"]["inventory.evaluated_count"] == 0
        assert inv["metrics"]["inventory.low_stock_count"] == 0
        assert inv["metrics"]["inventory.low_stock_ratio"] is None  # 分母 0 -> None（不等于 0）
        assert "INVENTORY_NO_THRESHOLD" in _codes(inv)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 2. 数据不足 / 租户隔离
# ---------------------------------------------------------------------------
def test_insufficient_data_does_not_conclude(factory):
    # 不 seed：ORG_B 无任何数据
    s = factory()
    try:
        svc = AnalysisService(s, _ctx(ORG_B), llm_client=_disabled_client())
        for atype in ("product", "order", "inventory"):
            a = svc.analyze(atype)
            assert a["data_sufficiency"]["sufficient"] is False
            assert a["ai_insight"] is None
            assert any("数据不足" in x for x in a["limitations"])
    finally:
        s.close()


def test_tenant_isolation(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        a_b = AnalysisService(s, _ctx(ORG_B), llm_client=_disabled_client()).analyze("product")
        assert a_b["metrics"]["product.total"] == 0
        assert a_b["metrics"]["sku.total"] == 0
        assert "PRODUCT_NO_DATA" in _codes(a_b)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 3. LLM 洞察（MockProvider）：叙述隔离 + 防编造护栏 + 不塞全表
# ---------------------------------------------------------------------------
def test_ai_insight_mock_verified_and_metrics_isolated(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        client, provider = _mock_client(
            json_response={
                "summary": "共 3 笔订单，已完成 2 笔；TWD 合计 150，USD 合计 10，金额按币种隔离。",
                "key_observations": ["TWD 与 USD 分别统计，未跨币种合并。"],
                "risks": ["存在未完成订单。"],
                "recommendations": ["关注 READY_TO_SHIP 订单履约。"],
            }
        )
        order = AnalysisService(s, _ctx(), llm_client=client).analyze("order")
        insight = order["ai_insight"]
        assert insight is not None
        assert insight["is_mock"] is True and order["is_mock"] is True
        assert insight["verified"] is True
        assert insight["guard"]["fabricated_numbers"] == []
        assert insight["summary"]
        # 指标未被 LLM 篡改：仍等于后端 stats API
        assert order["metrics"]["order.total"] == 3
        # 不塞全表：Prompt 只含聚合指标，不含订单号/明文业务明细
        assert provider.calls, "应发生一次 LLM 调用"
        prompt_text = "\n".join(m.content or "" for m in provider.calls[0].messages)
        assert "A1" not in prompt_text and "B1" not in prompt_text
        assert "external_order_sn" not in prompt_text
    finally:
        s.close()


def test_ai_insight_flags_fabricated_number(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        client, _ = _mock_client(
            json_response={
                "summary": "订单 3 笔，预计下月营收 999999 元。",
                "key_observations": [],
                "risks": [],
                "recommendations": [],
            }
        )
        order = AnalysisService(s, _ctx(), llm_client=client).analyze("order")
        insight = order["ai_insight"]
        assert insight is not None
        assert insight["verified"] is False
        assert "999999" in insight["guard"]["fabricated_numbers"]
        assert any("未验证" in w for w in order["warnings"])
    finally:
        s.close()


def test_ai_unavailable_degrades_gracefully(factory, monkeypatch):
    _seed_catalog(factory)
    s = factory()
    try:
        import app.analytics.base as base_mod

        def _boom():
            raise LLMUnavailableError("disabled", code="disabled")

        monkeypatch.setattr(base_mod, "get_provider_registry", _boom)
        order = AnalysisService(s, _ctx()).analyze("order")  # 无注入 client -> 走 registry
        assert order["ai_insight"] is None
        assert any("AI 不可用" in w for w in order["warnings"])
        # 指标仍然完整
        assert order["metrics"]["order.total"] == 3
    finally:
        s.close()


def test_invalid_analysis_type_rejected(factory):
    s = factory()
    try:
        with pytest.raises(ValueError):
            AnalysisService(s, _ctx()).analyze("bogus")
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 4. 口径定义完整性
# ---------------------------------------------------------------------------
def test_all_used_metric_ids_have_definitions(factory):
    _seed_catalog(factory)
    s = factory()
    try:
        svc = AnalysisService(s, _ctx(), llm_client=_disabled_client())
        for atype in ("product", "order", "inventory"):
            a = svc.analyze(atype)
            for metric_id in a["metrics"]:
                assert metric_id in METRIC_DEFINITIONS, f"缺少口径定义：{metric_id}"
    finally:
        s.close()
