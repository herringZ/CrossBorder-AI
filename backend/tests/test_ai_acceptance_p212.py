"""P2.12-05 AI 真实运营分析验收（本地镜像）—— 五场景端到端验收测试。

验收基准（任务 TASK-05）：
- 五场景：① 店铺概览 ② 商品 ③ 订单异常 ④ 库存风险 ⑤ 日报；
- 均基于**后端 stats API + 本地镜像**聚合（SQLite 内存库模拟本地镜像，非真实平台）；
- 每条结论**可追溯**：data_as_of / source / metrics / evidence / limitations；
- **区分事实 / 推断 / 建议**：metrics + findings（规则）= 事实；ai_insight（LLM 叙述）= 推断；
  recommended_action / recommendations = 建议；叙述与指标结构隔离；
- **不编造**：叙述中的数字必须能在 metrics 中找到（metric guard），否则 verified=false 且告警；
- **不编造趋势**：统计为快照（time_range.kind=snapshot），无环比/同比/预测等派生趋势；
- **REAL_LLM / REAL_DATA 缺 → NOT VERIFIED**：本地镜像（可能来自 Mock 同步）+ Mock/降级 LLM，
  真实模型联调与真实平台数据核验一律标注 NOT VERIFIED（绝不以 Mock 冒充真实）。

运行：``cd backend && .venv/Scripts/python.exe -m pytest tests/test_ai_acceptance_p212.py -q``
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai.client import LLMClient
from app.ai.config import LLMProviderConfig
from app.ai.providers.mock import MockProvider
from app.analytics import METRIC_DEFINITIONS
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

ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201
USER = 7
CUTOFF = datetime(2026, 12, 7, 12, 0, 0)  # naive UTC（最近成功同步）
CUTOFF_ISO = "2026-12-07T12:00:00"

# 分析信封必须包含的可追溯字段。
ENVELOPE_TRACE_KEYS = {
    "analysis_type",
    "analysis_version",
    "data_as_of",
    "data_source",
    "metrics",
    "findings",
    "warnings",
    "evidence",
    "limitations",
    "data_sufficiency",
}

# 「趋势/预测」类伪造风险关键字（本地镜像快照不应出现）。
TREND_KEYS = ("trend", "forecast", "growth", "环比", "同比", "预测", "增长率")


# ---------------------------------------------------------------------------
# 本地镜像（SQLite 内存库），覆盖五场景所需数据
# ---------------------------------------------------------------------------
def _build_factory():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    _seed(eng)
    return eng, sessionmaker(bind=eng, expire_on_commit=False, class_=Session)


def _seed(eng) -> None:
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                Store(
                    id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                    external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                ),
                Store(
                    id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                    external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                ),
            ]
        )
        # 商品：5 总 / 4 在架 / 1 软删；状态 NORMAL=2, BANNED=1, UNKNOWN(None)=1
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
                CatalogProduct(id=5, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                               external_item_id=5, item_name="P5", item_status=None, is_deleted=False),
                CatalogProductSku(id=1, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                                  platform=Platform.SHOPEE, sku_key="1:11", external_item_id=1,
                                  external_model_id=11),
                CatalogProductSku(id=2, organization_id=ORG_A, store_id=STORE_A, product_id=1,
                                  platform=Platform.SHOPEE, sku_key="1:12", external_item_id=1,
                                  external_model_id=12),
            ]
        )
        # 订单：6 总；COMPLETED=3, READY_TO_SHIP=1, UNKNOWN=1, CANCELLED=1；
        # TWD=175(4 笔), USD=10(1 笔), 缺币种=7(1 笔)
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
                CatalogOrder(id=4, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             external_order_sn="C1", order_status="COMPLETED", order_status_raw="COMPLETED",
                             currency=None, total_amount=7, create_time=1700000000, update_time=1700000100),
                CatalogOrder(id=5, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             external_order_sn="D1", order_status="UNKNOWN", order_status_raw="BRAND_NEW_STATUS",
                             currency="TWD", total_amount=5, create_time=1700000000, update_time=1700000100),
                CatalogOrder(id=6, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             external_order_sn="E1", order_status="CANCELLED", order_status_raw="CANCELLED",
                             currency="TWD", total_amount=20, create_time=1700000000, update_time=1700000100),
                CatalogOrderItem(id=1, organization_id=ORG_A, store_id=STORE_A, order_id=1,
                                 platform=Platform.SHOPEE, line_key="1:11", external_item_id=1,
                                 external_model_id=11, quantity_purchased=1),
            ]
        )
        # 库存：阈值=5；available=2(低),10(正常),1(低),None(缺失) -> 已评估3/低2/缺失1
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
                                 available=1, is_deleted=False),
                CatalogInventory(id=4, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                                 stock_key="3:", external_item_id=3, external_model_id=None,
                                 available=None, is_deleted=False),
            ]
        )
        s.add(InventoryThreshold(id=1, organization_id=ORG_A, store_id=STORE_A,
                                 scope_key="", low_stock_threshold=5))
        # 同步：1 成功（数据截止）+ 1 失败（触发数据可能不完整告警）
        s.add_all(
            [
                SyncJob(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                        resource=SyncResource.PRODUCTS, job_type=SyncJobType.FULL,
                        status=SyncJobStatus.SUCCESS, idempotency_key="k1", job_ref="sj_1",
                        finished_at=CUTOFF),
                SyncJob(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                        resource=SyncResource.ORDERS, job_type=SyncJobType.INCREMENTAL,
                        status=SyncJobStatus.FAILED, idempotency_key="k2", job_ref="sj_2",
                        last_error_code="ShopeeAdapterError"),
            ]
        )
        s.commit()


@pytest.fixture()
def factory():
    eng, maker = _build_factory()
    yield maker
    eng.dispose()


def _ctx(org: int = ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=USER, role="admin")


def _mock_client(json_response: dict | None = None) -> LLMClient:
    """离线确定性 MockProvider（is_mock=True：真实模型联调仍为 NOT VERIFIED）。"""
    config = LLMProviderConfig(name="mock", provider_type="mock")
    return LLMClient(MockProvider(config, json_response=json_response))


def _disabled_client() -> LLMClient:
    """不可用 provider：走 AI 降级路径（确定性、无网络）。"""
    config = LLMProviderConfig(
        name="offline", provider_type="openai_compatible",
        base_url="http://127.0.0.1:1", model="m", enabled=False,
    )
    return LLMClient(MockProvider(config))


def _api_client(factory, llm_client: LLMClient | None):
    """构造仅挂载 analytics + operation-reports 路由的 TestClient（真实 HTTP 场景）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.analytics import (
        get_analytics_llm_client,
        router as analytics_router,
    )
    from app.api.operation_reports import (
        get_reports_llm_client,
        router as reports_router,
    )
    from app.db.session import get_db
    from app.security.deps import get_tenant_context

    api = FastAPI()
    api.include_router(analytics_router)
    api.include_router(reports_router)

    def _db():
        sess = factory()
        try:
            yield sess
        finally:
            sess.close()

    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant_context] = lambda: _ctx()
    api.dependency_overrides[get_analytics_llm_client] = lambda: llm_client
    api.dependency_overrides[get_reports_llm_client] = lambda: llm_client
    return TestClient(api)


def _codes(findings: list[dict]) -> set[str]:
    return {f["code"] for f in findings}


def _assert_traceable_envelope(env: dict, *, analysis_type: str) -> None:
    """统一断言：信封字段齐全、来源为 stats_api、每指标有口径、findings 可追溯、快照非趋势。"""
    assert ENVELOPE_TRACE_KEYS <= set(env), ENVELOPE_TRACE_KEYS - set(env)
    assert env["analysis_type"] == analysis_type
    assert env["data_source"] == "stats_api"
    # 数据新鲜度字段必须存在（值可为 None，但键必须在，且不得伪造）
    assert "data_as_of" in env
    # 每个指标都必须在证据中有口径定义（可追溯）
    provenance = env["evidence"].get("metric_provenance", {})
    assert set(provenance.keys()) == set(env["metrics"].keys()), (
        "存在无口径定义的指标：" f"{set(env['metrics'].keys()) - set(provenance.keys())}"
    )
    for mid in env["metrics"]:
        assert mid in METRIC_DEFINITIONS, f"指标未在 definitions 注册：{mid}"
    # 每条规则结论引用的指标都必须真实存在于 metrics（可追溯）
    metric_keys = set(env["metrics"].keys())
    for f in env["findings"]:
        for ref in f.get("metric_refs", []):
            assert ref in metric_keys, f"finding {f['code']} 引用了不存在的指标 {ref}"
        assert f["severity"] in ("info", "warning", "critical")
    # 限制声明必须存在，且明确本地镜像/真实数据 NOT VERIFIED
    assert env["limitations"], "limitations 不得为空（必须声明本地镜像与未验证范围）"
    assert any("NOT VERIFIED" in x for x in env["limitations"]), env["limitations"]
    # 快照口径：非趋势/非预测
    assert env["time_range"]["kind"] == "snapshot"
    for bad in TREND_KEYS:
        assert not any(bad in k.lower() for k in metric_keys), f"出现疑似趋势指标：{bad}"


# ===========================================================================
# 场景① 店铺概览（后端 overview 聚合，纯后端、无 LLM）
# ===========================================================================
def test_scenario_1_store_overview_traceable(factory):
    with _api_client(factory, llm_client=None) as client:
        resp = client.get("/api/v1/analytics/store")
    assert resp.status_code == 200, resp.text
    env = resp.json()
    assert env["analysis_type"] == "store"
    assert env["data_source"] == "stats_api"
    assert env["data_as_of"] == CUTOFF_ISO  # 数据新鲜度来自最近成功同步
    # 概览聚合覆盖商品/订单/库存/同步
    metrics = env["metrics"]
    assert set(["products", "skus", "orders", "inventory", "sync"]) <= set(metrics)
    assert metrics["products"]["total"] == 5
    assert metrics["products"]["active"] == 4
    assert metrics["orders"]["total"] == 6
    assert metrics["inventory"]["low_stock_count"] == 2
    # 证据（stats 快照 + 新鲜度）可追溯
    assert env["evidence"]["stats_snapshot"] == metrics
    assert env["evidence"]["data_freshness"]["last_success_at"] == CUTOFF_ISO
    # 失败同步 -> 非阻断告警；真实数据未验证
    assert any("失败" in w for w in env["warnings"])
    assert any("NOT VERIFIED" in x for x in env["limitations"])
    assert env["data_sufficiency"]["sufficient"] is True


# ===========================================================================
# 场景② 商品分析（stats 聚合 + 规则结论 + LLM 叙述 Mock）
# ===========================================================================
def test_scenario_2_product_traceable_and_narrative_isolated(factory):
    mock = _mock_client(
        json_response={
            "summary": "商品总数 5，在架 4，软删除 1。",
            "key_observations": ["软删除商品保留可复活，非物理删除。"],
            "risks": ["存在被禁商品。"],
            "recommendations": ["核对被禁商品违规原因。"],
        }
    )
    with _api_client(factory, llm_client=mock) as client:
        resp = client.get("/api/v1/analytics/product")
    assert resp.status_code == 200, resp.text
    env = resp.json()
    _assert_traceable_envelope(env, analysis_type="product")

    assert env["data_as_of"] == CUTOFF_ISO
    m = env["metrics"]
    assert m["product.total"] == 5 and m["product.active"] == 4 and m["product.soft_deleted"] == 1
    assert m["sku.total"] == 2
    assert m["product.active_rate"] == round(4 / 5, 6)
    codes = _codes(env["findings"])
    assert {"PRODUCT_SOFT_DELETED", "PRODUCT_UNKNOWN_STATUS", "PRODUCT_BANNED_PRESENT"} <= codes
    # 建议（recommended_action）属于「建议」，与事实（指标/规则）分离
    assert any(f.get("recommended_action") for f in env["findings"])

    # 推断（LLM 叙述）与指标结构隔离：ai_insight 内不含 metrics 字段
    insight = env["ai_insight"]
    assert insight is not None
    assert insight["is_mock"] is True  # Mock 供应商 -> 真实模型联调 NOT VERIFIED
    assert "metrics" not in insight
    # 叙述数字均可在指标核对 -> verified True，无编造
    assert insight["verified"] is True
    assert insight["guard"]["fabricated_numbers"] == []
    assert any("NOT VERIFIED" in x for x in env["limitations"])


# ===========================================================================
# 场景③ 订单异常（金额按币种隔离、未知状态、缺币种）
# ===========================================================================
def test_scenario_3_order_anomaly_currency_isolated(factory):
    with _api_client(factory, llm_client=_disabled_client()) as client:
        resp = client.get("/api/v1/analytics/order")
    assert resp.status_code == 200, resp.text
    env = resp.json()
    _assert_traceable_envelope(env, analysis_type="order")

    m = env["metrics"]
    assert m["order.total"] == 6
    assert m["order.completed_count"] == 3
    assert m["order.completion_rate"] == round(3 / 6, 6)
    assert m["order.unknown_status_count"] == 1
    assert m["order.missing_currency_order_count"] == 1
    assert m["order.currency_count"] == 2
    # 金额按币种隔离：TWD / USD / 缺币种(None) 各自成桶，无跨币种合计字段
    buckets = {b["currency"]: b for b in m["order.amount_by_currency"]}
    assert buckets["TWD"]["total_amount"] == 175.0 and buckets["TWD"]["order_count"] == 4
    assert buckets["USD"]["total_amount"] == 10.0 and buckets["USD"]["order_count"] == 1
    assert buckets[None]["order_count"] == 1  # 缺币种单独桶，未并入任何币种
    assert "order.total_amount" not in m and "order.amount_total" not in m

    codes = _codes(env["findings"])
    assert {
        "ORDER_UNKNOWN_STATUS",
        "ORDER_MISSING_CURRENCY",
        "ORDER_MULTI_CURRENCY",
        "ORDER_CANCELLED_PRESENT",
        "ORDER_COMPLETED",
    } <= codes
    # 无可用 LLM：降级为仅事实，明确 NOT VERIFIED
    assert env["ai_insight"] is None
    assert env["is_mock"] is False


# ===========================================================================
# 场景④ 库存风险（阈值判定；缺失≠0；低库存占比）
# ===========================================================================
def test_scenario_4_inventory_risk_traceable(factory):
    with _api_client(factory, llm_client=_disabled_client()) as client:
        resp = client.get("/api/v1/analytics/inventory")
    assert resp.status_code == 200, resp.text
    env = resp.json()
    _assert_traceable_envelope(env, analysis_type="inventory")

    m = env["metrics"]
    assert m["inventory.low_stock_count"] == 2
    assert m["inventory.evaluated_count"] == 3
    assert m["inventory.no_available_count"] == 1
    assert m["inventory.no_threshold_count"] == 0
    assert m["inventory.low_stock_ratio"] == round(2 / 3, 6)

    findings = {f["code"]: f for f in env["findings"]}
    assert "INVENTORY_LOW_STOCK" in findings
    # 低库存占比 >= 0.5 -> critical（风险等级由规则确定性给出，非 LLM）
    assert findings["INVENTORY_LOW_STOCK"]["severity"] == "critical"
    assert "INVENTORY_NO_AVAILABLE" in findings
    assert env["ai_insight"] is None


# ===========================================================================
# 场景⑤ 日报（日报内容 = overview + 三分析 + 规则结论；数据截止=最近成功同步）
# ===========================================================================
def test_scenario_5_daily_report_traceable(factory):
    # 无数字的叙述（避免任何数字编造风险），用于日报 Mock LLM
    mock = _mock_client(
        json_response={
            "summary": "本报告基于后端聚合指标，仅作解释与建议，不含新增数字。",
            "key_observations": [],
            "risks": ["关注低库存与未完成订单。"],
            "recommendations": ["优先处理低库存与失败同步。"],
        }
    )
    with _api_client(factory, llm_client=mock) as client:
        resp = client.post(
            "/api/v1/operation-reports/generate",
            json={"report_type": "daily", "store_id": STORE_A},
        )
    assert resp.status_code == 200, resp.text
    rep = resp.json()
    assert rep["report_type"] == "daily"
    assert rep["status"] == "ready"
    assert rep["data_cutoff"] == CUTOFF_ISO  # 数据截止 = 最近成功同步
    assert rep["data_source"] == "stats_api"
    # Mock LLM 参与 -> is_mock True（真实模型联调 NOT VERIFIED）
    assert rep["is_mock"] is True
    # 内容是结构化总览 + 三分析，且含可追溯规则结论
    content = rep["content"]
    assert content["overview"]["products"]["total"] == 5
    assert set(content["analyses"].keys()) == {"product", "order", "inventory"}
    assert content["findings"], "日报应包含规则结论"
    assert all("analysis_type" in f and "metric_refs" in f for f in content["findings"])
    # 每类分析信封均可追溯（指标口径/证据/限制）
    for atype, env in content["analyses"].items():
        assert env["data_source"] == "stats_api"
        assert set(env["evidence"].get("metric_provenance", {}).keys()) == set(env["metrics"].keys())
        assert any("NOT VERIFIED" in x for x in env["limitations"])
    assert rep["limitations"] and any("NOT VERIFIED" in x for x in rep["limitations"])


# ===========================================================================
# 不编造：metric guard 识别叙述中的未验证数字
# ===========================================================================
def test_no_fabrication_guard_flags_unverified_numbers(factory):
    mock = _mock_client(
        json_response={
            "summary": "商品总数 5，预计下季度营收 888888 元。",  # 888888 无法在指标核对
            "key_observations": [],
            "risks": [],
            "recommendations": [],
        }
    )
    with _api_client(factory, llm_client=mock) as client:
        resp = client.get("/api/v1/analytics/product")
    env = resp.json()
    insight = env["ai_insight"]
    assert insight is not None
    assert insight["verified"] is False
    assert "888888" in insight["guard"]["fabricated_numbers"]
    assert any("未验证" in w for w in env["warnings"])
    assert any("未验证" in x for x in env["limitations"])
    # 事实（指标）不受叙述影响
    assert env["metrics"]["product.total"] == 5


# ===========================================================================
# 事实 / 推断 / 建议 分离：同一数据，注入叙述不改变事实
# ===========================================================================
def test_fact_inference_recommendation_separated(factory):
    mock = _mock_client(
        json_response={
            "summary": "商品总数 5，在架 4。",
            "key_observations": [],
            "risks": [],
            "recommendations": ["关注软删除商品。"],
        }
    )
    with _api_client(factory, llm_client=mock) as client:
        with_mock = client.get("/api/v1/analytics/product").json()
    with _api_client(factory, llm_client=_disabled_client()) as client:
        degraded = client.get("/api/v1/analytics/product").json()

    # 事实（metrics + 规则结论）在两种情况下完全一致 —— 推断不污染事实
    assert with_mock["metrics"] == degraded["metrics"]
    assert _codes(with_mock["findings"]) == _codes(degraded["findings"])
    # 推断存在差异：一处有 LLM 叙述（Mock），一处降级无
    assert with_mock["ai_insight"] is not None
    assert degraded["ai_insight"] is None
    assert "metrics" not in with_mock["ai_insight"]  # 叙述不携带/修改指标


# ===========================================================================
# REAL_LLM / REAL_DATA 缺 -> NOT VERIFIED（降级路径明确声明）
# ===========================================================================
def test_real_llm_and_data_not_verified_declared(factory):
    with _api_client(factory, llm_client=_disabled_client()) as client:
        env = client.get("/api/v1/analytics/product").json()
    assert env["ai_insight"] is None
    assert env["is_mock"] is False
    assert any(("AI 不可用" in w or "AI 洞察不可用" in w) for w in env["warnings"])
    assert any("真实模型联调 = NOT VERIFIED" in x for x in env["limitations"])
    assert any("真实平台数据核验 = NOT VERIFIED" in x for x in env["limitations"])


# ===========================================================================
# 数据不足：无数据时不下结论、不调用 LLM（不编造）
# ===========================================================================
def test_insufficient_data_no_conclusion_no_fabrication(factory):
    # 用 ORG_B（无任何数据）验证数据不足路径
    from app.api.analytics import get_analytics_llm_client
    from app.api.analytics import router as analytics_router
    from app.db.session import get_db
    from app.security.deps import get_tenant_context
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    api = FastAPI()
    api.include_router(analytics_router)

    def _db():
        sess = factory()
        try:
            yield sess
        finally:
            sess.close()

    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant_context] = lambda: _ctx(ORG_B)
    # 即便给出 Mock LLM，数据不足也不应产生 LLM 结论
    api.dependency_overrides[get_analytics_llm_client] = lambda: _mock_client(
        {"summary": "不应出现的推断", "key_observations": [], "risks": [], "recommendations": []}
    )
    with TestClient(api) as client:
        for atype in ("product", "order", "inventory"):
            env = client.get(f"/api/v1/analytics/{atype}").json()
            assert env["data_sufficiency"]["sufficient"] is False
            assert env["ai_insight"] is None
            assert any("数据不足" in x for x in env["limitations"])
