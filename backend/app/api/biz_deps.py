"""P2.6-BIZ：只读业务 API 共享依赖。

- 认证/多租户：复用 ``get_tenant_context``（org 仅服务端解析，SEC-1 实时校验）。
- 低层客户端 / 能力矩阵以依赖注入提供，便于测试覆盖（Mock 客户端 / 定制 Registry）。
  **默认客户端为 MockShopeeClient**：真实 Shopee HTTP 客户端本批未实现 -> NOT VERIFIED；
  所有默认响应带 mock 标记，不代表真实联调通过。
"""
from __future__ import annotations

from fastapi import Depends

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.mock import MockShopeeClient
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.catalog_query_service import CatalogQueryService


def get_shopee_client() -> ShopeeClient:
    """默认低层客户端（Mock；真实 HTTP = NOT VERIFIED）。测试可 override。"""
    return MockShopeeClient()


def get_capability_registry() -> CapabilityRegistry:
    """默认能力矩阵（元数据驱动，fail-closed）。测试可 override 以注入定制元数据。"""
    return CapabilityRegistry()


def get_catalog_service(
    ctx: TenantContext = Depends(get_tenant_context),
    db=Depends(get_db),
    client: ShopeeClient = Depends(get_shopee_client),
    registry: CapabilityRegistry = Depends(get_capability_registry),
) -> CatalogQueryService:
    """构造只读业务 Service（Web 与 MCP 共用同一 Service 层）。"""
    return CatalogQueryService(db, ctx, client=client, registry=registry)


__all__ = ["get_shopee_client", "get_capability_registry", "get_catalog_service"]
