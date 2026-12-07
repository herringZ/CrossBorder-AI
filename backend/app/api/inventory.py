"""P2.6-BIZ：库存只读 REST API（GET /api/v1/stores/{store_id}/inventory...）。

- 只读：不提供任何写端点。
- 列表为派生分页（先取商品 item_ids，再批量查库存）；保留平台原始 id/status。
- SKU 查询命中则返回库存，未命中 404。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.biz_deps import get_catalog_service
from app.api.schemas.biz import InventoryItemOut, InventoryListOut, StockBySkuOut

router = APIRouter(
    prefix="/api/v1/stores/{store_id}/inventory", tags=["biz-inventory"]
)


@router.get("", response_model=InventoryListOut)
def list_inventory(
    store_id: int,
    offset: int = Query(0, ge=0, description="分页偏移（>=0）"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量（1..100）"),
    item_status: str | None = Query(
        None, description="商品状态筛选（逗号分隔）；默认 NORMAL"
    ),
    service=Depends(get_catalog_service),
) -> InventoryListOut:
    statuses = (
        [s.strip() for s in item_status.split(",") if s.strip()]
        if item_status
        else ["NORMAL"]
    )
    return service.list_inventory(
        store_id, offset=offset, page_size=page_size, item_status=statuses
    )


@router.get("/sku/{sku}", response_model=StockBySkuOut)
def get_inventory_by_sku(
    store_id: int,
    sku: str,
    service=Depends(get_catalog_service),
) -> StockBySkuOut:
    return service.get_inventory_by_sku(store_id, sku)


@router.get("/{item_id}", response_model=InventoryItemOut)
def get_inventory_item(
    store_id: int,
    item_id: int,
    model_id: int | None = Query(None, description="型号 ID（可选）"),
    service=Depends(get_catalog_service),
) -> InventoryItemOut:
    return service.get_inventory(store_id, item_id, model_id)
