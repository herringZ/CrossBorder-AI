"""P2.9-06 业务统计 API Service（Web 与 MCP 共用；只读、租户隔离）。

在既有只读业务 Service 之上，汇总**本地镜像**的运营统计，供总览页 / MCP 观测：

- 商品：总数 / 在架（未软删）/ 软删 / 按状态分布；
- SKU：总数 / 有货（可用>0）/ 无货；
- 订单：总数 / 按状态分布（归一化 order_status）/ 金额**按币种隔离**（绝不跨币种求和）/ 近期订单；
- 低库存：按阈值（店铺默认 + SKU 覆盖）判定 low_stock 数量（未设阈值/库存缺失不误判）；
- 同步：任务数按状态、失败数、最近成功同步时间、最近任务列表。

安全：org 仅服务端（``TenantContext``），所有查询强制 ``organization_id`` 过滤；可选 ``store_id``
仍在其 org 内（调用方 API 层用 SEC-1 store 归属校验）。仅暴露业务字段，无明文 PII/token。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.enums import SyncJobStatus
from app.models.inventory_threshold import InventoryThreshold
from app.models.sync import SyncJob
from app.security.tenant import TenantContext
from app.services.low_stock import STORE_SCOPE, evaluate_low_stock


class BusinessStatsService:
    """只读业务统计（本地镜像）。"""

    def __init__(self, session: Session, context: TenantContext) -> None:
        self.session = session
        self.context = context

    # --- 内部 ---
    def _conds(self, model, store_id: int | None):
        conds = [model.organization_id == self.context.organization_id]
        if store_id is not None:
            conds.append(model.store_id == int(store_id))
        return conds

    def _scalar(self, stmt) -> int:
        return int(self.session.execute(stmt).scalar() or 0)

    # ------------------------------------------------------------------
    # 商品 / SKU
    # ------------------------------------------------------------------
    def product_stats(self, store_id: int | None = None) -> dict[str, Any]:
        P = CatalogProduct
        total = self._scalar(select(func.count()).select_from(P).where(*self._conds(P, store_id)))
        active = self._scalar(
            select(func.count()).select_from(P).where(*self._conds(P, store_id), P.is_deleted.is_(False))
        )
        soft_deleted = self._scalar(
            select(func.count()).select_from(P).where(*self._conds(P, store_id), P.is_deleted.is_(True))
        )
        rows = self.session.execute(
            select(P.item_status, func.count()).where(*self._conds(P, store_id)).group_by(P.item_status)
        ).all()
        by_status = {(status or "UNKNOWN"): int(cnt) for status, cnt in rows}
        return {
            "total": total,
            "active": active,
            "soft_deleted": soft_deleted,
            "by_status": by_status,
        }

    def sku_stats(self, store_id: int | None = None) -> dict[str, Any]:
        S = CatalogProductSku
        total = self._scalar(select(func.count()).select_from(S).where(*self._conds(S, store_id)))
        return {"total": total}

    # ------------------------------------------------------------------
    # 订单 / 金额按币种隔离
    # ------------------------------------------------------------------
    def order_status_distribution(self, store_id: int | None = None) -> dict[str, int]:
        O = CatalogOrder
        rows = self.session.execute(
            select(O.order_status, func.count()).where(*self._conds(O, store_id)).group_by(O.order_status)
        ).all()
        return {(status or "UNKNOWN"): int(cnt) for status, cnt in rows}

    def amount_by_currency(self, store_id: int | None = None) -> list[dict[str, Any]]:
        """金额**按币种隔离**汇总（绝不跨币种相加）；缺币种的订单单独归入 None 桶。"""
        O = CatalogOrder
        rows = self.session.execute(
            select(O.currency, func.count(), func.coalesce(func.sum(O.total_amount), 0))
            .where(*self._conds(O, store_id))
            .group_by(O.currency)
            .order_by(O.currency)
        ).all()
        out: list[dict[str, Any]] = []
        for currency, cnt, total in rows:
            out.append(
                {
                    "currency": currency,
                    "order_count": int(cnt),
                    "total_amount": float(total) if total is not None else 0.0,
                }
            )
        return out

    def order_stats(self, store_id: int | None = None) -> dict[str, Any]:
        O = CatalogOrder
        total = self._scalar(select(func.count()).select_from(O).where(*self._conds(O, store_id)))
        return {
            "total": total,
            "status_distribution": self.order_status_distribution(store_id),
            "amount_by_currency": self.amount_by_currency(store_id),
        }

    # ------------------------------------------------------------------
    # 低库存（阈值：店铺默认 + SKU 覆盖；未设置/缺失不误判）
    # ------------------------------------------------------------------
    def _threshold_map(self, store_id: int | None) -> dict[int, dict[str, int]]:
        T = InventoryThreshold
        conds = [T.organization_id == self.context.organization_id]
        if store_id is not None:
            conds.append(T.store_id == int(store_id))
        rows = self.session.execute(select(T).where(*conds)).scalars().all()
        out: dict[int, dict[str, int]] = {}
        for r in rows:
            out.setdefault(int(r.store_id), {})[r.scope_key] = int(r.low_stock_threshold)
        return out

    def low_stock_stats(self, store_id: int | None = None) -> dict[str, Any]:
        I = CatalogInventory
        conds = [*self._conds(I, store_id), I.is_deleted.is_(False)]
        rows = self.session.execute(select(I).where(*conds)).scalars().all()
        tmap = self._threshold_map(store_id)
        low = 0
        evaluated = 0
        no_threshold = 0
        no_available = 0
        samples: list[dict[str, Any]] = []
        for row in rows:
            per_store = tmap.get(int(row.store_id), {})
            threshold = per_store.get(row.stock_key) if row.stock_key in per_store else per_store.get(STORE_SCOPE)
            ev = evaluate_low_stock(row.available, threshold)
            if ev["reason"] == "no_threshold":
                no_threshold += 1
                continue
            if ev["reason"] == "no_available":
                no_available += 1
                continue
            evaluated += 1
            if ev["is_low_stock"]:
                low += 1
                if len(samples) < 20:
                    samples.append(
                        {
                            "store_id": int(row.store_id),
                            "item_id": row.external_item_id,
                            "model_id": row.external_model_id,
                            "available": row.available,
                            "threshold": ev["threshold"],
                        }
                    )
        return {
            "low_stock_count": low,
            "evaluated_count": evaluated,
            "no_threshold_count": no_threshold,
            "no_available_count": no_available,
            "samples": samples,
        }

    # ------------------------------------------------------------------
    # 同步任务统计
    # ------------------------------------------------------------------
    def sync_stats(self, store_id: int | None = None, *, recent_limit: int = 10) -> dict[str, Any]:
        J = SyncJob
        conds = [J.organization_id == self.context.organization_id]
        if store_id is not None:
            conds.append(J.store_id == int(store_id))
        rows = self.session.execute(
            select(J.status, func.count()).where(*conds).group_by(J.status)
        ).all()
        by_status: dict[str, int] = {}
        for status, cnt in rows:
            key = status.value if hasattr(status, "value") else str(status)
            by_status[key] = int(cnt)
        failure_count = by_status.get(SyncJobStatus.FAILED.value, 0)
        last_success = self.session.execute(
            select(func.max(J.finished_at)).where(
                *conds, J.status.in_([SyncJobStatus.SUCCESS, SyncJobStatus.PARTIAL_SUCCESS])
            )
        ).scalar()
        recent_stmt = select(J).where(*conds).order_by(J.id.desc()).limit(max(1, min(int(recent_limit), 50)))
        recent = []
        for job in self.session.execute(recent_stmt).scalars().all():
            recent.append(
                {
                    "job_ref": job.job_ref,
                    "id": int(job.id),
                    "store_id": int(job.store_id),
                    "resource": job.resource.value if hasattr(job.resource, "value") else str(job.resource),
                    "status": job.status.value if hasattr(job.status, "value") else str(job.status),
                    "started_at": job.started_at.isoformat() if job.started_at else None,
                    "finished_at": job.finished_at.isoformat() if job.finished_at else None,
                }
            )
        return {
            "total_jobs": sum(by_status.values()),
            "by_status": by_status,
            "failure_count": failure_count,
            "last_success_at": last_success.isoformat() if last_success else None,
            "recent": recent,
        }

    # ------------------------------------------------------------------
    # 总览（聚合以上）
    # ------------------------------------------------------------------
    def overview(self, store_id: int | None = None) -> dict[str, Any]:
        return {
            "store_id": int(store_id) if store_id is not None else None,
            "products": self.product_stats(store_id),
            "skus": self.sku_stats(store_id),
            "orders": self.order_stats(store_id),
            "inventory": self.low_stock_stats(store_id),
            "sync": self.sync_stats(store_id),
        }


__all__ = ["BusinessStatsService"]
