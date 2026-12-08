"""P2.10-08 定时日报 / 周报 测试（周期/时区/幂等/重新生成/无同步标过期/调度/API）。

覆盖验收：
- 周期计算（本地日 / ISO 周，含时区换算，UTC 存储）；
- 生成：数据截止=最近成功同步；结构化内容（总览+三分析+结论）；READY；
- **无成功同步 -> STALE（不伪造数据）**；
- **幂等**：同周期+数据截止重复生成返回既有（不重复）；**重新生成** version 递增且保留历史；
- 调度：开关/时区配置；`run_due` 到点且本周期未生成才生成（幂等）；
- REST API：schedules / generate / list / get / regenerate。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models.catalog import CatalogInventory, CatalogOrder, CatalogProduct
from app.models.enums import Platform, StoreStatus, SyncJobStatus, SyncJobType, SyncResource
from app.models.inventory_threshold import InventoryThreshold
from app.models.organization import Organization
from app.models.store import Store
from app.models.sync import SyncJob
from app.security.tenant import TenantContext
from app.services.operation_reports import (
    OperationReportsService,
    compute_period,
    resolve_tz,
)
from app.models.enums import ReportType

ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201
USER = 7
CUTOFF = datetime(2026, 12, 7, 12, 0, 0)  # naive UTC
NOW = datetime(2026, 12, 8, 1, 0, 0, tzinfo=timezone.utc)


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
            CatalogProduct(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=1, item_name="P1", item_status="NORMAL", is_deleted=False),
            CatalogProduct(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=2, item_name="P2", item_status="BANNED", is_deleted=False),
            CatalogOrder(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                         external_order_sn="A1", order_status="COMPLETED", order_status_raw="COMPLETED",
                         currency="TWD", total_amount=100),
            CatalogInventory(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             stock_key="1:", external_item_id=1, external_model_id=None,
                             available=1, is_deleted=False),
            InventoryThreshold(id=1, organization_id=ORG_A, store_id=STORE_A, scope_key="", low_stock_threshold=5),
            SyncJob(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                    resource=SyncResource.PRODUCTS, job_type=SyncJobType.FULL, status=SyncJobStatus.SUCCESS,
                    idempotency_key="k1", job_ref="sj_1", finished_at=CUTOFF),
        ])
        s.commit()
    yield sessionmaker(bind=eng, expire_on_commit=False, class_=Session)
    eng.dispose()


def _ctx(org=ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=USER, role="admin")


def _svc(factory, org=ORG_A) -> OperationReportsService:
    return OperationReportsService(factory(), _ctx(org), clock=lambda: NOW)


# ---------------------------------------------------------------------------
# 周期 / 时区
# ---------------------------------------------------------------------------
def test_compute_period_daily_and_weekly_with_tz():
    daily = compute_period(ReportType.DAILY, NOW, "Asia/Shanghai")
    assert daily["label"] == "2026-12-08"
    assert daily["key"] == "daily:2026-12-08"
    # 本地 00:00 (+8) -> UTC 前一日 16:00
    assert daily["start"] == datetime(2026, 12, 7, 16, 0, 0)

    weekly = compute_period(ReportType.WEEKLY, NOW, "Asia/Shanghai")
    assert weekly["key"].startswith("weekly:2026-W")
    assert weekly["label"].startswith("2026-W")
    # 周一本地 00:00 = 2026-12-07（周二回退到周一）
    assert weekly["start"] == datetime(2026, 12, 6, 16, 0, 0)

    utc = compute_period(ReportType.DAILY, NOW, "UTC")
    assert utc["start"] == datetime(2026, 12, 8, 0, 0, 0)
    # resolve_tz 可用（zoneinfo 或固定偏移回退）
    assert resolve_tz("Asia/Shanghai") is not None


# ---------------------------------------------------------------------------
# 生成 / 数据截止 / 幂等 / 重新生成
# ---------------------------------------------------------------------------
def test_generate_ready_with_cutoff_and_content(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, _ctx(), clock=lambda: NOW)
        rep = svc.generate("daily", store_id=STORE_A)
        assert rep["status"] == "ready"
        assert rep["report_type"] == "daily"
        assert rep["data_cutoff"] == "2026-12-07T12:00:00"
        assert rep["data_source"] == "stats_api"
        assert rep["is_mock"] is False
        assert rep["summary"] and "数据截止" in rep["summary"]
        content = rep["content"]
        assert content["overview"]["products"]["total"] == 2
        assert set(content["analyses"].keys()) == {"product", "order", "inventory"}
        # 规则结论来自后端（可追溯）
        assert isinstance(content["findings"], list) and content["findings"]
    finally:
        s.close()


def test_idempotent_generate_returns_existing(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, _ctx(), clock=lambda: NOW)
        first = svc.generate("daily", store_id=STORE_A)
        second = svc.generate("daily", store_id=STORE_A)
        assert second["id"] == first["id"]
        assert second.get("idempotent") is True
    finally:
        s.close()


def test_regenerate_increments_version_keeps_history(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, _ctx(), clock=lambda: NOW)
        first = svc.generate("daily", store_id=STORE_A)
        assert first["version"] == 1
        regen = svc.regenerate(first["id"])
        assert regen["version"] == 2
        assert regen["trigger"] == "regenerate"
        assert regen["id"] != first["id"]
        assert regen["period_key"] == first["period_key"]
        # 历史仍在（两条）
        all_reports = svc.list_reports(report_type="daily", store_id=STORE_A)
        assert len(all_reports) == 2
    finally:
        s.close()


def test_no_sync_marks_stale_not_fabricated(factory):
    s = factory()
    try:
        # org B 无任何同步 -> 数据截止未知 -> STALE
        svc = OperationReportsService(s, _ctx(ORG_B), clock=lambda: NOW)
        rep = svc.generate("daily", store_id=STORE_B)
        assert rep["status"] == "stale"
        assert rep["data_cutoff"] is None
        assert any("STALE" in x or "过期" in x for x in (rep["limitations"] or []))
        assert any("无成功同步" in x for x in [rep["summary"]])
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 调度：配置 + run_due 到点/幂等
# ---------------------------------------------------------------------------
def test_schedule_update_and_run_due(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, _ctx(), clock=lambda: NOW)
        sched = svc.update_schedule(
            "daily", enabled=True, timezone_name="Asia/Shanghai",
            schedule_hour=0, schedule_minute=0, store_id=STORE_A,
        )
        assert sched["enabled"] is True and sched["timezone"] == "Asia/Shanghai"
        assert len(svc.get_schedules()) == 1

        # 到点（00:00 本地；NOW=本地 09:00）且本周期未生成 -> 生成
        first_run = svc.run_due(NOW)
        assert len(first_run) == 1 and first_run[0]["status"] == "ready"
        # 同周期再来一次 -> 幂等，不再生成
        second_run = svc.run_due(NOW)
        assert second_run == []
        # 调度标记已运行本周期
        assert svc.get_schedules()[0]["last_period_key"] == "daily:2026-12-08"
    finally:
        s.close()


def test_schedule_disabled_not_run(factory):
    s = factory()
    try:
        svc = OperationReportsService(s, _ctx(), clock=lambda: NOW)
        svc.update_schedule("daily", enabled=False, timezone_name="UTC",
                            schedule_hour=0, schedule_minute=0, store_id=STORE_A)
        assert svc.run_due(NOW) == []
    finally:
        s.close()


# ---------------------------------------------------------------------------
# API 冒烟
# ---------------------------------------------------------------------------
def test_reports_api_smoke(factory):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.operation_reports import get_reports_llm_client, router as reports_router
    from app.db.session import get_db
    from app.security.deps import get_tenant_context

    app = FastAPI()
    app.include_router(reports_router)

    def _db():
        sess = factory()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant_context] = lambda: _ctx()
    app.dependency_overrides[get_reports_llm_client] = lambda: None
    with TestClient(app) as client:
        r = client.put("/api/v1/operation-reports/schedules", json={
            "report_type": "daily", "enabled": True, "timezone": "UTC",
            "schedule_hour": 8, "schedule_minute": 0, "store_id": STORE_A,
        })
        assert r.status_code == 200
        assert client.get("/api/v1/operation-reports/schedules").json()["total"] == 1
        gen = client.post("/api/v1/operation-reports/generate", json={"report_type": "daily", "store_id": STORE_A})
        assert gen.status_code == 200, gen.text
        rid = gen.json()["id"]
        assert client.get(f"/api/v1/operation-reports/{rid}").status_code == 200
        assert client.get("/api/v1/operation-reports").json()["total"] >= 1
        reg = client.post(f"/api/v1/operation-reports/{rid}/regenerate")
        assert reg.status_code == 200 and reg.json()["version"] == 2
        assert client.get("/api/v1/operation-reports/99999").status_code == 404
