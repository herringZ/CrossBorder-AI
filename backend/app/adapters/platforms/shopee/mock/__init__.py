"""Mock Shopee 客户端包（可替换，契约 §2.6）。

实现位于 ``mock/client.py``（L2：calls 记录脱敏，无明文 access_token/Secret）。
本包 re-export 便于 ``from ...mock import MockShopeeClient, rate_limit, transient``。
"""
from __future__ import annotations

from .client import MockShopeeClient, rate_limit, transient

__all__ = ["MockShopeeClient", "rate_limit", "transient"]
