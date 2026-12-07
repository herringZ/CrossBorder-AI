"""P2.9 TASK-11 · QA 矩阵 —— Worker / 同步引擎韧性（QA-OWNED，独立断言）。

覆盖（任务书「Worker」逐项）：
  并发（分布式锁互斥）/ 重复投递（终态不可重跑 + 创建去重）/ 崩溃（PENDING/RUNNING 超时回收）/
  重试（瞬时限流重试成功 / 重试耗尽失败）/ 锁过期（TTL 到期可恢复）/ 断点续传（checkpoint 续跑）/
  游标（完整才推进、截断不早推）/ Worker 复验（店铺归属被篡改 / 凭证失效 -> fail-closed）。

真实 Shopee / Redis / Celery = NOT VERIFIED（进程内锁 + Mock 客户端；Redis 命令契约另见 backend 单测）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.adapters.platforms.shopee.mock import transient
from app.core.config import get_settings
from app.models.catalog import CatalogProduct
from app.models.enums import SyncJobStatus
from app.models.store import Store
from app.services import sync_state
from app.services.sync_lock import (
    InMemorySyncLockStore,
    acquire_sync_lock,
    release_sync_lock,
    reset_sync_lock_store_for_tests,
    sync_lock_key,
)

import _p2_9_helpers as H


@pytest.fixture()
def ctx(monkeypatch):
    H.setup_env(monkeypatch)
    H.clear_caches()
    reset_sync_lock_store_for_tests()
    eng = H.build_engine()
    fac = H.make_factory(eng)
    mock = H.new_mock()
    yield fac, mock, eng
    H.clear_caches()
    reset_sync_lock_store_for_tests()
    eng.dispose()
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 1) 合法状态机（纯函数）
# ---------------------------------------------------------------------------
def test_state_machine_transitions(ctx):
    S = SyncJobStatus
    assert sync_state.can_transition(S.PENDING, S.RUNNING)
    assert sync_state.can_transition(S.RUNNING, S.SUCCESS)
    assert sync_state.can_transition(S.RUNNING, S.PARTIAL_SUCCESS)
    assert sync_state.can_transition(S.RUNNING, S.FAILED)
    # 可恢复：FAILED/PARTIAL -> RUNNING
    assert sync_state.can_transition(S.FAILED, S.RUNNING)
    assert sync_state.can_transition(S.PARTIAL_SUCCESS, S.RUNNING)
    # 终态不可变
    assert not sync_state.can_transition(S.SUCCESS, S.RUNNING)
    assert not sync_state.can_transition(S.CANCELLED, S.RUNNING)
    # 未完成不能直接到 SUCCESS
    assert not sync_state.can_transition(S.PENDING, S.SUCCESS)
    with pytest.raises(sync_state.SyncJobStateError):
        sync_state.assert_transition(S.SUCCESS, S.RUNNING)
    # 终态 / 可重试判定
    assert sync_state.is_terminal(S.SUCCESS) and sync_state.is_terminal(S.CANCELLED)
    assert not sync_state.is_terminal(S.FAILED)
    assert sync_state.can_retry(S.PENDING) and sync_state.can_retry(S.FAILED)
    assert not sync_state.can_retry(S.RUNNING) and not sync_state.can_retry(S.SUCCESS)


# ---------------------------------------------------------------------------
# 2) 分布式锁：互斥 + 安全释放 + TTL 恢复
# ---------------------------------------------------------------------------
def test_memory_lock_mutual_exclusion_and_safe_release(ctx):
    store = InMemorySyncLockStore()
    key = sync_lock_key(H.ORG_A, 1)
    assert store.acquire(key, "tokA", 60) is True
    assert store.acquire(key, "tokB", 60) is False, "互斥：第二持有者被拒"
    assert store.release(key, "tokB") is False, "安全释放：非持有者无法删他人锁"
    assert store.is_locked(key) is True
    assert store.release(key, "tokA") is True
    assert store.is_locked(key) is False


def test_memory_lock_ttl_expiry_recovery(ctx):
    store = InMemorySyncLockStore()
    key = sync_lock_key(H.ORG_A, 2)
    assert store.acquire(key, "tokA", 60) is True
    # 模拟 TTL 到期（worker 崩溃）：锁过期可被重新获取
    tok, _ = store._data[key]
    store._data[key] = (tok, datetime.utcnow().timestamp() - 1)  # 已过期
    # 使用 monotonic 基准：直接置为极小值更稳妥
    import time as _t
    store._data[key] = (tok, _t.monotonic() - 1)
    assert store.is_locked(key) is False
    assert store.acquire(key, "tokB", 60) is True, "锁到期后可恢复获取"


def test_service_lock_blocks_concurrent_worker(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        tok = acquire_sync_lock(H.ORG_A, job.id)
        assert tok is not None
        out = svc.run_job(job.id)
        assert out.get("locked") is True, "锁被他人持有时直接返回 locked，不执行"
        s.expire_all()
        assert s.get(type(job), job.id).status == SyncJobStatus.PENDING
        release_sync_lock(H.ORG_A, job.id, tok)
        out2 = svc.run_job(job.id)
        assert out2["status"] == "success", out2
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 3) 重复投递：终态不可重跑 + 创建去重
# ---------------------------------------------------------------------------
def test_duplicate_delivery_terminal_not_rerun(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        svc.run_job(job.id)
        # 重复投递（同一 job 再次执行）-> 终态不可重跑，抛状态错误
        with pytest.raises(sync_state.SyncJobStateError):
            svc.run_job(job.id)
        # 数据未重复
        assert H.count_rows(fac, CatalogProduct) == 1
    finally:
        s.close()


def test_create_dedup_inflight(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]])
    svc, s = H.mk_svc(fac, mock)
    try:
        j1, d1 = svc.create_job(H.STORE_A1, "products")
        j2, d2 = svc.create_job(H.STORE_A1, "products")
        assert d1 is False
        assert d2 is True and j1.id == j2.id, "在途重复创建应去重返回同一任务"
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 4) 崩溃：PENDING / RUNNING 超时回收 -> FAILED（可恢复，不永久阻塞）
# ---------------------------------------------------------------------------
def test_reap_stale_pending_then_retry(ctx, monkeypatch):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        job.created_at = datetime.utcnow() - timedelta(seconds=100000)
        s.commit()
        monkeypatch.setattr(svc.settings, "sync_stale_pending_seconds", 10, raising=False)
        assert svc.reap_stale_jobs() == 1
        s.expire_all()
        stale = s.get(type(job), job.id)
        assert stale.status == SyncJobStatus.FAILED
        assert stale.last_error_code == "stale_pending_reaped"
        # 修复后可重新创建（不再永久阻塞）
        new_job, dedup2 = svc.create_job(H.STORE_A1, "products", job_type="full")
        assert dedup2 is False and int(new_job.id) != int(job.id)
    finally:
        s.close()


def test_reap_stale_running_then_retry(ctx, monkeypatch):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        job.status = SyncJobStatus.RUNNING
        job.started_at = datetime.utcnow() - timedelta(seconds=100000)
        job.heartbeat_at = None
        s.commit()
        monkeypatch.setattr(svc.settings, "sync_stale_running_seconds", 10, raising=False)
        assert svc.reap_stale_jobs() == 1
        s.expire_all()
        stale = s.get(type(job), job.id)
        assert stale.status == SyncJobStatus.FAILED
        assert stale.last_error_code == "stale_running_reaped"
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 5) 重试：瞬时限流重试后成功 / 重试耗尽失败
# ---------------------------------------------------------------------------
def test_worker_retry_then_success(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    mock.fail_script[H.PATH_ITEM_LIST] = [transient(), transient()]
    res, _, _ = H.run_sync(fac, mock, "products")
    assert res["status"] == "success", res
    assert H.count_rows(fac, CatalogProduct) == 2


def test_worker_retry_exhausted_fails(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    mock.fail_script[H.PATH_ITEM_LIST] = [transient() for _ in range(30)]
    res, _, _ = H.run_sync(fac, mock, "products")
    assert res["status"] == "failed", res
    assert res["error"]
    assert H.count_rows(fac, CatalogProduct) == 0


# ---------------------------------------------------------------------------
# 6) 断点续传 + 游标（完整才推进；截断不早推）
# ---------------------------------------------------------------------------
def test_checkpoint_resume_and_cursor(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2], [3, 4]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="incremental",
                                scope={"page_size": 2, "max_items": 2})
        res1 = svc.run_job(job.id)
        assert res1["status"] == "partial_success", res1
        assert res1["stats"]["truncated"] is True
        assert res1["checkpoint"]["offset"] == 2
        # 截断 -> 游标不推进
        assert H.cursor_value(fac, resource="products") is None
        # 续跑完成
        res2 = svc.run_job(job.id, resume=True)
        assert res2["status"] == "success", res2
        assert H.count_rows(fac, CatalogProduct) == 4
        # 完整无错 -> 游标推进
        assert H.cursor_value(fac, resource="products") is not None
        ids = sorted(p.external_item_id for p in H.fetch_all(fac, CatalogProduct))
        assert ids == [1, 2, 3, 4]
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 7) Worker 复验：店铺归属被篡改 / 凭证失效 -> fail-closed
# ---------------------------------------------------------------------------
def test_worker_reverify_store_not_owned(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        job_id = job.id
    finally:
        s.close()
    # 篡改店铺归属（任务 org 仍为 A）-> Worker 复验失败
    s = fac()
    try:
        st = s.get(Store, H.STORE_A1)
        st.organization_id = H.ORG_B
        s.commit()
    finally:
        s.close()
    svc2, s2 = H.mk_svc(fac, mock)
    try:
        res = svc2.run_job(job_id)
        assert res["status"] == "failed"
        assert "store_not_owned" in (res["error"] or "")
    finally:
        s2.close()


def test_worker_reverify_credential_invalid(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        job_id = job.id
    finally:
        s.close()
    # 使凭证过期 -> fail-closed
    from app.models.platform import PlatformCredential
    s = fac()
    try:
        cred = s.get(PlatformCredential, H.CRED_A1)
        cred.expires_at = datetime.utcnow() - timedelta(hours=1)
        s.commit()
    finally:
        s.close()
    svc2, s2 = H.mk_svc(fac, mock)
    try:
        res = svc2.run_job(job_id)
        assert res["status"] == "failed"
        assert "credential" in (res["error"] or "").lower()
    finally:
        s2.close()


# ---------------------------------------------------------------------------
# 8) 心跳与统计字段
# ---------------------------------------------------------------------------
def test_heartbeat_and_stats_present(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full")
        out = svc.run_job(job.id)
        assert out["status"] == "success"
        assert out["heartbeat_at"] is not None
        stats = out["stats"]
        for k in ("task_id", "job_ref", "store_id", "sync_type", "status", "started_at",
                  "finished_at", "total", "success", "failed", "retry", "last_cursor", "request_id"):
            assert k in stats, f"缺统计字段 {k}"
        assert stats["total"] == 2 and stats["success"] == 2
        # L3：stats 不含内部组织主键
        assert "organization_id" not in stats
    finally:
        s.close()
