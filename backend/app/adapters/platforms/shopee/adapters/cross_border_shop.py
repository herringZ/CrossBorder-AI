"""Cross Border Shop Adapter（契约 §2.5）。

**不复制业务实现**：继承统一 ``BaseShopeeAdapter``，shop_type 声明为 CROSS_BORDER。
跨境店与本地店当前官方口径下 Shop API 能力集一致（差异在未来 Merchant 级能力，
本批 UNVERIFIED 未纳入）；差异由 ``CapabilityRegistry`` 元数据驱动，不靠代码分支。
"""
from __future__ import annotations

from ..models import ShopType
from .base import BaseShopeeAdapter


class CrossBorderShopAdapter(BaseShopeeAdapter):
    """跨境店 Adapter（Shop API；可选 merchant_id 由 ShopIdentity 承载）。"""

    expected_shop_type = ShopType.CROSS_BORDER
