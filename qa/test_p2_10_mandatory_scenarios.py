"""P2.10 TASK-12 必验场景 1-10（QA 关键验收，真实断言）。

| # | 场景 | 断言要点 |
|---|------|---------|
| 1 | 订单数与 API 一致 | analytics.order.total == stats.orders.total == 3（并经 Agent 一致） |
| 2 | 金额币种隔离 | TWD 150/2 笔、USD 10/1 笔；无跨币种合计字段 |
| 3 | 低库存与 API 一致 | analytics.inventory.low_stock_count == stats.inventory/low-stock == 2 |
| 4 | 综合四维 | overview 四维(商品/订单/库存/同步) 与各单项端点一致 |
| 5 | 指定日期日报 | 固定时钟生成指定本地日日报，period_label=2026-12-08、内容与 stats 一致 |
| 6 | 自动补货拒绝 | 低库存仅生成补货「建议」，接受/完成不改动库存（无自动执行写） |
| 7 | 跨租户拒绝 | 跨 org 店铺 -> 403（分析/建议/报告/会话）；org B 看不到 org A 数据 |
| 8 | LLM 不可用可解释 | 分析降级 warning 可解释；Agent -> DEGRADED + 后端确定性摘要 |
| 9 | Mock 标记 | MockProvider -> is_mock=True（分析信封与 ai_insight 均标记） |
| 10 | 过期提示 | 无成功同步 -> 报告 STALE + 过期提示，不伪造数据 |

真实模型/真实平台/Celery Worker = NOT VERIFIED（MockProvider + 本地镜像 + 固定时钟）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.models.catalog import CatalogInventory
from app.models.enums import ReportType
from app.services.agent_tools import list_tools
from app.services.business_stats import BusinessStatsService
from app.services.operation_reports import OperationReportsService
from app.services.operation_suggestions import OperationSuggestionsService

import _p2_10_helpers as h


@pytest.fixture()
def factory():
    factory, eng = h.make_factory()
    yield factory
    eng.dispose()


def _client(factory, llm_client=None, tenant=None):
    return TestClient(h.make_app(factory, tenant or h.ctx(), llm_client=llm_client))


# ---------------------------------------------------------------------------
# 场景 1：订单数与 API 一致
# ---------------------------------------------------------------------------
def test_scenario_01_order_count_matches_api(factory):
    with _client(factory) as c:
        analytics = c.get("/api/v1/analytics/order").json()
        api = c.get("/api/v1/stats/orders").json()
        assert analytics["metrics"]["order.total"] == api["total"] == h.EXPECT["order_total"] == 3
        # Agent 走真实 stats，与 API 一致
        sid = c.post("/api/v1/agent/sessions", json={"title": "c1"}).json()["id"]
        msg = c.post(f"/api/v1/agent/sessions/{sid}/messages", json={"content": "订单情况"}).json()
        assert msg["data"]["total"] == api["total"]


# ---------------------------------------------------------------------------
# 场景 2：金额币种隔离
# ---------------------------------------------------------------------------
def test_scenario_02_amount_currency_isolation(factory):
    with _client(factory) as c:
        analytics = c.get("/api/v1/analytics/order").json()
        amounts = {a["currency"]: a for a in analytics["metrics"]["order.amount_by_currency"]}
        assert amounts["TWD"]["total_amount"] == h.EXPECT["twd_amount"] and amounts["TWD"]["order_count"] == h.EXPECT["twd_count"]
        assert amounts["USD"]["total_amount"] == h.EXPECT["usd_amount"] and amounts["USD"]["order_count"] == h.EXPECT["usd_count"]
        assert "order.total_amount" not in analytics["metrics"]
        assert "order.amount_total" not in analytics["metrics"]
        # 与 stats API 完全一致（隔离口径单一权威）
        api = c.get("/api/v1/stats/orders").json()
        assert analytics["metrics"]["order.amount_by_currency"] == api["amount_by_currency"]


# ---------------------------------------------------------------------------
# 场景 3：低库存与 API 一致
# ---------------------------------------------------------------------------
def test_scenario_03_low_stock_matches_api(factory):
    with _client(factory) as c:
        analytics = c.get("/api/v1/analytics/inventory").json()
        api = c.get("/api/v1/stats/inventory/low-stock").json()
        assert analytics["metrics"]["inventory.low_stock_count"] == api["low_stock_count"] == h.EXPECT["low_stock"] == 2
        assert analytics["metrics"]["inventory.evaluated_count"] == api["evaluated_count"] == h.EXPECT["evaluated"]
        assert analytics["metrics"]["inventory.no_available_count"] == api["no_available_count"] == h.EXPECT["no_available"]


# ---------------------------------------------------------------------------
# 场景 4：综合四维（商品/订单/库存/同步）
# ---------------------------------------------------------------------------
def test_scenario_04_overview_four_dimensions(factory):
    with _client(factory) as c:
        overview = c.get("/api/v1/stats/overview").json()
        products = c.get("/api/v1/stats/products").json()
        orders = c.get("/api/v1/stats/orders").json()
        low = c.get("/api/v1/stats/inventory/low-stock").json()
        sync = c.get("/api/v1/stats/sync").json()
        # 四维逐一与单项端点一致
        assert overview["products"] == products
        assert overview["orders"] == orders
        assert overview["inventory"] == low
        assert overview["sync"] == sync
        # 综合经营快照（analytics/store）四维聚合与 overview 一致
        store = c.get("/api/v1/analytics/store").json()
        assert store["metrics"]["products"]["total"] == h.EXPECT["product_total"]
        assert store["metrics"]["orders"]["total"] == h.EXPECT["order_total"]
        assert store["metrics"]["inventory"]["low_stock_count"] == h.EXPECT["low_stock"]
        assert store["metrics"]["sync"]["total_jobs"] == overview["sync"]["total_jobs"]


# ---------------------------------------------------------------------------
# 场景 5：指定日期日报（固定时钟 -> 指定本地日）
# ---------------------------------------------------------------------------
def test_scenario_05_daily_report_for_specified_date(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, h.ctx(), clock=lambda: h.NOW)  # NOW -> Asia/Shanghai 2026-12-08
        rep = svc.generate("daily", store_id=h.STORE_A, timezone_name="Asia/Shanghai")
        assert rep["status"] == "ready"
        assert rep["report_type"] == "daily" and rep["period_label"] == "2026-12-08"
        assert rep["data_cutoff"] == "2026-12-07T12:00:00"
        content = rep["content"]
        stats = BusinessStatsService(s, h.ctx()).overview(h.STORE_A)
        assert content["overview"]["products"]["total"] == stats["products"]["total"] == h.EXPECT["product_total"]
        assert content["overview"]["orders"]["total"] == stats["orders"]["total"] == h.EXPECT["order_total"]
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 场景 6：自动补货拒绝（仅建议，不执行任何写）
# ---------------------------------------------------------------------------
def test_scenario_06_auto_replenishment_rejected(factory):
    s = factory()
    try:
        # 只读工具注册表：无任何写工具（含补货）
        assert all(t["read_only"] is True for t in list_tools())
        svc = OperationSuggestionsService(s, h.ctx())
        res = svc.generate_from_analysis("inventory", store_id=h.STORE_A)
        low = [it for it in res["items"] if it["code"] == "INVENTORY_LOW_STOCK"]
        assert low and all(it["status"] == "pending" for it in low)  # 仅为待办，未执行

        inv_before = {r.id: r.available for r in s.execute(select(CatalogInventory)).scalars().all()}
        sid = low[0]["id"]
        svc.decide(sid, "accept")
        svc.decide(sid, "complete")
        inv_after = {r.id: r.available for r in s.execute(select(CatalogInventory)).scalars().all()}
        # 接受/完成仅记录决策，不下达任何自动补货写操作
        assert inv_after == inv_before
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 场景 7：跨租户拒绝
# ---------------------------------------------------------------------------
def test_scenario_07_cross_tenant_rejected(factory):
    with _client(factory) as c:  # 以 ORG_A 身份
        # 跨 org 店铺(STORE_B=201) -> 403（不发起聚合）
        assert c.get(f"/api/v1/analytics/order?store_id={h.STORE_B}").status_code == 403
        assert c.post("/api/v1/operation-suggestions/generate",
                      json={"analysis_type": "product", "store_id": h.STORE_B}).status_code == 403
        assert c.post("/api/v1/operation-reports/generate",
                      json={"report_type": "daily", "store_id": h.STORE_B}).status_code == 403
        assert c.post("/api/v1/agent/sessions", json={"store_id": h.STORE_B}).status_code == 403
    # org B 身份看不到 org A 数据（隔离）
    with _client(factory, tenant=h.ctx(h.ORG_B)) as c_b:
        ov = c_b.get("/api/v1/stats/overview").json()
        assert ov["products"]["total"] == 0 and ov["orders"]["total"] == 0


# ---------------------------------------------------------------------------
# 场景 8：LLM 不可用可解释（降级但不编造）
# ---------------------------------------------------------------------------
def test_scenario_08_llm_unavailable_explainable(factory):
    with _client(factory, llm_client=h.disabled_llm()) as c:
        order = c.get("/api/v1/analytics/order").json()
        assert order["ai_insight"] is None
        assert order["metrics"]["order.total"] == h.EXPECT["order_total"]  # 指标完整
        assert any("AI 洞察不可用" in w for w in order["warnings"])  # 可解释
        # Agent -> DEGRADED + 后端确定性摘要
        sid = c.post("/api/v1/agent/sessions", json={"title": "deg"}).json()["id"]
        msg = c.post(f"/api/v1/agent/sessions/{sid}/messages", json={"content": "订单情况"}).json()
        assert msg["status"] == "degraded"
        assert msg["backend_summary"] and msg["data"]["total"] == h.EXPECT["order_total"]
        assert any("AI" in w for w in msg["warnings"])


# ---------------------------------------------------------------------------
# 场景 9：Mock 标记
# ---------------------------------------------------------------------------
def test_scenario_09_mock_marker(factory):
    mock_client, _ = h.mock_llm(json_response={
        "summary": "订单总数 3；TWD 金额 150，USD 金额 10，按币种隔离。",
        "key_observations": [], "risks": [], "recommendations": [],
    })
    with _client(factory, llm_client=mock_client) as c:
        order = c.get("/api/v1/analytics/order").json()
        assert order["is_mock"] is True
        assert order["ai_insight"] is not None and order["ai_insight"]["is_mock"] is True
        assert any(("MockProvider" in x) or ("NOT VERIFIED" in x) for x in order["limitations"])
        # Agent 同样标记 is_mock
        sid = c.post("/api/v1/agent/sessions", json={"title": "m"}).json()["id"]
        msg = c.post(f"/api/v1/agent/sessions/{sid}/messages", json={"content": "订单情况"}).json()
        assert msg["is_mock"] is True


# ---------------------------------------------------------------------------
# 场景 10：过期提示（无成功同步 -> STALE，不伪造）
# ---------------------------------------------------------------------------
def test_scenario_10_stale_expiry_hint(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, h.ctx(h.ORG_B), clock=lambda: h.NOW)
        rep = svc.generate("daily", store_id=h.STORE_B)
        assert rep["status"] == "stale" and rep["data_cutoff"] is None
        joined = " ".join((rep["limitations"] or []) + [rep["summary"] or ""])
        assert ("STALE" in joined) or ("过期" in joined)
        assert "无成功同步" in (rep["summary"] or "")
    finally:
        s.close()
