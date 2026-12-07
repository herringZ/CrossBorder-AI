"""P2.9 TASK-11 · QA 矩阵 —— 库存同步可靠性 + 数据正确性 + 低库存（QA-OWNED，独立断言）。

覆盖（任务书「库存」逐项）：
  增 / 减 / 零（真实 0 如实存 0）/ 缺失（None 不伪装 0、不覆盖已知值）/ 重复（不重复）/
  SKU 删除安全对账（单次不删、达阈值软删、可复活）/ 低库存（店铺默认 + SKU 覆盖 + 未设不误判 + 缺失不误判）。

真实 Shopee / MySQL8 / Redis / Celery = NOT VERIFIED（内存 SQLite + MockShopeeClient）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.core.config import get_settings
from app.models.catalog import CatalogInventory
from app.services import low_stock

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


def _inv_by_item(fac):
    s = fac()
    try:
        return {r.external_item_id: r for r in s.execute(select(CatalogInventory)).scalars().all()}
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 1) 增加
# ---------------------------------------------------------------------------
def test_inventory_increase(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]], avail={1: 5})
    H.run_sync(fac, mock, "inventory")
    H.seed_products(mock, [[1]], avail={1: 10})
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert len(rows) == 1 and rows[1].available == 10


# ---------------------------------------------------------------------------
# 2) 减少（唯一快照替换，非累加）
# ---------------------------------------------------------------------------
def test_inventory_decrease_replace_not_accumulate(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]], avail={1: 10})
    H.run_sync(fac, mock, "inventory")
    H.seed_products(mock, [[1]], avail={1: 3})
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert len(rows) == 1
    assert rows[1].available == 3, "库存为唯一快照替换（10->3 应为 3，非 13）"


# ---------------------------------------------------------------------------
# 3) 真实 0 如实存 0
# ---------------------------------------------------------------------------
def test_inventory_explicit_zero(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]], avail={1: 0})
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert rows[1].available == 0, "上游明确 0 应如实存 0（不丢成 None）"


# ---------------------------------------------------------------------------
# 4) 缺失 None 不伪装 0
# ---------------------------------------------------------------------------
def test_inventory_missing_none_not_zero(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]], avail={1: None})  # 无 stock_info_v2
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert rows[1].available is None, "缺失不得伪装成 0"


# ---------------------------------------------------------------------------
# 5) 缺失不覆盖已有已知值
# ---------------------------------------------------------------------------
def test_inventory_missing_preserves_last_known(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1]], avail={1: 5})
    H.run_sync(fac, mock, "inventory")
    H.seed_products(mock, [[1]], avail={1: None})
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert rows[1].available == 5, "缺失不应覆盖已有已知库存值"


# ---------------------------------------------------------------------------
# 6) 重复同步不重复
# ---------------------------------------------------------------------------
def test_inventory_repeat_no_duplicates(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]], avail={1: 5, 2: 3})
    H.run_sync(fac, mock, "inventory")
    res2, _, _ = H.run_sync(fac, mock, "inventory")
    assert res2["stats"]["created"] == 0
    assert H.count_rows(fac, CatalogInventory) == 2


# ---------------------------------------------------------------------------
# 7) SKU 删除安全对账（单次不删 / 达阈值软删 / 复活）
# ---------------------------------------------------------------------------
def test_inventory_sku_delete_safe_reconcile(ctx):
    fac, mock, _ = ctx
    H.seed_products(mock, [[1, 2]], avail={1: 5, 2: 3})
    H.run_sync(fac, mock, "inventory")
    assert H.count_rows(fac, CatalogInventory) == 2
    # item2 单次缺失
    H.seed_products(mock, [[1]], avail={1: 5})
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert rows[2].is_deleted is False and rows[2].missing_count == 1, "单次缺失不软删"
    assert H.count_rows(fac, CatalogInventory) == 2, "行保留（不物理删除）"
    # 连续缺失达阈值 3 -> 软删
    for _ in range(2):
        H.seed_products(mock, [[1]], avail={1: 5})
        H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert rows[2].is_deleted is True and rows[2].missing_count >= 3
    assert H.count_rows(fac, CatalogInventory) == 2
    # 复活
    H.seed_products(mock, [[1, 2]], avail={1: 5, 2: 7})
    H.run_sync(fac, mock, "inventory")
    rows = _inv_by_item(fac)
    assert rows[2].is_deleted is False and rows[2].missing_count == 0 and rows[2].available == 7


# ---------------------------------------------------------------------------
# 8) 低库存阈值：店铺默认 / SKU 覆盖 / 未设不误判 / 缺失不误判
# ---------------------------------------------------------------------------
def test_low_stock_threshold_matrix(ctx):
    fac, _mock, _ = ctx
    s = fac()
    try:
        # 未设阈值 -> None -> 不误判
        assert low_stock.resolve_threshold(s, H.ORG_A, H.STORE_A1, "1:") is None
        ev = low_stock.evaluate_inventory_row(s, H.ORG_A, H.STORE_A1, "1:", 1)
        assert ev["is_low_stock"] is False and ev["reason"] == "no_threshold"
        # 店铺默认 5 -> 任意 SKU 生效
        low_stock.set_threshold(s, H.ORG_A, H.STORE_A1, scope_key=low_stock.STORE_SCOPE, threshold=5)
        s.commit()
        assert low_stock.resolve_threshold(s, H.ORG_A, H.STORE_A1, "9:") == 5
        # SKU 覆盖 10 优先
        low_stock.set_threshold(s, H.ORG_A, H.STORE_A1, scope_key="1:", threshold=10)
        s.commit()
        assert low_stock.resolve_threshold(s, H.ORG_A, H.STORE_A1, "1:") == 10
        assert low_stock.resolve_threshold(s, H.ORG_A, H.STORE_A1, "9:") == 5
        # 口径：available <= threshold 视为低；缺失不误判
        assert low_stock.evaluate_low_stock(5, 5)["is_low_stock"] is True
        assert low_stock.evaluate_low_stock(6, 5)["is_low_stock"] is False
        assert low_stock.evaluate_low_stock(None, 5)["is_low_stock"] is False
        assert low_stock.evaluate_low_stock(None, 5)["reason"] == "no_available"
        # 阈值按店隔离：其它店未配置不误判
        assert low_stock.resolve_threshold(s, H.ORG_B, H.STORE_B1, "1:") is None
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 9) 低库存 KPI：基于真实同步落库的库存计算（数据→业务口径闭环）
# ---------------------------------------------------------------------------
def test_low_stock_kpi_from_synced_inventory(ctx):
    fac, mock, _ = ctx
    # item1=3(低), item2=8(不低), item3=缺失(不误判)
    H.seed_products(mock, [[1, 2, 3]], avail={1: 3, 2: 8, 3: None})
    H.run_sync(fac, mock, "inventory")
    s = fac()
    try:
        low_stock.set_threshold(s, H.ORG_A, H.STORE_A1, scope_key=low_stock.STORE_SCOPE, threshold=5)
        s.commit()
        rows = list(s.execute(select(CatalogInventory)).scalars().all())
        low_ids, no_avail = [], 0
        for r in rows:
            ev = low_stock.evaluate_inventory_row(s, H.ORG_A, H.STORE_A1, r.stock_key, r.available)
            if r.available is None:
                no_avail += 1
            if ev["is_low_stock"]:
                low_ids.append(r.external_item_id)
        assert sorted(low_ids) == [1], low_ids
        assert no_avail == 1, "缺失 available 不应计入低库存（缺失≠0）"
    finally:
        s.close()
