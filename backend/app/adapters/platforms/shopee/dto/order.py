"""订单 DTO（契约 §6.2，字段来自 542/557/543）。

**买家 PII 默认脱敏**（契约 §2.4）：默认构造只含脱敏后的 recipient_address；
未经敏感数据审批（CapabilityRequiresApprovalError）Adapter 不返回明文 PII。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: 脱敏占位符。
PII_MASK = "***MASKED***"


@dataclass
class RecipientAddress:
    """收件人地址（PII）。默认全部字段脱敏；仅受控执行路径 + 审批可见明文。"""

    name: str | None = None
    phone: str | None = None
    full_address: str | None = None
    masked: bool = True

    @classmethod
    def masked_placeholder(cls) -> "RecipientAddress":
        return cls(name=PII_MASK, phone=PII_MASK, full_address=PII_MASK, masked=True)


@dataclass
class OrderItem:
    item_id: int | None = None
    item_name: str | None = None
    model_id: int | None = None
    model_sku: str | None = None
    quantity_purchased: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class OrderSummary:
    order_sn: str
    order_status: str | None = None


@dataclass
class OrderDetail:
    order_sn: str
    order_status: str | None = None
    currency: str | None = None
    total_amount: float | None = None
    create_time: int | None = None
    update_time: int | None = None
    item_list: list[OrderItem] = field(default_factory=list)
    package_list: list[dict] = field(default_factory=list)
    recipient_address: RecipientAddress | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ShipmentSummary:
    order_sn: str | None = None
    package_number: str | None = None
