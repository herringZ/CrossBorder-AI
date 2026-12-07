"""低库存阈值评估（P2.9-04）。

两级阈值：店铺默认（``scope_key=""``）+ SKU 覆盖（``scope_key=<stock_key>``）。
**未设置不误判**：无 SKU 覆盖且无店铺默认 -> 阈值 ``None`` -> 判定「非低库存」
（``reason="no_threshold"``），绝不把「没配」当成「0 阈值」把所有 SKU 判低。

口径：``available <= threshold`` 视为低库存（含阈值本身，即「达到或低于阈值」）。
``available`` 缺失（``None``）时无法判定 -> 非低库存（``reason="no_available"``），
且绝不把缺失当作 0（缺失≠0）。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.inventory_threshold import InventoryThreshold

#: 店铺级默认阈值使用的 scope_key 哨兵（空串）。
STORE_SCOPE = ""


def set_threshold(
    session: Session,
    organization_id: int,
    store_id: int,
    *,
    scope_key: str,
    threshold: int,
) -> InventoryThreshold:
    """新增/更新一条阈值配置（按 org + store + scope_key 幂等 upsert）。"""
    scope_key = scope_key or STORE_SCOPE
    stmt = select(InventoryThreshold).where(
        InventoryThreshold.organization_id == organization_id,
        InventoryThreshold.store_id == store_id,
        InventoryThreshold.scope_key == scope_key,
    )
    row = session.execute(stmt).scalars().first()
    if row is None:
        row = InventoryThreshold(
            organization_id=organization_id,
            store_id=store_id,
            scope_key=scope_key,
            low_stock_threshold=int(threshold),
        )
        session.add(row)
    else:
        row.low_stock_threshold = int(threshold)
    session.flush()
    return row


def resolve_threshold(
    session: Session,
    organization_id: int,
    store_id: int,
    stock_key: str | None,
) -> int | None:
    """解析某 SKU 的生效阈值：SKU 覆盖优先，其次店铺默认，都没有则 ``None``。"""
    stmt = select(InventoryThreshold).where(
        InventoryThreshold.organization_id == organization_id,
        InventoryThreshold.store_id == store_id,
        InventoryThreshold.scope_key.in_([stock_key or "", STORE_SCOPE]),
    )
    rows = list(session.execute(stmt).scalars().all())
    by_scope = {r.scope_key: r.low_stock_threshold for r in rows}
    if stock_key and stock_key in by_scope:
        return by_scope[stock_key]
    return by_scope.get(STORE_SCOPE)


def evaluate_low_stock(available: int | None, threshold: int | None) -> dict:
    """纯函数：根据可用库存与阈值给出低库存判定（未设阈值/缺失不误判）。"""
    if threshold is None:
        return {"is_low_stock": False, "threshold": None, "reason": "no_threshold"}
    if available is None:
        return {"is_low_stock": False, "threshold": int(threshold), "reason": "no_available"}
    is_low = int(available) <= int(threshold)
    return {
        "is_low_stock": is_low,
        "threshold": int(threshold),
        "reason": "below_or_equal_threshold" if is_low else "above_threshold",
    }


def evaluate_inventory_row(
    session: Session, organization_id: int, store_id: int, stock_key: str | None, available: int | None
) -> dict:
    """便捷组合：解析阈值 + 评估（供业务查询/统计复用）。"""
    threshold = resolve_threshold(session, organization_id, store_id, stock_key)
    return evaluate_low_stock(available, threshold)


__all__ = [
    "STORE_SCOPE",
    "set_threshold",
    "resolve_threshold",
    "evaluate_low_stock",
    "evaluate_inventory_row",
]
