"""Adapters 子包。"""
from __future__ import annotations

from .base import BaseShopeeAdapter, ShopeeShopAdapter
from .local_shop import LocalShopAdapter
from .cross_border_shop import CrossBorderShopAdapter

__all__ = [
    "BaseShopeeAdapter",
    "ShopeeShopAdapter",
    "LocalShopAdapter",
    "CrossBorderShopAdapter",
]
