"""P2.12-08 生产运行与用户支持：关键不变量回归（TASK-08）。

本文件补齐「运维/用户支持」验收所需的自动化回归证据，聚焦此前未被单测直接覆盖的
故障与隔离不变量（其余不变量由既有测试覆盖，见 docs/P2.12_OPERATIONS_RUNBOOK.md 第 5 节）：

1. **Redis 故障不使成本控制失效（缺陷修复回归）**
   - 配额后端（Redis）运行期不可用 -> ``LLMClient`` **fail-closed 拒绝**调用，provider 不被调用；
   - Agent Runtime 收到配额后端不可用 -> **优雅降级**为后端确定性摘要（DEGRADED），不 500、不编造；
   - 生产启用成本台账但构建台账失败 -> ``_resolve_client`` fail-closed（不使用未计费 LLM）。
2. **同步失败不破坏数据**：同步执行抛错 -> 任务 FAILED（留痕），既有已提交数据完整不受损。
3. **报告跨租户隔离**：A 组织报告对 B 组织不可见（get -> LookupError，list 不返回）。

真实 Redis/MySQL/Shopee = NOT VERIFIED（本机无中间件/凭证）；本文件用内存 SQLite + Mock
客户端验证**代码级**不变量，不冒充实跑。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai.client import LLMClient
from app.ai.config import LLMProviderConfig
from app.ai.errors import LLMUnavailableError
from app.ai.providers.mock import MockProvider
from app.ai.types import (
    ChatCompletionRequest,
    ChatMessage,
    ChatRole,
    LLMUsage,
    ChatCompletionResponse,
)
from app.adapters.platforms.shopee.exceptions import TransientError
from app.adapters.platforms.shopee.mock import MockShopeeClient
from app.core.config import get_settings
from app.db.base import Base
from app.models.catalog import CatalogInventory, CatalogOrder, CatalogProduct, CatalogProductSku
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType,
    StoreStatus,
    SyncJobType,
)
from app.models.inventory_threshold import InventoryThreshold
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.sync import SyncCursor
from app.models.user import User
from app.security.membership import membership_cache
from app.security.tenant import TenantContext
from app.services.operation_reports import OperationReportsService
from app.services.sync_service import SyncService

TEST_SECRET = "unit-test-jwt-secret-please-change"


def _new_engine():
    ev = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(ev)
    return ev


# ===========================================================================
# 1) Redis 故障不使成本控制失效（缺陷修复回归）
# ===========================================================================
class _BrokenQuotaStore:
    """模拟 Redis 配额后端不可用：reserve 抛连接错误（其余方法不应被调用到）。"""

    def reserve(self, *a, **k):  # noqa: ANN002, ANN003
        raise ConnectionError("redis connection refused")

    def settle(self, *a, **k):  # noqa: ANN002, ANN003
        return 0

    def rollback(self, *a, **k):  # noqa: ANN002, ANN003
        return 0

    def usage(self, *a, **k):  # noqa: ANN002, ANN003
        return (0, 0)

    def get_alert_level(self, *a, **k):  # noqa: ANN002, ANN003
        return 0

    def set_alert_level(self, *a, **k):  # noqa: ANN002, ANN003
        return None


def _req(content: str = "hello world") -> ChatCompletionRequest:
    return ChatCompletionRequest(messages=[ChatMessage(role=ChatRole.USER, content=content)])


def _mock_provider() -> MockProvider:
    cfg = LLMProviderConfig(
        name="mock", provider_type="mock",
        input_cost_per_1k_usd=1.0, output_cost_per_1k_usd=1.0, max_tokens=100,
    )
    return MockProvider(cfg, default_content="abcdefgh")


def test_quota_backend_unavailable_fails_closed_no_provider_call() -> None:
    """Redis 配额后端不可用 -> LLMClient fail-closed 抛 LLMUnavailable，provider 未被调用。"""
    from app.ai.cost_ledger import CostLedger

    ev = _new_engine()
    try:
        with Session(ev) as s:
            led = CostLedger(
                s, quota_store=_BrokenQuotaStore(), day_limit_usd=5.0, month_limit_usd=None
            )
            provider = _mock_provider()
            client = LLMClient(provider, cost_ledger=led, organization_id=1)
            with pytest.raises(LLMUnavailableError) as ei:
                client.chat(_req("hello"))
            # fail-closed：明确标注配额后端不可用，且未放行任何 provider 调用（成本控制不失效）。
            assert ei.value.code == "quota_backend_unavailable"
            assert provider.calls == []
    finally:
        ev.dispose()


class _QuotaDownClient:
    """注入 Agent Runtime 的桩客户端：chat 直接抛配额后端不可用（模拟 Redis 故障）。"""

    class _Provider:
        name = "stub"
        provider_type = "mock"

    provider = _Provider()

    def chat(self, *a, **k):  # noqa: ANN002, ANN003
        raise LLMUnavailableError(
            "quota backend down", provider="stub", code="quota_backend_unavailable"
        )


@pytest.fixture()
def agent_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p212-ops-enc")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p212-ops-pepper")
    get_settings.cache_clear()
    ev = _new_engine()
    with Session(ev) as s:
        s.add_all([
            Organization(id=1, name="Org A", slug="org-a"),
            Organization(id=2, name="Org B", slug="org-b"),
            Store(id=101, organization_id=1, platform=Platform.SHOPEE, name="S A",
                  external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED),
            Store(id=201, organization_id=2, platform=Platform.SHOPEE, name="S B",
                  external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED),
            # 供统计的最小目录数据
            CatalogProduct(id=1, organization_id=1, store_id=101, platform=Platform.SHOPEE,
                           external_item_id=1, item_name="P1", item_status="NORMAL", is_deleted=False),
        ])
        s.commit()
    membership_cache.clear()
    yield ev
    membership_cache.clear()
    ev.dispose()
    get_settings.cache_clear()


def test_agent_runtime_degrades_gracefully_when_quota_backend_down(agent_env) -> None:
    """配额后端（Redis）故障时 Agent 不 500：降级为后端确定性摘要，数据仍权威。"""
    from app.services.agent_runtime import AgentRuntime

    with Session(agent_env) as s:
        rt = AgentRuntime(
            s, TenantContext(organization_id=1, user_id=7, role="admin"),
            llm_client=_QuotaDownClient(),
        )
        sid = rt.create_session().id
        resp = rt.handle(sid, "商品总览")
        # 优雅降级（非 500、非编造）；后端数据仍权威
        assert resp["status"] == "degraded"
        assert resp["data"] is not None
        assert resp["backend_summary"]
        assert any("配额后端不可用" in w or "cost" in w.lower() or "fail-closed" in w.lower()
                   for w in resp["warnings"]) or resp["limitations"]


def test_resolve_client_production_fail_closed_when_ledger_unavailable(
    agent_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """生产启用成本台账但台账构建失败 -> _resolve_client fail-closed（不返回未计费客户端）。"""
    import app.ai.registry as registry_mod
    import app.ai.cost_ledger as cl
    from app.ai.usage import UsageLedger
    from app.services.agent_runtime import AgentRuntime

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("LLM_COST_LEDGER_ENABLED", "true")
    monkeypatch.setenv("LLM_QUOTA_BACKEND", "redis")
    get_settings.cache_clear()

    class _P:
        name = "stub"
        provider_type = "mock"

    class _Reg:
        def get(self):  # noqa: ANN201
            return _P()

    monkeypatch.setattr(registry_mod, "get_provider_registry", lambda: _Reg())
    monkeypatch.setattr(registry_mod, "get_usage_ledger", lambda: UsageLedger())

    def _boom(*a, **k):  # noqa: ANN002, ANN003
        raise cl.LLMQuotaBackendError("redis down at request time")

    monkeypatch.setattr(cl, "build_cost_ledger", _boom)

    try:
        with Session(agent_env) as s:
            rt = AgentRuntime(s, TenantContext(organization_id=1, user_id=7, role="admin"))
            client, warnings = rt._resolve_client()
            assert client is None
            assert any("配额" in w or "fail-closed" in w for w in warnings)
    finally:
        get_settings.cache_clear()


# ===========================================================================
# 2) 同步失败不破坏数据
# ===========================================================================
ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2
CRED_A, CRED_B = 9001, 9002
PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"


@pytest.fixture()
def sync_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p212-ops-sync-enc")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p212-ops-sync-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_NOT_REAL")
    get_settings.cache_clear()
    ev = _new_engine()
    now = datetime.utcnow()
    with Session(ev) as s:
        s.add_all([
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
                               secret_value="MOCK_ACCESS_TOKEN_NOT_REAL",
                               encryption_key_version=1, expires_at=now + timedelta(hours=1),
                               rotated_at=now, status=AccountStatus.CONNECTED, scopes="product,order"),
            PlatformCredential(id=CRED_B, organization_id=ORG_B, platform_account_id=ACCT_B,
                               credential_type=CredentialType.ACCESS_TOKEN,
                               secret_value="MOCK_ACCESS_TOKEN_B_NOT_REAL",
                               encryption_key_version=1, expires_at=now + timedelta(hours=1),
                               rotated_at=now, status=AccountStatus.CONNECTED, scopes="product,order"),
        ])
        s.commit()
    membership_cache.clear()
    yield ev
    membership_cache.clear()
    ev.dispose()
    get_settings.cache_clear()


def _seed_product_pages(mock: MockShopeeClient, pages, *, avail=None) -> None:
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
            "has_model": False,
        }
        if avail is not None and avail.get(i) is not None:
            entry["stock_info_v2"] = {"summary_info": {"total_available_stock": avail[i]}}
        item_list.append(entry)
    mock.static[PATH_ITEM_BASE] = {"item_list": item_list}


def test_sync_failure_does_not_corrupt_existing_data(sync_env) -> None:
    """同步执行抛错 -> 任务 FAILED（留痕），既有已提交数据完整不受损（不被回滚/清空）。"""
    factory = sessionmaker(bind=sync_env, expire_on_commit=False, class_=Session)
    mock = MockShopeeClient()

    # 1) 首次成功同步：落 2 个商品
    _seed_product_pages(mock, [[1, 2]], avail={1: 5, 2: 3})
    s = factory()
    svc = SyncService(s, TenantContext(organization_id=ORG_A, user_id=USER, role="admin"), client=mock)
    job1, _ = svc.create_job(STORE_A, "products", job_type="full")
    res1 = svc.run_job(job1.id)
    s.close()
    assert res1["status"] == "success"

    # 2) 第二次同步执行期抛适配器错误 -> FAILED，且不破坏既有数据
    s = factory()

    def _boom(*a, **k):  # noqa: ANN002, ANN003
        raise TransientError("upstream timeout")

    svc2 = SyncService(s, TenantContext(organization_id=ORG_A, user_id=USER, role="admin"), client=mock)
    svc2.engine.sync = _boom  # type: ignore[assignment]
    job2, _ = svc2.create_job(STORE_A, "products", job_type="full")
    res2 = svc2.run_job(job2.id)
    s.close()

    assert res2["status"] == "failed"
    assert res2["error_code"] == "TransientError"

    # 既有已提交数据完整（2 个商品仍在、未被软删）
    s = factory()
    try:
        count = s.execute(select(func.count()).select_from(CatalogProduct)).scalar()
        assert count == 2
        rows = s.execute(select(CatalogProduct)).scalars().all()
        assert all(r.is_deleted is False for r in rows)
    finally:
        s.close()


# ===========================================================================
# 3) 报告跨租户隔离
# ===========================================================================
def test_operation_report_cross_tenant_isolation(sync_env) -> None:
    """A 组织生成的报告对 B 组织不可见：get -> LookupError；list 不返回他人报告。"""
    factory = sessionmaker(bind=sync_env, expire_on_commit=False, class_=Session)
    s = factory()
    try:
        svc_a = OperationReportsService(s, TenantContext(organization_id=ORG_A, user_id=USER, role="admin"))
        rep = svc_a.generate("daily")  # store_id=None（全店），无同步 -> STALE 报告（不伪造）
        rid = rep["id"]
        assert svc_a.get_report(rid)["id"] == rid

        svc_b = OperationReportsService(s, TenantContext(organization_id=ORG_B, user_id=USER, role="admin"))
        with pytest.raises(LookupError):
            svc_b.get_report(rid)
        b_ids = [r["id"] for r in svc_b.list_reports()]
        assert rid not in b_ids
    finally:
        s.close()
