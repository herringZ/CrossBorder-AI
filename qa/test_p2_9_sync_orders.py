"""P2.9 TASK-11 · QA 矩阵 —— 订单同步可靠性 + 数据正确性（QA-OWNED，独立断言）。

覆盖（任务书「订单」逐项）：
  时间窗（≤15 天分片）/ 更新（原地更新不重复）/ 状态（已知映射 / 未知→UNKNOWN 保留原值）/
  多明细（含重复行 line_key 去重 / 明细收缩清理陈旧行）/ 重复同步不重复 / 部分失败（详情拉取失败）/
  PII（仅脱敏落库，绝无明文）。

真实 Shopee / MySQL8 / Redis / Celery = NOT VERIFIED（内存 SQLite + MockShopeeClient）。
"""
from __future__ import annotations

import time

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.adapters.platforms.shopee.mock import transient
from app.core.config import get_settings
from app.models.catalog import CatalogOrder, CatalogOrderItem
from app.services.catalog_sync import PII_MASK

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
# 1) 订单 + 明细落库（多明细）
# ---------------------------------------------------------------------------
def test_order_full_persists_order_and_items(ctx):
    fac, mock, _ = ctx
    items = [
        {"item_id": 1, "model_id": 11, "model_sku": "A", "item_name": "A", "quantity_purchased": 2},
        {"item_id": 2, "model_id": 22, "model_sku": "B", "item_name": "B", "quantity_purchased": 3},
    ]
    H.seed_orders(mock, [H.order_detail("SN1", amount=250.0, items=items)])
    res, _, _ = H.run_sync(fac, mock, "orders", store=H.STORE_A1)
    assert res["status"] == "success", res
    assert H.count_rows(fac, CatalogOrder) == 1
    assert H.count_rows(fac, CatalogOrderItem) == 2
    s = fac()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.external_order_sn == "SN1"
        assert order.order_status == "READY_TO_SHIP"
        assert order.currency == "TWD"
        assert float(order.total_amount) == 250.0
        item_qtys = sorted(i.quantity_purchased for i in s.execute(select(CatalogOrderItem)).scalars().all())
        assert item_qtys == [2, 3]
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 2) PII 仅脱敏落库
# ---------------------------------------------------------------------------
def test_order_pii_masked_never_plaintext(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1")])
    H.run_sync(fac, mock, "orders")
    s = fac()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.buyer_name_masked == PII_MASK
        assert order.buyer_phone_masked == PII_MASK
        assert order.buyer_address_masked == PII_MASK
        blob = f"{order.buyer_name_masked}|{order.buyer_phone_masked}|{order.buyer_address_masked}"
        assert "Alice" not in blob and "0900000000" not in blob and "Secret St." not in blob
    finally:
        s.close()
    # API 只读投影也不含明文
    from app.services.catalog_sync import serialize_order
    s = fac()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        text = str(serialize_order(order))
        assert "Alice" not in text and "0900000000" not in text
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 3) 状态映射：已知=规范值；未知=UNKNOWN 且保留原值
# ---------------------------------------------------------------------------
def test_order_status_known_and_unknown(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN_KNOWN", status="READY_TO_SHIP")])
    H.run_sync(fac, mock, "orders")
    H.seed_orders(mock, [H.order_detail("SN_UNKNOWN", status="BRAND_NEW_STATUS")])
    H.run_sync(fac, mock, "orders")
    s = fac()
    try:
        rows = {o.external_order_sn: o for o in s.execute(select(CatalogOrder)).scalars().all()}
        assert rows["SN_KNOWN"].order_status == "READY_TO_SHIP"
        assert rows["SN_KNOWN"].order_status_raw == "READY_TO_SHIP"
        assert rows["SN_UNKNOWN"].order_status == "UNKNOWN"
        assert rows["SN_UNKNOWN"].order_status_raw == "BRAND_NEW_STATUS"
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 4) 订单更新（原地更新，不新增）
# ---------------------------------------------------------------------------
def test_order_update_in_place(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1", status="READY_TO_SHIP", amount=100.0)])
    H.run_sync(fac, mock, "orders")
    H.seed_orders(mock, [H.order_detail("SN1", status="COMPLETED", amount=120.0)])
    res2, _, _ = H.run_sync(fac, mock, "orders")
    assert res2["stats"]["created"] == 0
    assert res2["stats"]["updated"] >= 1
    assert H.count_rows(fac, CatalogOrder) == 1
    s = fac()
    try:
        order = s.execute(select(CatalogOrder)).scalars().first()
        assert order.order_status == "COMPLETED"
        assert float(order.total_amount) == 120.0
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 5) 多明细：重复行 line_key 去重；明细收缩清理陈旧行（仅该订单）
# ---------------------------------------------------------------------------
def test_order_duplicate_lines_and_stale_cleanup(ctx):
    fac, mock, _ = ctx
    dup_items = [
        {"item_id": 1, "model_id": 11, "model_sku": "A", "item_name": "A", "quantity_purchased": 1},
        {"item_id": 1, "model_id": 11, "model_sku": "A", "item_name": "A", "quantity_purchased": 1},
        {"item_id": 2, "model_id": 22, "model_sku": "B", "item_name": "B", "quantity_purchased": 2},
    ]
    H.seed_orders(mock, [H.order_detail("SN1", items=dup_items)])
    H.run_sync(fac, mock, "orders")
    s = fac()
    try:
        keys = sorted(i.line_key for i in s.execute(select(CatalogOrderItem)).scalars().all())
        assert keys == ["1:11", "1:11#2", "2:22"], keys
    finally:
        s.close()
    assert H.count_rows(fac, CatalogOrderItem) == 3
    # 明细收缩为 1 条 -> 陈旧行被清理
    H.seed_orders(mock, [H.order_detail("SN1", items=[
        {"item_id": 1, "model_id": 11, "model_sku": "A", "item_name": "A", "quantity_purchased": 1}])])
    H.run_sync(fac, mock, "orders")
    s = fac()
    try:
        rows = list(s.execute(select(CatalogOrderItem)).scalars().all())
        assert len(rows) == 1 and rows[0].line_key == "1:11"
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 6) 时间窗 ≤15 天分片
# ---------------------------------------------------------------------------
def test_order_time_window_split_within_15_days(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1")])
    now = int(time.time())
    res, _, _ = H.run_sync(fac, mock, "orders", scope={"time_range_days": 30, "time_to": now})
    assert res["status"] == "success", res
    list_calls = [c for c in mock.calls if c["api_path"] == H.PATH_ORDER_LIST]
    assert len(list_calls) == 2, "30 天应切为 2 个 ≤15 天窗口"
    for c in list_calls:
        span = int(c["params"]["time_to"]) - int(c["params"]["time_from"])
        assert span <= 15 * 24 * 3600, span


# ---------------------------------------------------------------------------
# 7) 重复同步不重复
# ---------------------------------------------------------------------------
def test_order_repeat_no_duplicates(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1"), H.order_detail("SN2")])
    H.run_sync(fac, mock, "orders")
    res2, _, _ = H.run_sync(fac, mock, "orders")
    assert res2["stats"]["created"] == 0
    assert H.count_rows(fac, CatalogOrder) == 2
    assert H.count_rows(fac, CatalogOrderItem) == 2


# ---------------------------------------------------------------------------
# 8) 部分失败：详情拉取失败（重试耗尽）-> 记错误、不落订单、任务 FAILED（不掩盖）
# ---------------------------------------------------------------------------
def test_order_detail_failure_partial(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1")])
    mock.fail_script[H.PATH_ORDER_DETAIL] = [transient() for _ in range(30)]
    res, _, _ = H.run_sync(fac, mock, "orders")
    assert res["status"] == "failed", res
    assert any("get_order_detail" in e for e in (res["stats"].get("errors") or [])), res["stats"]
    assert H.count_rows(fac, CatalogOrder) == 0


# ---------------------------------------------------------------------------
# 9) 部分成功：max_items 截断 -> PARTIAL_SUCCESS，已落库部分数据
# ---------------------------------------------------------------------------
def test_order_truncation_partial(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1"), H.order_detail("SN2")])
    res, _, _ = H.run_sync(fac, mock, "orders", scope={"max_items": 1})
    assert res["status"] == "partial_success", res
    assert res["stats"]["truncated"] is True
    assert H.count_rows(fac, CatalogOrder) == 1


# ---------------------------------------------------------------------------
# 10) 订单无「删除」概念：某次未返回的旧订单不被删除
# ---------------------------------------------------------------------------
def test_order_not_deleted_when_absent(ctx):
    fac, mock, _ = ctx
    H.seed_orders(mock, [H.order_detail("SN1"), H.order_detail("SN2")])
    H.run_sync(fac, mock, "orders")
    H.seed_orders(mock, [H.order_detail("SN1")])  # 第二次仅 SN1
    H.run_sync(fac, mock, "orders")
    s = fac()
    try:
        sns = {o.external_order_sn for o in s.execute(select(CatalogOrder)).scalars().all()}
        assert sns == {"SN1", "SN2"}, "订单无删除语义，缺席旧订单不得被删"
    finally:
        s.close()
