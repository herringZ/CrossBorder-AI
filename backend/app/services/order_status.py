"""订单状态映射（P2.9-03）。

Shopee ``get_order_list`` / ``get_order_detail`` 返回的 ``order_status`` 为字符串枚举。
本地镜像需要**可统计、可对齐**的归一化状态，同时**保留平台原始值**以便排查：

- 已知状态（``KNOWN_ORDER_STATUSES``）-> 归一化为自身（大写）；
- 未知/新增状态 -> 归一化为 ``"UNKNOWN"``，但**原值写入 ``order_status_raw`` 保留**
  （绝不因未知而丢数据、也绝不猜测成某个已知状态）；
- 缺失（``None``/空串）-> 归一化为 ``None``（缺失≠未知，不伪造状态）。

统计口径：``order_status`` 可直接 group by；需要复核时回看 ``order_status_raw``。
"""
from __future__ import annotations

UNKNOWN = "UNKNOWN"

#: 官方 Shopee order_status 枚举（TW/Local/CB 通用主干）。
#: 来源：Shopee Open Platform order.get_order_list / get_order_detail（契约台账 §订单）。
KNOWN_ORDER_STATUSES = frozenset(
    {
        "UNPAID",
        "READY_TO_SHIP",
        "PROCESSED",
        "RETRY_SHIP",
        "SHIPPED",
        "TO_CONFIRM_RECEIVE",
        "IN_CANCEL",
        "CANCELLED",
        "TO_RETURN",
        "COMPLETED",
    }
)


def normalize_order_status(raw: str | None) -> tuple[str | None, str | None]:
    """把平台原始状态映射为 (归一化状态, 原始状态)。

    - 缺失 -> ``(None, None)``（不伪造）；
    - 已知 -> ``(大写规范值, 原始值)``；
    - 未知 -> ``("UNKNOWN", 原始值)``（保留原值）。
    """
    if raw is None:
        return None, None
    text = str(raw).strip()
    if not text:
        return None, raw
    norm = text.upper()
    if norm in KNOWN_ORDER_STATUSES:
        return norm, raw
    return UNKNOWN, raw


__all__ = ["UNKNOWN", "KNOWN_ORDER_STATUSES", "normalize_order_status"]
