"""P2.9-06 业务统计 / 数据质量 REST API（只读、租户隔离）。

端点（前缀 /api/v1/stats；全部只读，任意有效成员可访问）：
- GET /stats/overview              总览（商品/SKU/订单/库存低库存/同步 聚合）
- GET /stats/products              商品统计（总数/在架/软删/按状态）
- GET /stats/orders                订单统计（总数/状态分布/金额按币种隔离）
- GET /stats/inventory/low-stock   低库存统计（阈值店铺默认+SKU 覆盖；未设/缺失不误判）
- GET /stats/sync                  同步任务统计（按状态/失败数/最近成功/最近任务）
- GET /stats/data-quality          数据质量体检（唯一键/孤儿/负库存/必填/软删观测）

安全：org 仅服务端解析（``get_tenant_context`` SEC-1）；所有查询强制 ``organization_id`` 过滤；
可选 ``store_id`` 仍在本 org 内（跨租户 store -> 空集，不泄露）。仅暴露业务聚合，无明文 PII/token。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.business_stats import BusinessStatsService
from app.services.data_quality import evaluate_data_quality

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])


@router.get("/overview")
def overview(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return BusinessStatsService(db, ctx).overview(store_id)


@router.get("/products")
def product_stats(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return BusinessStatsService(db, ctx).product_stats(store_id)


@router.get("/orders")
def order_stats(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return BusinessStatsService(db, ctx).order_stats(store_id)


@router.get("/inventory/low-stock")
def low_stock_stats(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return BusinessStatsService(db, ctx).low_stock_stats(store_id)


@router.get("/sync")
def sync_stats(
    store_id: int | None = None,
    recent_limit: int = 10,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return BusinessStatsService(db, ctx).sync_stats(store_id, recent_limit=recent_limit)


@router.get("/data-quality")
def data_quality(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return evaluate_data_quality(db, ctx.organization_id, store_id)
