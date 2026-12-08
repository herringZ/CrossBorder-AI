"""P2.10-07/08 QA 测试矩阵：运营建议/待办 + 定时日报/周报。

覆盖（关键断言均真实执行）：
运营建议：
- 从分析结论生成建议（幂等去重，重复生成不新增）；
- 库存低库存 -> 生成可执行 INVENTORY_LOW_STOCK 建议（补货建议 = 仅记录，不自动执行）；
- 状态机 PENDING→ACCEPTED/DISMISSED、ACCEPTED→COMPLETED、DISMISSED/COMPLETED→PENDING；
- 非法流转拒绝；**只记录决策，不改动任何业务表（自动补货拒绝：绝不写库存/商品/订单）**；
- 租户隔离（跨 org 不可见）；人工录入；按状态筛选。
定时日报/周报：
- 周期计算（本地日 / ISO 周 / 时区换算，UTC 存储）；
- 生成 READY（数据截止=最近成功同步，结构化内容：总览+三分析+结论）；
- **无成功同步 -> STALE（不伪造数据，过期提示）**；
- 幂等（同周期+截止重复返回既有）；重新生成 version 递增且保留历史；
- 调度：开关/时区；run_due 到点且本周期未生成才生成；禁用不跑。

真实平台/Celery Worker = NOT VERIFIED（本地镜像 + 固定时钟确定性驱动）。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.models.catalog import CatalogInventory, CatalogOrder, CatalogProduct
from app.services.operation_reports import OperationReportsService, compute_period, resolve_tz
from app.services.operation_suggestions import (
    InvalidTransition,
    OperationSuggestionsService,
    SuggestionNotFound,
)
from app.models.enums import ReportType

import _p2_10_helpers as h


@pytest.fixture()
def factory():
    factory, eng = h.make_factory()
    yield factory
    eng.dispose()


# ===========================================================================
# 运营建议 / 待办
# ===========================================================================
def test_generate_from_analysis_idempotent(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, h.ctx())
        first = svc.generate_from_analysis("product", store_id=h.STORE_A)
        assert first["created_count"] >= 1 and first["items"]
        for it in first["items"]:
            assert it["priority"] in ("low", "medium", "high", "critical")
            assert it["status"] == "pending" and it["source"] == "analysis"
            assert it["recommended_action"] or it["priority"] in ("high", "critical")
        second = svc.generate_from_analysis("product", store_id=h.STORE_A)
        assert second["created_count"] == 0 and second["skipped_count"] >= first["created_count"]
    finally:
        s.close()


def test_generate_inventory_low_stock_restock_recommendation(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, h.ctx())
        res = svc.generate_from_analysis("inventory", store_id=h.STORE_A)
        assert res["created_count"] >= 1
        low = [it for it in res["items"] if it["code"] == "INVENTORY_LOW_STOCK"]
        assert low, "应生成 INVENTORY_LOW_STOCK 建议"
        # 补货建议仅为「记录」，状态 pending，未触发任何执行
        assert all(it["status"] == "pending" for it in low)
        assert any("补货" in (it["recommended_action"] or "") for it in low)
    finally:
        s.close()


def test_decision_state_machine_and_no_business_write(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, h.ctx())
        sid = svc.generate_from_analysis("inventory", store_id=h.STORE_A)["items"][0]["id"]

        # 业务表基线（决策不应改动任何业务数据 -> 自动补货被拒绝）
        before = {
            "products": s.execute(select(func.count()).select_from(CatalogProduct)).scalar(),
            "orders": s.execute(select(func.count()).select_from(CatalogOrder)).scalar(),
            "inventory": s.execute(select(func.count()).select_from(CatalogInventory)).scalar(),
        }
        inv_before = {r.id: r.available for r in s.execute(select(CatalogInventory)).scalars().all()}

        assert svc.decide(sid, "accept", note="同意处理")["status"] == "accepted"
        done = svc.decide(sid, "complete")
        assert done["status"] == "completed" and done["decided_by_user_id"] == h.USER
        assert svc.decide(sid, "reopen")["status"] == "pending"
        assert svc.decide(sid, "dismiss")["status"] == "dismissed"

        after = {
            "products": s.execute(select(func.count()).select_from(CatalogProduct)).scalar(),
            "orders": s.execute(select(func.count()).select_from(CatalogOrder)).scalar(),
            "inventory": s.execute(select(func.count()).select_from(CatalogInventory)).scalar(),
        }
        assert after == before  # 无任何业务写
        inv_after = {r.id: r.available for r in s.execute(select(CatalogInventory)).scalars().all()}
        assert inv_after == inv_before  # 库存（自动补货目标）未被改动
    finally:
        s.close()


def test_invalid_transition_rejected(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, h.ctx())
        sid = svc.generate_from_analysis("product", store_id=h.STORE_A)["items"][0]["id"]
        with pytest.raises(InvalidTransition):
            svc.decide(sid, "complete")  # PENDING 不能直接 complete
        with pytest.raises(InvalidTransition):
            svc.decide(sid, "bogus")
    finally:
        s.close()


def test_tenant_isolation_and_manual_create(factory):
    s = factory()
    try:
        svc_a = OperationSuggestionsService(s, h.ctx(h.ORG_A))
        manual = svc_a.create(title="人工待办：核对库存", detail="手动录入", priority="high")
        assert manual["source"] == "manual" and manual["status"] == "pending"
        svc_b = OperationSuggestionsService(s, h.ctx(h.ORG_B))
        assert svc_b.list() == []
        with pytest.raises(SuggestionNotFound):
            svc_b.get(manual["id"])
    finally:
        s.close()


def test_list_filters_by_status(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, h.ctx())
        sid = svc.generate_from_analysis("product", store_id=h.STORE_A)["items"][0]["id"]
        svc.decide(sid, "dismiss")
        assert all(x["status"] == "pending" for x in svc.list(status="pending"))
        assert any(x["id"] == sid for x in svc.list(status="dismissed"))
    finally:
        s.close()


# ===========================================================================
# 定时日报 / 周报
# ===========================================================================
def test_compute_period_daily_weekly_tz():
    daily = compute_period(ReportType.DAILY, h.NOW, "Asia/Shanghai")
    assert daily["label"] == "2026-12-08" and daily["key"] == "daily:2026-12-08"
    assert daily["start"] == datetime(2026, 12, 7, 16, 0, 0)  # 本地 00:00 +8 -> UTC 前日 16:00
    weekly = compute_period(ReportType.WEEKLY, h.NOW, "Asia/Shanghai")
    assert weekly["key"].startswith("weekly:2026-W")
    assert compute_period(ReportType.DAILY, h.NOW, "UTC")["start"] == datetime(2026, 12, 8, 0, 0, 0)
    assert resolve_tz("Asia/Shanghai") is not None


def test_generate_ready_with_cutoff_and_content(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, h.ctx(), clock=lambda: h.NOW)
        rep = svc.generate("daily", store_id=h.STORE_A)
        assert rep["status"] == "ready" and rep["report_type"] == "daily"
        assert rep["period_label"] == "2026-12-08"  # 指定日期（Asia/Shanghai 本地日）
        assert rep["data_cutoff"] == "2026-12-07T12:00:00"
        assert rep["data_source"] == "stats_api" and rep["is_mock"] is False
        assert "数据截止" in rep["summary"]
        content = rep["content"]
        assert content["overview"]["products"]["total"] == h.EXPECT["product_total"]
        assert set(content["analyses"].keys()) == {"product", "order", "inventory"}
        assert isinstance(content["findings"], list) and content["findings"]
    finally:
        s.close()


def test_idempotent_and_regenerate(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, h.ctx(), clock=lambda: h.NOW)
        first = svc.generate("daily", store_id=h.STORE_A)
        second = svc.generate("daily", store_id=h.STORE_A)
        assert second["id"] == first["id"] and second.get("idempotent") is True
        regen = svc.regenerate(first["id"])
        assert regen["version"] == 2 and regen["trigger"] == "regenerate" and regen["id"] != first["id"]
        assert len(svc.list_reports(report_type="daily", store_id=h.STORE_A)) == 2  # 保留历史
    finally:
        s.close()


def test_no_sync_marks_stale_not_fabricated(factory):
    s = factory()
    try:
        # ORG_B / STORE_B 无任何同步 -> 数据截止未知 -> STALE（过期提示，不伪造）
        svc = OperationReportsService(s, h.ctx(h.ORG_B), clock=lambda: h.NOW)
        rep = svc.generate("daily", store_id=h.STORE_B)
        assert rep["status"] == "stale" and rep["data_cutoff"] is None
        assert any("STALE" in x or "过期" in x for x in (rep["limitations"] or []))
        assert any("无成功同步" in x for x in [rep["summary"]])
    finally:
        s.close()


def test_schedule_run_due_and_disable(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, h.ctx(), clock=lambda: h.NOW)
        sched = svc.update_schedule("daily", enabled=True, timezone_name="Asia/Shanghai",
                                    schedule_hour=0, schedule_minute=0, store_id=h.STORE_A)
        assert sched["enabled"] is True and sched["timezone"] == "Asia/Shanghai"
        first_run = svc.run_due(h.NOW)
        assert len(first_run) == 1 and first_run[0]["status"] == "ready"
        assert svc.run_due(h.NOW) == []  # 同周期幂等
        assert svc.get_schedules()[0]["last_period_key"] == "daily:2026-12-08"

        # 禁用 -> 不跑
        svc.update_schedule("weekly", enabled=False, timezone_name="UTC",
                            schedule_hour=0, schedule_minute=0, store_id=h.STORE_A)
        assert all(r.get("report_type") != "weekly" for r in svc.run_due(h.NOW))
    finally:
        s.close()


def test_reports_api_smoke(factory):
    from fastapi.testclient import TestClient

    app = h.make_app(factory, h.ctx(), llm_client=None)
    with TestClient(app) as c:
        r = c.put("/api/v1/operation-reports/schedules", json={
            "report_type": "daily", "enabled": True, "timezone": "UTC",
            "schedule_hour": 8, "schedule_minute": 0, "store_id": h.STORE_A,
        })
        assert r.status_code == 200
        assert c.get("/api/v1/operation-reports/schedules").json()["total"] == 1
        gen = c.post("/api/v1/operation-reports/generate", json={"report_type": "daily", "store_id": h.STORE_A})
        assert gen.status_code == 200, gen.text
        rid = gen.json()["id"]
        assert c.get(f"/api/v1/operation-reports/{rid}").status_code == 200
        assert c.get("/api/v1/operation-reports").json()["total"] >= 1
        reg = c.post(f"/api/v1/operation-reports/{rid}/regenerate")
        assert reg.status_code == 200 and reg.json()["version"] == 2
        assert c.get("/api/v1/operation-reports/99999").status_code == 404
