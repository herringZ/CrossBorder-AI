"""平台适配器（P2.6-004）。

能力驱动（Capability-driven）Adapter 包。业务层依赖抽象 `Capability` 与抽象
Adapter 接口，**不出现 `if shop_type == ...`**（ADR-0004）。

本批实现范围：Shopee 商品 / 订单 / 库存**只读**能力（Mock 可运行，真实平台 NOT VERIFIED）。
"""
from __future__ import annotations

__all__ = ["platforms"]
