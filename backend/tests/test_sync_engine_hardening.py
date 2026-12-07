"""P2.9-05 同步引擎加固测试：状态机 / 分布式锁 / 超时回收 / 断点续传 / 统计字段 / Token 刷新。

覆盖验收「状态机合法、锁可恢复、统计正确」：
- 合法状态机（纯函数）：允许/禁止转移、终态不可变、可恢复态（FAILED/PARTIAL -> RUNNING）。
- 分布式锁（进程内 + Redis 命令契约）：互斥、TTL 到期可恢复、按 token 安全释放、多 worker 跳过。
- PENDING/RUNNING 超时回收：卡死任务置 FAILED + 错误码，去重不再永久阻塞（可恢复）。
- 断点续传：截断 -> PARTIAL 记录 checkpoint；resume 从 offset 续跑完成；不重复、不早推游标。
- 统计字段：task_id/store/type/status/times/total/success/failed/retry/last_cursor/error/request_id。
- Token 刷新可靠性：注入 TokenManager 后 401 -> 刷新 -> 重签 -> 重试一次成功；刷新失败 fail-closed。
- resolve_biz_access 默认注入 TokenManager（业务/同步链路 401 自动刷新能力）。

真实 Shopee / Redis = NOT VERIFIED（Mock / 进程内 + 伪 Redis 契约）。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.adapters.platforms.shopee.adapters.base import BaseShopeeAdapter
from app.adapters.platforms.shopee.auth import StoreToken, ToolCredential
from app.adapters.platforms.shopee.client import RawResponse
from app.adapters.platforms.shopee.dto.common import ProductListQuery
from app.adapters.platforms.shopee.exceptions import AuthenticationError
from app.adapters.platforms.shopee.mock import MockShopeeClient
from app.adapters.platforms.shopee.models import (
    AccessTokenRef,
    ShopAuthorizationContext,
    ShopIdentity,
    ShopType as AdapterShopType,
)
from app.adapters.platforms.shopee.token_manager import TokenManager
from app.core.config import get_settings
from app.db.base import Base
from app.models.catalog import CatalogProduct
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType,
    StoreStatus,
    SyncJobStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.sync import SyncJob
from app.models.user import User
from app.security.membership import membership_cache
from app.security.tenant import TenantContext
from app.services import sync_state
from app.services.catalog_sync import CatalogSyncEngine
from app.services.shopee_biz_access import resolve_biz_access
from app.services.sync_lock import (
    InMemorySyncLockStore,
    RedisSyncLockStore,
    acquire_sync_lock,
    release_sync_lock,
    reset_sync_lock_store_for_tests,
    sync_lock_key,
)
from app.services.sync_service import SyncService

TEST_SECRET = "unit-test-jwt-secret-please-change"
ORG_A = 1
USER = 7
STORE_A = 101
ACCT_A = 1
CRED_A = 9001

PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"


# ---------------------------------------------------------------------------
# 夹具（沿用 P2.8/P2.9 同步测试风格：内存 SQLite + Mock 客户端）
# ---------------------------------------------------------------------------
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p29-eng-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p29-eng-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P29_NOT_REAL")
    get_settings.cache_clear()
    reset_sync_lock_store_for_tests()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    now = datetime.utcnow()
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            User(id=USER, email="u@example.com"),
            OrganizationMember(id=1, organization_id=ORG_A, user_id=USER,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                  external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ShopType.CROSS_BORDER, merchant_id="81001"),
            PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                            platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                            external_account_id="9001", status=AccountStatus.CONNECTED),
            PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                               credential_type=CredentialType.ACCESS_TOKEN,
                               secret_value="MOCK_ACCESS_TOKEN_P29_NOT_REAL",
                               encryption_key_version=1, expires_at=now + timedelta(hours=1),
                               rotated_at=now, status=AccountStatus.CONNECTED,
                               scopes="product,order"),
        ])
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    reset_sync_lock_store_for_tests()
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


@pytest.fixture()
def mock_client() -> MockShopeeClient:
    return MockShopeeClient()


def _svc(factory, mock, *, engine=None) -> tuple[SyncService, Session]:
    s = factory()
    svc = SyncService(
        s, TenantContext(organization_id=ORG_A, user_id=USER, role="admin"),
        client=mock, engine=engine,
    )
    return svc, s


def _seed_product_pages(mock, pages):
    mock.pages[PATH_ITEM_LIST] = [
        [{"item_id": i, "item_status": "NORMAL", "update_time": 1700000000 + i} for i in page]
        for page in pages
    ]
    all_ids = [i for page in pages for i in page]
    mock.static[PATH_ITEM_BASE] = {
        "item_list": [
            {"item_id": i, "item_name": f"P{i}", "item_sku": f"SKU{i}",
             "item_status": "NORMAL", "has_model": False}
            for i in all_ids
        ]
    }


# ===========================================================================
# 1) 合法状态机（纯函数）
# ===========================================================================
def test_state_machine_legal_transitions():
    S = SyncJobStatus
    assert sync_state.can_transition(S.PENDING, S.RUNNING)
    assert sync_state.can_transition(S.PENDING, S.CANCELLED)
    assert sync_state.can_transition(S.PENDING, S.FAILED)
    assert sync_state.can_transition(S.RUNNING, S.SUCCESS)
    assert sync_state.can_transition(S.RUNNING, S.PARTIAL_SUCCESS)
    assert sync_state.can_transition(S.RUNNING, S.FAILED)
    assert sync_state.can_transition(S.RUNNING, S.CANCELLED)
    # 可恢复：失败/部分成功可回到 RUNNING（重试/续跑）
    assert sync_state.can_transition(S.FAILED, S.RUNNING)
    assert sync_state.can_transition(S.PARTIAL_SUCCESS, S.RUNNING)


def test_state_machine_illegal_transitions():
    S = SyncJobStatus
    # 终态不可再转移
    assert not sync_state.can_transition(S.SUCCESS, S.RUNNING)
    assert not sync_state.can_transition(S.SUCCESS, S.FAILED)
    assert not sync_state.can_transition(S.CANCELLED, S.RUNNING)
    # 未完成不能直接跳成功
    assert not sync_state.can_transition(S.PENDING, S.SUCCESS)
    assert not sync_state.can_transition(S.PENDING, S.PARTIAL_SUCCESS)
    # 非法转移抛 SyncJobStateError
    with pytest.raises(sync_state.SyncJobStateError):
        sync_state.assert_transition(S.SUCCESS, S.RUNNING)
    with pytest.raises(sync_state.SyncJobStateError):
        sync_state.assert_transition(S.PENDING, S.SUCCESS)


def test_state_machine_terminal_and_retry_helpers():
    S = SyncJobStatus
    assert sync_state.is_terminal(S.SUCCESS) is True
    assert sync_state.is_terminal(S.CANCELLED) is True
    assert sync_state.is_terminal(S.FAILED) is False   # 可恢复
    assert sync_state.is_terminal(S.PARTIAL_SUCCESS) is False
    assert sync_state.can_retry(S.PENDING) is True
    assert sync_state.can_retry(S.FAILED) is True
    assert sync_state.can_retry(S.PARTIAL_SUCCESS) is True
    assert sync_state.can_retry(S.RUNNING) is False
    assert sync_state.can_retry(S.SUCCESS) is False


# ===========================================================================
# 2) 分布式锁（进程内 + Redis 命令契约）
# ===========================================================================
def test_memory_lock_mutual_exclusion_and_safe_release():
    store = InMemorySyncLockStore()
    key = sync_lock_key(ORG_A, 1)
    assert store.acquire(key, "tokA", 60) is True
    # 第二持有者被拒（互斥 / 多 worker）
    assert store.acquire(key, "tokB", 60) is False
    # 错误 token 安全释放失败（不误删他人锁）
    assert store.release(key, "tokB") is False
    assert store.is_locked(key) is True
    # 正确 token 释放成功
    assert store.release(key, "tokA") is True
    assert store.is_locked(key) is False
    # 释放后可重新获取
    assert store.acquire(key, "tokC", 60) is True


def test_memory_lock_ttl_recovery():
    store = InMemorySyncLockStore()
    key = sync_lock_key(ORG_A, 2)
    assert store.acquire(key, "tokA", 60) is True
    # 模拟 TTL 到期（worker 崩溃）：锁过期后可被重新获取（锁可恢复）
    tok, _exp = store._data[key]
    store._data[key] = (tok, time.monotonic() - 1)
    assert store.is_locked(key) is False
    assert store.acquire(key, "tokB", 60) is True


class _FakeRedis:
    """最小 Redis 契约替身：set(nx,px)/eval(compare-del)/exists。"""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def set(self, key, value, nx=False, px=None):
        if nx and key in self.data:
            return None
        self.data[key] = value
        if px is not None:
            self.ttls[key] = px
        return True

    def exists(self, key):
        return 1 if key in self.data else 0

    def eval(self, script, numkeys, key, token):
        if self.data.get(key) == token:
            del self.data[key]
            return 1
        return 0


def test_redis_lock_contract_safe_release():
    r = _FakeRedis()
    store = RedisSyncLockStore(r)
    key = sync_lock_key(ORG_A, 3)
    assert store.acquire(key, "tokA", 600) is True
    assert r.ttls[key] == 600 * 1000  # PX 毫秒 TTL
    assert store.acquire(key, "tokB", 600) is False  # NX 互斥
    assert store.release(key, "tokB") is False        # 安全释放：非持有者失败
    assert store.release(key, "tokA") is True
    assert store.is_locked(key) is False


def test_service_lock_blocks_concurrent_worker(factory, mock_client):
    """预持有锁 -> run_job 返回 locked=True 且不执行（多 worker 安全）。"""
    _seed_product_pages(mock_client, [[1, 2]])
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(STORE_A, "products", job_type="full")
        tok = acquire_sync_lock(ORG_A, job.id)
        assert tok is not None
        out = svc.run_job(job.id)
        assert out["locked"] is True
        # 任务仍 PENDING（未被另一 worker 抢占执行）
        s.expire_all()
        assert s.get(SyncJob, job.id).status == SyncJobStatus.PENDING
        release_sync_lock(ORG_A, job.id, tok)
        # 释放锁后可正常执行
        out2 = svc.run_job(job.id)
        assert out2["status"] == "success", out2
    finally:
        s.close()


# ===========================================================================
# 3) PENDING/RUNNING 超时回收（可恢复）
# ===========================================================================
def test_reap_stale_pending_unblocks_retry(factory, mock_client, monkeypatch):
    _seed_product_pages(mock_client, [[1]])
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(STORE_A, "products", job_type="full")
        # 人为把任务做旧（模拟卡死）
        job.created_at = datetime.utcnow() - timedelta(seconds=100000)
        s.commit()
        monkeypatch.setattr(svc.settings, "sync_stale_pending_seconds", 10, raising=False)
        # 回收卡死 PENDING -> FAILED + 错误码
        reaped = svc.reap_stale_jobs()
        assert reaped == 1
        s.expire_all()
        stale = s.get(SyncJob, job.id)
        assert stale.status == SyncJobStatus.FAILED
        assert stale.last_error_code == "stale_pending_reaped"
        # 修复后可重新创建（不再永久阻塞）
        new_job, dedup2 = svc.create_job(STORE_A, "products", job_type="full")
        assert dedup2 is False and int(new_job.id) != int(job.id)
    finally:
        s.close()


def test_reap_stale_running_marks_failed(factory, mock_client, monkeypatch):
    _seed_product_pages(mock_client, [[1]])
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(STORE_A, "products", job_type="full")
        job.status = SyncJobStatus.RUNNING
        job.started_at = datetime.utcnow() - timedelta(seconds=100000)
        job.heartbeat_at = None
        s.commit()
        monkeypatch.setattr(svc.settings, "sync_stale_running_seconds", 10, raising=False)
        reaped = svc.reap_stale_jobs()
        assert reaped == 1
        s.expire_all()
        stale = s.get(SyncJob, job.id)
        assert stale.status == SyncJobStatus.FAILED
        assert stale.last_error_code == "stale_running_reaped"
    finally:
        s.close()


# ===========================================================================
# 4) 统计字段 + 对账
# ===========================================================================
def test_stats_fields_and_reconciliation(factory, mock_client):
    _seed_product_pages(mock_client, [[1, 2]])
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(STORE_A, "products", job_type="full")
        out = svc.run_job(job.id)
        assert out["status"] == "success"
        stats = out["stats"]
        for k in ("task_id", "job_ref", "store_id", "sync_type", "status",
                  "created_at", "started_at", "finished_at", "duration_ms",
                  "total", "success", "failed", "retry", "last_cursor", "error", "request_id"):
            assert k in stats, f"缺统计字段 {k}"
        assert stats["total"] == 2 and stats["success"] == 2 and stats["failed"] == 0
        # L3：stats 内不含内部组织主键
        assert "organization_id" not in stats
        # 对账：守恒 balanced
        rec = out["reconciliation"]
        assert rec["platform_returned"] == 2 and rec["created"] == 2
        assert rec["balanced"] is True
        assert out["job_ref"].startswith("sj_")
        assert out["request_id"].startswith("req_")
        # 数据库持久化
        s.expire_all()
        row = s.get(SyncJob, job.id)
        assert row.reconciliation is not None and row.heartbeat_at is not None
    finally:
        s.close()


# ===========================================================================
# 5) 断点续传（截断 -> checkpoint -> resume 续跑，不重复/不早推游标）
# ===========================================================================
def test_checkpoint_resume_continues_without_duplicate(factory, mock_client):
    _seed_product_pages(mock_client, [[1, 2], [3, 4]])
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(
            STORE_A, "products", job_type="full",
            scope={"page_size": 2, "max_items": 2},
        )
        res1 = svc.run_job(job.id)
        assert res1["status"] == "partial_success", res1
        assert res1["stats"]["truncated"] is True
        assert res1["checkpoint"] is not None
        assert res1["checkpoint"].get("offset") == 2  # 断点：下一段从 offset=2
        s.expire_all()
        from sqlalchemy import func
        assert s.execute(select(func.count()).select_from(CatalogProduct)).scalar() == 2
        # 从检查点续跑（同一 job，resume=True）
        res2 = svc.run_job(job.id, resume=True)
        assert res2["status"] == "success", res2
        s.expire_all()
        assert s.execute(select(func.count()).select_from(CatalogProduct)).scalar() == 4
        # 无重复：item 1..4 各 1 行
        ids = [p.external_item_id for p in s.execute(select(CatalogProduct)).scalars().all()]
        assert sorted(ids) == [1, 2, 3, 4]
    finally:
        s.close()


def test_terminal_success_not_rerunnable(factory, mock_client):
    _seed_product_pages(mock_client, [[1]])
    svc, s = _svc(factory, mock_client)
    try:
        job, _ = svc.create_job(STORE_A, "products", job_type="full")
        svc.run_job(job.id)
        with pytest.raises(sync_state.SyncJobStateError):
            svc.run_job(job.id)
    finally:
        s.close()


# ===========================================================================
# 6) Token 刷新可靠性（401 -> 刷新 -> 重签 -> 重试一次）
# ===========================================================================
class _StubProvider:
    def __init__(self, *, refresh_ok=True):
        self.refreshed = False
        self.refresh_ok = refresh_ok

    def validate(self, ref):
        return True

    def invalidate(self, ref):
        pass

    def refresh(self, ref):
        if not self.refresh_ok:
            raise AuthenticationError("refresh not available", api_name="stub")
        self.refreshed = True

    def resolve_access_token(self, ref):
        return StoreToken(access_token="plain-token")

    def app_credentials(self):
        return ToolCredential(partner_id=600001, partner_key="fake-key")


class _FlakyClient:
    def __init__(self):
        self.calls = 0

    def call(self, api_path, method="GET", params=None):
        self.calls += 1
        if self.calls == 1:
            raise AuthenticationError("token expired", api_name="x")
        return RawResponse(
            error="", request_id="r2",
            response={"item": [{"item_id": 1, "item_status": "NORMAL"}], "has_next_page": False},
        )


def _auth_ctx():
    return ShopAuthorizationContext(
        organization_id=ORG_A,
        identity=ShopIdentity(
            shop_id=9001, merchant_id=None, region="TW",
            shop_type=AdapterShopType.CROSS_BORDER,
        ),
        auth_type="seller",
        granted_app_permissions=frozenset(),
        granted_capabilities=frozenset(),
        token_ref=AccessTokenRef(credential_id=CRED_A),
    )


def test_token_manager_refreshes_and_retries_once():
    provider = _StubProvider(refresh_ok=True)
    client = _FlakyClient()
    adapter = BaseShopeeAdapter(
        client=client, credential_provider=provider, token_manager=TokenManager(provider)
    )
    # 直接走 _call（绕过能力门控，聚焦 401->刷新->重签->重试 路径）
    resp = adapter._call(_auth_ctx(), PATH_ITEM_LIST, api_name="product.get_item_list")
    assert client.calls == 2, "首调 401 -> 刷新 -> 重签重试一次"
    assert provider.refreshed is True
    assert resp.response["item"][0]["item_id"] == 1


def test_token_manager_fail_closed_when_refresh_unavailable():
    provider = _StubProvider(refresh_ok=False)
    client = _FlakyClient()
    adapter = BaseShopeeAdapter(
        client=client, credential_provider=provider, token_manager=TokenManager(provider)
    )
    with pytest.raises(AuthenticationError):
        adapter._call(_auth_ctx(), PATH_ITEM_LIST, api_name="product.get_item_list")
    assert client.calls == 1, "刷新失败 fail-closed，不再重试"


def test_resolve_biz_access_injects_token_manager(factory, mock_client):
    svc_ctx = TenantContext(organization_id=ORG_A, user_id=USER, role="admin")
    s = factory()
    try:
        access = resolve_biz_access(s, svc_ctx, STORE_A, client=mock_client)
        assert access.adapter.token_manager is not None
        assert isinstance(access.adapter.token_manager, TokenManager)
    finally:
        s.close()
