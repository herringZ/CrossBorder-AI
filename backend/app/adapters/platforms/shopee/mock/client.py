"""Mock Shopee 客户端实现（契约 §2.6 / 目录 mock/client.py）。

内容见同名的 MockShopeeClient；``mock/__init__.py`` 复用本模块。
"""
from __future__ import annotations

from . import MockShopeeClient, rate_limit, transient

__all__ = ["MockShopeeClient", "rate_limit", "transient"]
