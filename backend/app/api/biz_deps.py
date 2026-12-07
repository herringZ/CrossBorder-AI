"""P2.6-BIZ / P2.8-02：只读业务 API 共享依赖。

- 认证/多租户：复用 ``get_tenant_context``（org 仅服务端解析，SEC-1 实时校验）。
- 低层客户端 / 能力矩阵以依赖注入提供，便于测试覆盖（Mock 客户端 / 定制 Registry）。
- **P2.8-02 正式接线**：默认客户端由 ``ShopeeClientFactory`` 按 ``SHOPEE_CLIENT_MODE``
  决定 Mock / Live。**生产禁静默回退 Mock**：``APP_ENV=production`` 且模式为 mock（或
  Live 配置不完整）时构造直接报错，绝不静默降级；请求失败也**不回退** Mock。
  - 默认（非生产、未显式配置）为 ``MockShopeeClient``（真实联调 = NOT VERIFIED）。
  - 测试可 ``dependency_overrides[get_shopee_client]`` 注入 Mock/定制客户端。
"""
from __future__ import annotations

from fastapi import Depends

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.factory import build_shopee_client
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.catalog_query_service import CatalogQueryService


def get_shopee_client() -> ShopeeClient:
    """默认低层客户端：由 ``ShopeeClientFactory`` 按环境/配置构造 Mock 或 Live。

    fail-closed：生产环境 Mock 模式或 Live 配置不完整会抛错（不静默回退）。测试可 override。
    """
    return build_shopee_client()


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
