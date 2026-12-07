"""Shopee Adapter 平台包（P2.6-004）。

能力驱动 Shopee Adapter（Mock 可运行；真实 Shopee = NOT VERIFIED）。

目录（见 docs/P2_6_003_004_CONTRACT.md §2.1）：
    client.py  auth.py  signer.py  capabilities.py  registry.py  models.py  exceptions.py
    adapters/base.py  adapters/local_shop.py  adapters/cross_border_shop.py
    services/product.py  services/order.py  services/inventory.py
    mock/client.py  dto/*
"""
from __future__ import annotations

#: 本批次真实平台对接状态：无 Partner Key / 未联调。
REAL_PLATFORM_STATUS = "NOT_VERIFIED"
#: 所有 Mock 结果统一标记（契约要求显式 mock:true）。
MOCK_MARKER = "MOCK"

__all__ = ["REAL_PLATFORM_STATUS", "MOCK_MARKER"]
