"""P2.10-07 运营建议 / 待办 测试（幂等生成 + 状态机 + 只记录决策 + 租户隔离）。

覆盖验收：
- 从分析结论生成建议（仅可执行/高严重度），**幂等**（重复生成不新增重复待办）；
- 状态机 PENDING→ACCEPTED/DISMISSED、ACCEPTED→COMPLETED、DISMISSED/COMPLETED→PENDING（reopen）；
- 非法流转拒绝；**只记录决策，不执行任何业务写**（业务表不变）；
- 租户隔离（跨 org 不可见/不可取）；人工录入。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models.catalog import CatalogInventory, CatalogOrder, CatalogProduct, CatalogProductSku
from app.models.enums import Platform, StoreStatus, SyncJobStatus, SyncJobType, SyncResource
from app.models.inventory_threshold import InventoryThreshold
from app.models.organization import Organization
from app.models.store import Store
from app.models.sync import SyncJob
from app.security.tenant import TenantContext
from app.services.operation_suggestions import (
    InvalidTransition,
    OperationSuggestionsService,
    SuggestionNotFound,
)

ORG_A, ORG_B = 1, 2
STORE_A = 101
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
            CatalogProduct(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=1, item_name="P1", item_status="NORMAL", is_deleted=False),
            CatalogProduct(id=2, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=2, item_name="P2", item_status="BANNED", is_deleted=False),
            CatalogProduct(id=3, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                           external_item_id=3, item_name="P3", item_status="NORMAL", is_deleted=True),
            CatalogInventory(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                             stock_key="1:", external_item_id=1, external_model_id=None,
                             available=1, is_deleted=False),
            InventoryThreshold(id=1, organization_id=ORG_A, store_id=STORE_A, scope_key="", low_stock_threshold=5),
        ])
        now = datetime.utcnow()
        s.add(SyncJob(id=1, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                      resource=SyncResource.PRODUCTS, job_type=SyncJobType.FULL, status=SyncJobStatus.SUCCESS,
                      idempotency_key="k1", job_ref="sj_1", finished_at=now - timedelta(minutes=5)))
        s.commit()
    yield sessionmaker(bind=eng, expire_on_commit=False, class_=Session)
    eng.dispose()


def _ctx(org=ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=USER, role="admin")


def test_generate_from_analysis_is_idempotent(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, _ctx())
        first = svc.generate_from_analysis("product", store_id=STORE_A)
        assert first["created_count"] >= 1
        assert first["items"], "应至少生成一条建议"
        # 每条都必须可追溯：要么有推荐动作，要么高严重度
        for it in first["items"]:
            assert it["priority"] in ("low", "medium", "high", "critical")
            assert it["status"] == "pending"
            assert it["source"] == "analysis"
            assert it["recommended_action"] or it["priority"] in ("high", "critical")
        # 幂等：再次生成不新增
        second = svc.generate_from_analysis("product", store_id=STORE_A)
        assert second["created_count"] == 0
        assert second["skipped_count"] >= first["created_count"]
    finally:
        s.close()


def test_generate_inventory_low_stock_actionable(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, _ctx())
        res = svc.generate_from_analysis("inventory", store_id=STORE_A)
        assert res["created_count"] >= 1
        codes = {it["code"] for it in res["items"]}
        assert "INVENTORY_LOW_STOCK" in codes
    finally:
        s.close()


def test_decision_state_machine_and_no_business_write(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, _ctx())
        gen = svc.generate_from_analysis("product", store_id=STORE_A)
        sid = gen["items"][0]["id"]

        # 记录业务表基线：决策不应改变任何业务数据
        before_products = s.execute(select(func.count()).select_from(CatalogProduct)).scalar()
        before_orders = s.execute(select(func.count()).select_from(CatalogOrder)).scalar()

        # PENDING --accept--> ACCEPTED
        accepted = svc.decide(sid, "accept", note="同意处理")
        assert accepted["status"] == "accepted"
        assert accepted["decided_by_user_id"] == USER
        assert accepted["decided_at"] is not None
        # ACCEPTED --complete--> COMPLETED
        completed = svc.decide(sid, "complete")
        assert completed["status"] == "completed"
        # COMPLETED --reopen--> PENDING
        reopened = svc.decide(sid, "reopen")
        assert reopened["status"] == "pending"
        # PENDING --dismiss--> DISMISSED
        dismissed = svc.decide(sid, "dismiss")
        assert dismissed["status"] == "dismissed"

        # 决策不改动业务表（只读业务）
        assert s.execute(select(func.count()).select_from(CatalogProduct)).scalar() == before_products
        assert s.execute(select(func.count()).select_from(CatalogOrder)).scalar() == before_orders
    finally:
        s.close()


def test_invalid_transition_rejected(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, _ctx())
        sid = svc.generate_from_analysis("product", store_id=STORE_A)["items"][0]["id"]
        # PENDING 不能直接 complete
        with pytest.raises(InvalidTransition):
            svc.decide(sid, "complete")
        # 未知动作
        with pytest.raises(InvalidTransition):
            svc.decide(sid, "bogus")
    finally:
        s.close()


def test_tenant_isolation_and_manual_create(factory):
    s = factory()
    try:
        svc_a = OperationSuggestionsService(s, _ctx(ORG_A))
        manual = svc_a.create(title="人工待办：核对库存", detail="手动录入", priority="high")
        assert manual["source"] == "manual" and manual["status"] == "pending"

        # org B 看不到 org A 的建议
        svc_b = OperationSuggestionsService(s, _ctx(ORG_B))
        assert svc_b.list() == []
        with pytest.raises(SuggestionNotFound):
            svc_b.get(manual["id"])
    finally:
        s.close()


def test_list_filters_by_status(factory):
    s = factory()
    try:
        svc = OperationSuggestionsService(s, _ctx())
        gen = svc.generate_from_analysis("product", store_id=STORE_A)
        sid = gen["items"][0]["id"]
        svc.decide(sid, "dismiss")
        pending = svc.list(status="pending")
        dismissed = svc.list(status="dismissed")
        assert all(x["status"] == "pending" for x in pending)
        assert any(x["id"] == sid for x in dismissed)
    finally:
        s.close()


def test_suggestions_api_smoke(factory):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.operation_suggestions import get_suggestions_llm_client, router as sug_router
    from app.db.session import get_db
    from app.security.deps import get_tenant_context

    app = FastAPI()
    app.include_router(sug_router)

    def _db():
        sess = factory()
        try:
            yield sess
        finally:
            sess.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant_context] = lambda: _ctx()
    app.dependency_overrides[get_suggestions_llm_client] = lambda: None
    with TestClient(app) as c:
        gen = c.post("/api/v1/operation-suggestions/generate",
                     json={"analysis_type": "product", "store_id": STORE_A})
        assert gen.status_code == 200, gen.text
        items = gen.json()["items"]
        assert items
        sid = items[0]["id"]
        assert c.get(f"/api/v1/operation-suggestions/{sid}").status_code == 200
        dec = c.post(f"/api/v1/operation-suggestions/{sid}/decision", json={"action": "accept"})
        assert dec.status_code == 200 and dec.json()["status"] == "accepted"
        # 非法流转（已 ACCEPTED 不能再 accept）-> 409
        bad = c.post(f"/api/v1/operation-suggestions/{sid}/decision", json={"action": "accept"})
        assert bad.status_code == 409
        # 人工录入
        manual = c.post("/api/v1/operation-suggestions", json={"title": "手填待办", "priority": "low"})
        assert manual.status_code == 200 and manual.json()["source"] == "manual"
        assert c.get("/api/v1/operation-suggestions?status=pending").json()["total"] >= 1

