"""回归测试：库存详情 get_inventory 需从 get_item_base_info 的 item_list 包络中取条目，
避免 available/reserved 读不到 stock_info_v2 而误报 None（Reviewer Medium，P2.7）。"""
from __future__ import annotations

from app.adapters.platforms.shopee.adapters.base import (
    _inventory_from_body,
    _pick_inventory_item,
)


def test_get_inventory_unwraps_item_list_envelope() -> None:
    body = {
        "item_list": [
            {
                "item_id": 111,
                "item_status": "NORMAL",
                "stock_info_v2": {
                    "summary_info": {"total_available_stock": 42, "total_reserved_stock": 3}
                },
            }
        ]
    }
    item = _pick_inventory_item(body, 111, None)
    dto = _inventory_from_body(111, None, item)
    assert dto.available == 42
    assert dto.reserved == 3
    assert dto.item_status == "NORMAL"


def test_pick_inventory_item_fallback_when_no_item_list() -> None:
    body = {"stock_info_v2": {"summary_info": {"total_available_stock": 5, "total_reserved_stock": 1}}}
    item = _pick_inventory_item(body, 111, None)
    dto = _inventory_from_body(111, None, item)
    assert dto.available == 5
    assert dto.reserved == 1
