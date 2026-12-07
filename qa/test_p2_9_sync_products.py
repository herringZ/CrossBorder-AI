"""P2.9 TASK-11 · QA 矩阵 —— 商品 / SKU 同步可靠性 + 数据正确性（QA-OWNED，独立断言）。

覆盖（任务书「商品同步」逐项，均以真实断言，不只看 200）：
  全量 / 增量 / 重复（幂等）/ SKU 更新 / 下架安全对账（单次不删、达阈值软删、可复活）/
  分页失败（列表失败=整体失败；详情失败=降级摘要写入 partial）/ 游标恢复（截断不早推、续跑不重复）/
  多店隔离（不同店数据互不污染）。

真实 Shopee / MySQL8 / Redis / Celery = NOT VERIFIED（内存 SQLite + MockShopeeClient）。
运行：.venv312\\Scripts\\python.exe -m pytest qa/test_p2_9_sync_products.py -v
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.adapters.platforms.shopee.mock import transient
from app.core.config import get_settings
from app.models.catalog import CatalogProduct, CatalogProductSku

import _p2_9_helpers as H


@pytest.fixture()
def ctx(monkeypatch):
    H.setup_env(monkeypatch)
    H.clear_caches()
    eng = H.build_engine()
    fac = H.make_factory(eng)
    mock = H.new_mock()
    yield fac, mock, eng
    H.clear_caches()
    eng.dispose()
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 1) 全量落库 + SKU 关系
# ---------------------------------------------------------------------------
def test_full_sync_persists_products_and_skus(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]], has_model=(1,), model_specs=[
        {"item_id": 1, "model_id": 11, "model_sku": "TS-RED", "model_status": "NORMAL",
         "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 5}}},
    ])
    res, job_id, dedup = H.run_sync(fac, mock, "products", store=H.STORE_A1)
    assert dedup is False
    assert res["status"] == "success", res
    assert res["platform"] == "shopee"
    # created 计数 = 2 商品 + 1 SKU = 3
    assert res["stats"]["created"] == 3, res["stats"]
    assert res["stats"]["fetched"] == 2
    assert H.count_rows(fac, CatalogProduct) == 2
    assert H.count_rows(fac, CatalogProductSku) == 1
    # 商品- SKU 关系正确
    s = fac()
    try:
        sku = s.execute(select(CatalogProductSku)).scalars().first()
        assert sku.external_model_id == 11 and sku.model_sku == "TS-RED"
        prod = s.get(CatalogProduct, sku.product_id)
        assert prod.external_item_id == 1
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 2) 分页多页 + 详情批量按页
# ---------------------------------------------------------------------------
def test_full_sync_multiple_pages(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2], [3, 4], [5]], avail={1: 1, 2: 2, 3: 3, 4: 4, 5: 5})
    res, _, _ = H.run_sync(fac, mock, "products", store=H.STORE_A1, scope={"page_size": 2})
    assert res["status"] == "success", res
    assert res["stats"]["pages"] == 3
    assert H.count_rows(fac, CatalogProduct) == 5
    # 每页详情批量请求 item_id_list 数量 ≤ page_size
    detail_calls = [c for c in mock.calls if c["api_path"] == H.PATH_ITEM_BASE]
    assert detail_calls
    for c in detail_calls:
        ids = [x for x in str(c["params"].get("item_id_list", "")).split(",") if x]
        assert len(ids) <= 2


# ---------------------------------------------------------------------------
# 3) 幂等：重复全量不重复记录
# ---------------------------------------------------------------------------
def test_repeat_full_no_duplicates(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]], avail={1: 5, 2: 3})
    H.run_sync(fac, mock, "products")
    res2, _, _ = H.run_sync(fac, mock, "products")
    assert res2["status"] == "success", res2
    assert res2["stats"]["created"] == 0
    assert res2["stats"]["updated"] >= 2
    assert H.count_rows(fac, CatalogProduct) == 2


# ---------------------------------------------------------------------------
# 4) 增量游标：完整无错才推进；截断不推进
# ---------------------------------------------------------------------------
def test_incremental_advances_cursor_only_when_clean(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    res, _, _ = H.run_sync(fac, mock, "products", job_type="incremental")
    assert res["status"] == "success", res
    # 游标推进到最大 update_time = 1700000002
    assert H.cursor_value(fac, resource="products") == "1700000002"


def test_incremental_cursor_not_advanced_on_truncation(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2, 3]])
    res, _, _ = H.run_sync(fac, mock, "products", job_type="incremental",
                           scope={"max_items": 1})
    assert res["status"] == "partial_success", res
    assert res["stats"]["truncated"] is True
    assert H.cursor_value(fac, resource="products") is None, "截断时游标绝不推进（否则漏数据）"


def test_incremental_uses_since_from_cursor(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    H.run_sync(fac, mock, "products", job_type="incremental")
    # 第二次增量：since 应来自游标（update_time_from 出现在请求中且等于游标）
    mock.calls.clear()
    H.run_sync(fac, mock, "products", job_type="incremental")
    list_calls = [c for c in mock.calls if c["api_path"] == H.PATH_ITEM_LIST]
    assert list_calls
    assert "update_time_from" in list_calls[0]["params"]
    assert int(list_calls[0]["params"]["update_time_from"]) == 1700000002


# ---------------------------------------------------------------------------
# 5) SKU 更新（原地更新，不新增）
# ---------------------------------------------------------------------------
def test_sku_update_in_place(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]], has_model=(1,), model_specs=[
        {"item_id": 1, "model_id": 11, "model_sku": "OLD", "model_status": "NORMAL",
         "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 5}}}])
    H.run_sync(fac, mock, "products")
    # 更新 SKU 名称/状态/库存
    H.seed_products(mock, [[1]], has_model=(1,), model_specs=[
        {"item_id": 1, "model_id": 11, "model_sku": "NEW", "model_status": "BANNED",
         "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 9}}}])
    res2, _, _ = H.run_sync(fac, mock, "products")
    assert res2["stats"]["created"] == 0, "SKU 更新不应新增"
    assert H.count_rows(fac, CatalogProductSku) == 1
    s = fac()
    try:
        sku = s.execute(select(CatalogProductSku)).scalars().first()
        assert sku.model_sku == "NEW"
        assert sku.model_status == "BANNED"
        assert (sku.stock_info_v2 or {}).get("summary_info", {}).get("total_available_stock") == 9
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 6) 下架安全对账：单次缺失不删；达阈值软删；复活
# ---------------------------------------------------------------------------
def test_delist_safe_reconcile_and_resurrect(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    H.run_sync(fac, mock, "products")
    # 第一次全量仅返回 item1 -> item2 单次缺失：不删、不软删，missing_count=1
    H.seed_products(mock, [[1]])
    H.run_sync(fac, mock, "products")
    s = fac()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2 is not None and p2.is_deleted is False and p2.missing_count == 1
    finally:
        s.close()
    assert H.count_rows(fac, CatalogProduct) == 2, "单次缺失绝不物理删除"
    # 连续 3 次缺失（默认阈值 3）-> 软删除，但行保留
    for _ in range(2):
        H.seed_products(mock, [[1]])
        H.run_sync(fac, mock, "products")
    s = fac()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2 is not None and p2.is_deleted is True and p2.missing_count >= 3
    finally:
        s.close()
    assert H.count_rows(fac, CatalogProduct) == 2
    # 重新出现 -> 复活（missing_count 归零、is_deleted False）
    H.seed_products(mock, [[1, 2]])
    H.run_sync(fac, mock, "products")
    s = fac()
    try:
        p2 = s.execute(select(CatalogProduct).where(CatalogProduct.external_item_id == 2)).scalars().first()
        assert p2.is_deleted is False and p2.missing_count == 0
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 7) 分页失败：列表失败（重试耗尽）-> 任务 FAILED
# ---------------------------------------------------------------------------
def test_list_pagination_failure_fails_job(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    mock.fail_script[H.PATH_ITEM_LIST] = [transient() for _ in range(30)]
    res, _, _ = H.run_sync(fac, mock, "products")
    assert res["status"] == "failed", res
    assert res["error"]
    assert H.count_rows(fac, CatalogProduct) == 0


# ---------------------------------------------------------------------------
# 8) 详情失败降级：摘要级落库 + 记错误 -> PARTIAL_SUCCESS（不丢整页）
# ---------------------------------------------------------------------------
def test_detail_failure_degrades_to_summary_write(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]])
    mock.fail_script[H.PATH_ITEM_BASE] = [transient() for _ in range(30)]
    res, _, _ = H.run_sync(fac, mock, "products")
    assert res["status"] == "partial_success", res
    assert res["stats"]["created"] == 2, "详情失败仍按摘要级落库（不丢整页）"
    assert any("get_item_base_info" in e for e in (res["stats"].get("errors") or [])), res["stats"]
    s = fac()
    try:
        prods = {p.external_item_id: p for p in s.execute(select(CatalogProduct)).scalars().all()}
        assert set(prods) == {1, 2}
        # 摘要级：仅 item_status（无 item_name 详情）
        assert prods[1].item_status == "NORMAL"
        assert prods[1].item_name is None
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 9) 游标恢复：截断 -> checkpoint -> 续跑完成，不重复、不早推
# ---------------------------------------------------------------------------
def test_cursor_resume_after_truncation_no_duplicate(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2], [3, 4]])
    svc, s = H.mk_svc(fac, mock)
    try:
        job, _ = svc.create_job(H.STORE_A1, "products", job_type="full",
                                scope={"page_size": 2, "max_items": 2})
        res1 = svc.run_job(job.id)
        assert res1["status"] == "partial_success", res1
        assert res1["checkpoint"]["offset"] == 2, res1["checkpoint"]
        assert H.count_rows(fac, CatalogProduct) == 2
        res2 = svc.run_job(job.id, resume=True)
        assert res2["status"] == "success", res2
        assert H.count_rows(fac, CatalogProduct) == 4
        ids = sorted(p.external_item_id for p in H.fetch_all(fac, CatalogProduct))
        assert ids == [1, 2, 3, 4], "续跑不重复、不漏"
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 10) 多店隔离：不同店数据互不污染
# ---------------------------------------------------------------------------
def test_multi_store_isolation(ctx):
    fac, _shared_mock, _ = ctx
    mock_a1 = H.new_mock()
    mock_a2 = H.new_mock()
    H.seed_products(mock_a1, [[1, 2]], avail={1: 5, 2: 3})
    H.seed_products(mock_a2, [[101, 102]], avail={101: 7, 102: 1})
    H.run_sync(fac, mock_a1, "products", store=H.STORE_A1)
    H.run_sync(fac, mock_a2, "products", store=H.STORE_A2)

    s = fac()
    try:
        a1 = {p.external_item_id for p in s.execute(
            select(CatalogProduct).where(CatalogProduct.store_id == H.STORE_A1)).scalars().all()}
        a2 = {p.external_item_id for p in s.execute(
            select(CatalogProduct).where(CatalogProduct.store_id == H.STORE_A2)).scalars().all()}
        assert a1 == {1, 2}
        assert a2 == {101, 102}
        assert a1.isdisjoint(a2)
    finally:
        s.close()

    # 再次全量同步 A1（mock 数据只含 1,2）不得影响 A2 的数据
    H.run_sync(fac, mock_a1, "products", store=H.STORE_A1)
    s = fac()
    try:
        a2 = {p.external_item_id for p in s.execute(
            select(CatalogProduct).where(CatalogProduct.store_id == H.STORE_A2)).scalars().all()}
        assert a2 == {101, 102}, "同步 A1 不得污染 A2 数据"
    finally:
        s.close()
