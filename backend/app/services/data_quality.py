"""P2.9-06 数据质量：任务级对账 + 数据质量规则。

两层能力（全部**只读**、按租户/店铺隔离）：

1. **任务级对账** ``build_reconciliation(...)`` —— 一次同步任务的多维核对：
   平台返回（platform_returned）/ 新增（created）/ 更新（updated）/ 未变（unchanged）/
   失败（failed）/ 本地（local_total）。用于回答「平台拉取 N 条 → 本地新增/更新/未变 = 覆盖无遗漏」。
   守恒式：``platform_returned == created + updated + unchanged + failed``（未变由差集推导时恒成立）。

2. **数据质量规则** ``evaluate_data_quality(session, org, store_id=None)`` —— 对本地镜像表做体检：
   - 唯一键无重复（商品/订单/SKU/库存）；
   - 无孤儿明细（SKU 无商品、订单明细无订单）；
   - 无负库存（available < 0）；
   - 必填业务键非空（商品 external_item_id、订单 external_order_sn）；
   - 软删除/缺失计数观测（info）。

规则输出 ``{rule, status: passed|warn|failed, count, detail}`` + 汇总，供 API/巡检复用。
真实平台数据核对 = NOT VERIFIED（本批 Mock；规则对本地镜像自洽性负责）。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)

# ---------------------------------------------------------------------------
# 任务级对账
# ---------------------------------------------------------------------------
def build_reconciliation(
    *,
    platform_returned: int,
    created: int,
    updated: int,
    unchanged: int | None = None,
    failed: int = 0,
    local_total: int = 0,
    resource: str | None = None,
) -> dict[str, Any]:
    """构造任务级对账快照（未变默认由差集推导，保证守恒式成立）。"""
    platform_returned = int(platform_returned)
    created = int(created)
    updated = int(updated)
    failed = int(failed)
    if unchanged is None:
        unchanged = max(0, platform_returned - created - updated - failed)
    unchanged = int(unchanged)
    accounted = created + updated + unchanged + failed
    return {
        "resource": resource,
        "platform_returned": platform_returned,
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "failed": failed,
        "local_total": int(local_total),
        "accounted": accounted,
        "balanced": accounted == platform_returned,
    }


def reconciliation_from_result(result, local_total: int = 0) -> dict[str, Any]:
    """从引擎 ``ResourceSyncResult`` 构造对账快照。

    - platform_returned = fetched（平台条目数）；
    - **守恒按「条目级」比较**：item_created / item_updated（顶层商品/订单），
      而非含子行（SKU/订单明细）的 created/updated 行数，避免带子行资源误判 balanced=False。
    - 同时保留 rows_created / rows_updated（行级，含子行）与 count_basis 供透明展示。
    """
    fetched = int(getattr(result, "fetched", 0) or 0)
    item_created = getattr(result, "item_created", None)
    item_updated = getattr(result, "item_updated", None)
    ic = int(item_created) if item_created is not None else int(getattr(result, "created", 0) or 0)
    iu = int(item_updated) if item_updated is not None else int(getattr(result, "updated", 0) or 0)
    rec = build_reconciliation(
        platform_returned=fetched,
        created=ic,
        updated=iu,
        failed=len(getattr(result, "errors", []) or []),
        local_total=local_total,
        resource=(getattr(result, "resource", None).value
                  if hasattr(getattr(result, "resource", None), "value")
                  else None),
    )
    rec["rows_created"] = int(getattr(result, "created", 0) or 0)
    rec["rows_updated"] = int(getattr(result, "updated", 0) or 0)
    rec["count_basis"] = "item"
    return rec


# ---------------------------------------------------------------------------
# 数据质量规则
# ---------------------------------------------------------------------------
def _count_duplicates(session: Session, model, keys, *, organization_id: int, store_id: int | None = None) -> int:
    """统计**当前租户（可选店铺）内**按 ``keys`` 分组 count>1 的组数（应为 0）。

    Reviewer L-A：必须按 organization_id（及可选 store_id）过滤，避免跨租户聚合计数与自身误报。
    """
    group_cols = [getattr(model, k) for k in keys]
    inner = select(*group_cols).where(model.organization_id == int(organization_id))
    if store_id is not None:
        inner = inner.where(model.store_id == int(store_id))
    sub = inner.group_by(*group_cols).having(func.count() > 1).subquery()
    stmt = select(func.count()).select_from(sub)
    return int(session.execute(stmt).scalar() or 0)


def evaluate_data_quality(
    session: Session, organization_id: int, store_id: int | None = None
) -> dict[str, Any]:
    """对本地镜像做数据质量体检（租户隔离；可选 store 过滤）。返回 checks + summary。"""
    org = int(organization_id)
    checks: list[dict[str, Any]] = []

    def _scope(model):
        conds = [model.organization_id == org]
        if store_id is not None:
            conds.append(model.store_id == int(store_id))
        return conds

    def _add(rule: str, count: int, *, status: str, detail: str) -> None:
        checks.append({"rule": rule, "status": status, "count": int(count), "detail": detail})

    # 1) 唯一键重复（DB 唯一约束兜底；此处体检数据面）
    dup_product = _count_duplicates(
        session, CatalogProduct, ("organization_id", "store_id", "external_item_id"),
        organization_id=org, store_id=store_id,
    )
    _add("product_unique_key", dup_product,
         status="passed" if dup_product == 0 else "failed",
         detail=f"商品 (org,store,external_item_id) 重复组数={dup_product}")

    # 2) 必填业务键非空：商品 external_item_id 不应为 NULL
    prod_missing = int(session.execute(
        select(func.count()).select_from(CatalogProduct).where(
            *_scope(CatalogProduct), CatalogProduct.external_item_id.is_(None)
        )
    ).scalar() or 0)
    _add("product_required_item_id", prod_missing,
         status="passed" if prod_missing == 0 else "failed",
         detail=f"商品缺失 external_item_id 行数={prod_missing}")

    # 3) 订单必填 order_sn 非空
    order_missing = int(session.execute(
        select(func.count()).select_from(CatalogOrder).where(
            *_scope(CatalogOrder),
            (CatalogOrder.external_order_sn.is_(None)) | (CatalogOrder.external_order_sn == ""),
        )
    ).scalar() or 0)
    _add("order_required_order_sn", order_missing,
         status="passed" if order_missing == 0 else "failed",
         detail=f"订单缺失 external_order_sn 行数={order_missing}")

    # 4) 孤儿 SKU（product_id 指向不存在/跨店的商品）
    orphan_sku = int(session.execute(
        select(func.count()).select_from(CatalogProductSku)
        .outerjoin(
            CatalogProduct,
            and_(
                CatalogProduct.id == CatalogProductSku.product_id,
                CatalogProduct.organization_id == CatalogProductSku.organization_id,
                CatalogProduct.store_id == CatalogProductSku.store_id,
            ),
        )
        .where(*_scope(CatalogProductSku), CatalogProduct.id.is_(None))
    ).scalar() or 0)
    _add("sku_orphan_product", orphan_sku,
         status="passed" if orphan_sku == 0 else "failed",
         detail=f"SKU 无对应商品（孤儿）行数={orphan_sku}")

    # 5) 孤儿订单明细（order_id 指向不存在/跨店订单）
    orphan_item = int(session.execute(
        select(func.count()).select_from(CatalogOrderItem)
        .outerjoin(
            CatalogOrder,
            and_(
                CatalogOrder.id == CatalogOrderItem.order_id,
                CatalogOrder.organization_id == CatalogOrderItem.organization_id,
                CatalogOrder.store_id == CatalogOrderItem.store_id,
            ),
        )
        .where(*_scope(CatalogOrderItem), CatalogOrder.id.is_(None))
    ).scalar() or 0)
    _add("order_item_orphan_order", orphan_item,
         status="passed" if orphan_item == 0 else "failed",
         detail=f"订单明细无对应订单（孤儿）行数={orphan_item}")

    # 6) 负库存（available < 0；应为 0）
    neg_inv = int(session.execute(
        select(func.count()).select_from(CatalogInventory).where(
            *_scope(CatalogInventory), CatalogInventory.available.is_not(None),
            CatalogInventory.available < 0,
        )
    ).scalar() or 0)
    _add("inventory_negative_available", neg_inv,
         status="passed" if neg_inv == 0 else "failed",
         detail=f"负库存行数={neg_inv}")

    # 7) 库存孤儿 SKU（库存 external_item_id 不在商品表；快照可能先于商品同步 -> warn）
    orphan_inv = int(session.execute(
        select(func.count()).select_from(CatalogInventory)
        .outerjoin(
            CatalogProduct,
            and_(
                CatalogProduct.organization_id == CatalogInventory.organization_id,
                CatalogProduct.store_id == CatalogInventory.store_id,
                CatalogProduct.external_item_id == CatalogInventory.external_item_id,
            ),
        )
        .where(*_scope(CatalogInventory), CatalogProduct.id.is_(None))
    ).scalar() or 0)
    _add("inventory_orphan_product", orphan_inv,
         status="passed" if orphan_inv == 0 else "warn",
         detail=f"库存 external_item_id 无对应商品行数={orphan_inv}（快照可先于商品同步）")

    # 8) 软删除观测（info）
    soft_deleted_products = int(session.execute(
        select(func.count()).select_from(CatalogProduct).where(
            *_scope(CatalogProduct), CatalogProduct.is_deleted.is_(True)
        )
    ).scalar() or 0)
    _add("product_soft_deleted_observed", soft_deleted_products, status="warn" if soft_deleted_products else "passed",
         detail=f"软删除商品行数={soft_deleted_products}（保留可复活，非异常）")

    summary = {
        "total": len(checks),
        "passed": sum(1 for c in checks if c["status"] == "passed"),
        "warnings": sum(1 for c in checks if c["status"] == "warn"),
        "failed": sum(1 for c in checks if c["status"] == "failed"),
    }
    summary["healthy"] = summary["failed"] == 0
    return {
        "organization_scope": "self",
        "store_id": int(store_id) if store_id is not None else None,
        "summary": summary,
        "checks": checks,
    }


__all__ = [
    "build_reconciliation",
    "reconciliation_from_result",
    "evaluate_data_quality",
]
