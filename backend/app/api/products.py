"""P2.6-BIZ：商品只读 REST API（GET /api/v1/stores/{store_id}/products 及详情）。

- 只读：不提供任何写端点（Phase 3 写能力未进入）。
- 路由 -> Schema 校验（Query/response_model）-> CatalogQueryService -> Adapter。
- 多租户：store 归属与授权上下文由 Service 层服务端解析；客户端 org 不被信任。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.biz_deps import get_catalog_service
from app.api.schemas.biz import ProductDetailOut, ProductListOut

router = APIRouter(
    prefix="/api/v1/stores/{store_id}/products", tags=["biz-products"]
)


@router.get("", response_model=ProductListOut)
def list_products(
    store_id: int,
    offset: int = Query(0, ge=0, description="分页偏移（>=0）"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量（1..100）"),
    item_status: str | None = Query(
        None, description="商品状态筛选（逗号分隔，如 NORMAL/BANNED）；默认 NORMAL"
    ),
    item_id: int | None = Query(None, description="按商品 ID 精确过滤"),
    keyword: str | None = Query(
        None, max_length=200, description="按名称或商品 ID 关键词过滤（当前页内）"
    ),
    service=Depends(get_catalog_service),
) -> ProductListOut:
    statuses = (
        [s.strip() for s in item_status.split(",") if s.strip()]
        if item_status
        else ["NORMAL"]
    )
    return service.list_products(
        store_id,
        offset=offset,
        page_size=page_size,
        item_status=statuses,
        item_id=item_id,
        keyword=keyword,
    )


@router.get("/{product_id}", response_model=ProductDetailOut)
def get_product(
    store_id: int,
    product_id: int,
    service=Depends(get_catalog_service),
) -> ProductDetailOut:
    return service.get_product(store_id, product_id)
