"""库存 DTO（契约 §6.2，派生自 stock_info_v2；**保留平台原始 id/status**）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class InventoryDTO:
    """统一库存 DTO。

    - ``item_id`` / ``model_id`` 为**平台原始 id**（不改写、不重编号）。
    - ``item_status`` / ``model_status`` 保留平台**原始 status**字符串。
    - ``stock_info_v2`` 保留原始库存结构；``available``/``reserved`` 为便捷摘要。
    """

    item_id: int
    model_id: int | None = None
    item_status: str | None = None
    model_status: str | None = None
    available: int | None = None
    reserved: int | None = None
    stock_info_v2: dict | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class StockBySku:
    sku: str
    item_id: int | None = None
    model_id: int | None = None
    available: int | None = None
    reserved: int | None = None
    item_status: str | None = None
    model_status: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
