"""P2.6-BIZ：订单只读 REST API（GET /api/v1/stores/{store_id}/orders 及详情）。

- 只读：不提供任何写端点。
- 订单时间窗遵守 Adapter ≤15 天限制（Service/OrderListQuery 前置校验，超限 422）。
- 买家 PII 默认脱敏（Adapter 端处理）；本 API 不提供未脱敏明文读取参数。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.biz_deps import get_catalog_service
from app.api.schemas.biz import OrderDetailOut, OrderListOut

router = APIRouter(prefix="/api/v1/stores/{store_id}/orders", tags=["biz-orders"])


@router.get("", response_model=OrderListOut)
def list_orders(
    store_id: int,
    time_range_field: str = Query(
        "create_time",
        pattern="^(create_time|update_time)$",
        description="时间过滤字段（create_time/update_time）",
    ),
    time_from: int | None = Query(None, ge=0, description="起始时间（Unix 秒）"),
    time_to: int | None = Query(None, ge=0, description="结束时间（Unix 秒）"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量（1..100）"),
    cursor: str | None = Query(None, description="分页游标（官方 next_cursor）"),
    order_status: str | None = Query(None, description="订单状态筛选"),
    service=Depends(get_catalog_service),
) -> OrderListOut:
    return service.list_orders(
        store_id,
        time_range_field=time_range_field,
        time_from=time_from,
        time_to=time_to,
        page_size=page_size,
        cursor=cursor,
        order_status=order_status,
    )


@router.get("/{order_id}", response_model=OrderDetailOut)
def get_order(
    store_id: int,
    order_id: str,
    service=Depends(get_catalog_service),
) -> OrderDetailOut:
    return service.get_order(store_id, order_id)
