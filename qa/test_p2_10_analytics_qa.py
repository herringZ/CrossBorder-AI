"""P2.10-02/03/04/05 QA 测试矩阵：业务指标与分析层 + 商品/订单/库存 AI 分析。

覆盖（关键断言均真实执行）：
- 统一分析结构字段齐全 + **指标与后端 stats API 严格一致**（product/order/inventory）；
- **金额按币种隔离**：TWD/USD 分桶，绝无跨币种合计字段；缺币种单独桶不污染；
- **未知状态保留 UNKNOWN**；**None ≠ 0**（缺失库存不参与判定、比率分母 0 -> None）；
- **低库存与 stats API 一致**；未设阈值不误判（不把「没配」当 0 阈值）；
- 每个指标都有口径定义（可追溯 metric_provenance）；
- **防编造**：LLM 只叙述、指标隔离；叙述中无法核对的数字标记 verified=False；不塞全表；
- 数据不足不下结论、不调用 LLM；AI 不可用降级但指标完整；租户隔离。

真实平台/真实模型 = NOT VERIFIED（本地镜像 + MockProvider）。
"""
from __future__ import annotations

import pytest

from app.ai.errors import LLMUnavailableError
from app.analytics import METRIC_DEFINITIONS, AnalysisService
from app.models.catalog import CatalogOrder, CatalogOrderItem
from app.models.enums import Platform
from app.services.business_stats import BusinessStatsService

import _p2_10_helpers as h

REQUIRED_KEYS = {
    "analysis_type", "analysis_version", "org", "store", "time_range", "generated_at",
    "data_as_of", "data_source", "is_mock", "metrics", "findings", "warnings",
    "evidence", "limitations", "ai_insight", "data_sufficiency",
}


@pytest.fixture()
def factory():
    factory, eng = h.make_factory()
    yield factory
    eng.dispose()


def _codes(analysis) -> set[str]:
    return {f["code"] for f in analysis["findings"]}


# ---------------------------------------------------------------------------
# 1. 结构 / 指标与 stats API 一致 / 可追溯
# ---------------------------------------------------------------------------
def test_structure_consistency_and_provenance(factory):
    s = factory()
    try:
        svc = AnalysisService(s, h.ctx(), llm_client=h.disabled_llm())
        product = svc.analyze("product")
        order = svc.analyze("order")
        inventory = svc.analyze("inventory")
        for a in (product, order, inventory):
            assert REQUIRED_KEYS <= set(a), REQUIRED_KEYS - set(a)
            assert a["data_source"] == "stats_api"
            assert a["org"]["organization_id"] == h.ORG_A
            # 每个指标都必须有口径定义（可追溯）
            assert set(a["evidence"]["metric_provenance"].keys()) == set(a["metrics"].keys())
            # 降级（不可用 provider）时 is_mock False 且 ai_insight None
            assert a["is_mock"] is False and a["ai_insight"] is None

        stats = BusinessStatsService(s, h.ctx())
        p, o, ls = stats.product_stats(), stats.order_stats(), stats.low_stock_stats()
        assert product["metrics"]["product.total"] == p["total"] == h.EXPECT["product_total"]
        assert product["metrics"]["product.active"] == p["active"] == h.EXPECT["product_active"]
        assert product["metrics"]["product.soft_deleted"] == p["soft_deleted"] == h.EXPECT["product_soft_deleted"]
        assert product["metrics"]["sku.total"] == stats.sku_stats()["total"] == h.EXPECT["sku_total"]
        assert order["metrics"]["order.total"] == o["total"] == h.EXPECT["order_total"]
        assert order["metrics"]["order.status_distribution"] == o["status_distribution"]
        assert order["metrics"]["order.amount_by_currency"] == o["amount_by_currency"]
        assert inventory["metrics"]["inventory.low_stock_count"] == ls["low_stock_count"] == h.EXPECT["low_stock"]
        assert inventory["metrics"]["inventory.evaluated_count"] == ls["evaluated_count"] == h.EXPECT["evaluated"]
        assert inventory["metrics"]["inventory.no_available_count"] == ls["no_available_count"] == h.EXPECT["no_available"]
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 2. 金额币种隔离 / 缺币种桶 / 未知状态
# ---------------------------------------------------------------------------
def test_currency_isolation_never_sums(factory):
    s = factory()
    try:
        order = AnalysisService(s, h.ctx(), llm_client=h.disabled_llm()).analyze("order")
        amounts = {a["currency"]: a for a in order["metrics"]["order.amount_by_currency"]}
        assert amounts["TWD"]["total_amount"] == h.EXPECT["twd_amount"] and amounts["TWD"]["order_count"] == h.EXPECT["twd_count"]
        assert amounts["USD"]["total_amount"] == h.EXPECT["usd_amount"] and amounts["USD"]["order_count"] == h.EXPECT["usd_count"]
        # 不存在跨币种合计字段
        assert "order.total_amount" not in order["metrics"]
        assert "order.amount_total" not in order["metrics"]
        assert order["metrics"]["order.currency_count"] == 2
        assert "ORDER_MULTI_CURRENCY" in _codes(order)
    finally:
        s.close()


def test_missing_currency_bucket_not_polluting(factory):
    s = factory()
    try:
        s.add(CatalogOrder(id=9, organization_id=h.ORG_A, store_id=h.STORE_A, platform=Platform.SHOPEE,
                           external_order_sn="C1", order_status="COMPLETED", order_status_raw="COMPLETED",
                           currency=None, total_amount=7))
        s.commit()
        order = AnalysisService(s, h.ctx(), llm_client=h.disabled_llm()).analyze("order")
        assert order["metrics"]["order.missing_currency_order_count"] == 1
        buckets = {a["currency"]: a for a in order["metrics"]["order.amount_by_currency"]}
        assert None in buckets and buckets[None]["order_count"] == 1
        assert buckets["TWD"]["total_amount"] == h.EXPECT["twd_amount"]  # 未被污染
        assert "ORDER_MISSING_CURRENCY" in _codes(order)
    finally:
        s.close()


def test_unknown_order_status_preserved(factory):
    s = factory()
    try:
        s.add(CatalogOrder(id=10, organization_id=h.ORG_A, store_id=h.STORE_A, platform=Platform.SHOPEE,
                           external_order_sn="D1", order_status="UNKNOWN", order_status_raw="BRAND_NEW_STATUS",
                           currency="TWD", total_amount=5))
        s.commit()
        order = AnalysisService(s, h.ctx(), llm_client=h.disabled_llm()).analyze("order")
        assert order["metrics"]["order.unknown_status_count"] == 1
        assert order["metrics"]["order.status_distribution"].get("UNKNOWN") == 1
        assert "ORDER_UNKNOWN_STATUS" in _codes(order)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 3. 低库存一致性 / 未设阈值不误判 / None≠0
# ---------------------------------------------------------------------------
def test_low_stock_consistent_and_no_threshold_not_judged(factory):
    s = factory()
    try:
        from app.models.inventory_threshold import InventoryThreshold

        # 删除阈值 -> 全部无法判定（没配 != 0 阈值）
        s.query(InventoryThreshold).delete()
        s.commit()
        inv = AnalysisService(s, h.ctx(), llm_client=h.disabled_llm()).analyze("inventory")
        assert inv["metrics"]["inventory.no_threshold_count"] == 4
        assert inv["metrics"]["inventory.evaluated_count"] == 0
        assert inv["metrics"]["inventory.low_stock_count"] == 0
        assert inv["metrics"]["inventory.low_stock_ratio"] is None  # 分母 0 -> None（不等 0）
        assert "INVENTORY_NO_THRESHOLD" in _codes(inv)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 4. 数据不足 / 租户隔离
# ---------------------------------------------------------------------------
def test_insufficient_data_does_not_conclude(factory):
    s = factory()
    try:
        svc = AnalysisService(s, h.ctx(org=h.ORG_B), llm_client=h.disabled_llm())
        for atype in ("product", "order", "inventory"):
            a = svc.analyze(atype)
            assert a["data_sufficiency"]["sufficient"] is False
            assert a["ai_insight"] is None
            assert any("数据不足" in x for x in a["limitations"])
    finally:
        s.close()


def test_tenant_isolation(factory):
    s = factory()
    try:
        a_b = AnalysisService(s, h.ctx(org=h.ORG_B), llm_client=h.disabled_llm()).analyze("product")
        assert a_b["metrics"]["product.total"] == 0 and a_b["metrics"]["sku.total"] == 0
        assert "PRODUCT_NO_DATA" in _codes(a_b)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 5. LLM 洞察（MockProvider）：叙述隔离 + 防编造 + 不塞全表
# ---------------------------------------------------------------------------
def test_ai_insight_mock_verified_and_isolated(factory):
    s = factory()
    try:
        client, provider = h.mock_llm(json_response={
            "summary": "共 3 笔订单，已完成 2 笔；TWD 合计 150，USD 合计 10，金额按币种隔离。",
            "key_observations": ["TWD 与 USD 分别统计，未跨币种合并。"],
            "risks": ["存在未完成订单。"], "recommendations": ["关注 READY_TO_SHIP 履约。"],
        })
        order = AnalysisService(s, h.ctx(), llm_client=client).analyze("order")
        insight = order["ai_insight"]
        assert insight is not None and insight["is_mock"] is True and order["is_mock"] is True
        assert insight["verified"] is True and insight["guard"]["fabricated_numbers"] == []
        assert order["metrics"]["order.total"] == h.EXPECT["order_total"]  # 指标未被篡改
        # 不塞全表：Prompt 只含聚合，不含订单号/明细字段名
        prompt_text = "\n".join(m.content or "" for m in provider.calls[0].messages)
        assert "A1" not in prompt_text and "B1" not in prompt_text and "external_order_sn" not in prompt_text
    finally:
        s.close()


def test_ai_insight_flags_fabricated_number(factory):
    s = factory()
    try:
        client, _ = h.mock_llm(json_response={
            "summary": "订单 3 笔，预计下月营收 999999 元。",
            "key_observations": [], "risks": [], "recommendations": [],
        })
        order = AnalysisService(s, h.ctx(), llm_client=client).analyze("order")
        insight = order["ai_insight"]
        assert insight is not None and insight["verified"] is False
        assert "999999" in insight["guard"]["fabricated_numbers"]
        assert any("未验证" in w for w in order["warnings"])
    finally:
        s.close()


def test_ai_unavailable_degrades_gracefully(factory, monkeypatch):
    s = factory()
    try:
        import app.analytics.base as base_mod

        def _boom():
            raise LLMUnavailableError("disabled", code="disabled")

        monkeypatch.setattr(base_mod, "get_provider_registry", _boom)
        order = AnalysisService(s, h.ctx()).analyze("order")  # 无注入 client -> 走 registry
        assert order["ai_insight"] is None
        assert any("AI 不可用" in w for w in order["warnings"])
        assert order["metrics"]["order.total"] == h.EXPECT["order_total"]  # 指标仍完整
    finally:
        s.close()


def test_invalid_analysis_type_rejected(factory):
    s = factory()
    try:
        with pytest.raises(ValueError):
            AnalysisService(s, h.ctx()).analyze("bogus")
    finally:
        s.close()


def test_all_used_metric_ids_have_definitions(factory):
    s = factory()
    try:
        svc = AnalysisService(s, h.ctx(), llm_client=h.disabled_llm())
        for atype in ("product", "order", "inventory"):
            for metric_id in svc.analyze(atype)["metrics"]:
                assert metric_id in METRIC_DEFINITIONS, f"缺少口径定义：{metric_id}"
    finally:
        s.close()
