"""Local Shop Adapter（契约 §2.5）。

**不复制业务实现**：仅继承统一 ``BaseShopeeAdapter``，把自身 shop_type 声明为
LOCAL 用于诊断/校验。所有商品/订单/库存逻辑与门控均在基类，差异由
``CapabilityRegistry`` 元数据驱动（业务层无任何 shop_type 条件分支）。
"""
from __future__ import annotations

from ..models import ShopType
from .base import BaseShopeeAdapter


class LocalShopAdapter(BaseShopeeAdapter):
    """本地店 Adapter（Shop API）。"""

    #: 声明的店铺类型（仅用于断言/诊断，不影响门控逻辑——门控在基类统一）。
    expected_shop_type = ShopType.LOCAL
