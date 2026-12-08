"""P2.10-02 分析服务统一入口（Web 与 MCP 共用）。

用法::

    from app.analytics import AnalysisService
    AnalysisService(session, ctx).analyze("product", store_id=101)
    AnalysisService(session, ctx).analyze("order")
    AnalysisService(session, ctx).analyze("inventory", store_id=101)

也可直接使用具名 service（``ProductAnalysisService`` 等）。
所有产出遵循统一分析信封（见 ``app.analytics.schema``），指标只来自后端 stats API。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.analytics.base import BaseAnalysisService
from app.analytics.definitions import ANALYSIS_TYPES
from app.analytics.inventory_analysis import InventoryAnalysisService
from app.analytics.order_analysis import OrderAnalysisService
from app.analytics.product_analysis import ProductAnalysisService
from app.security.tenant import TenantContext

_SERVICES: dict[str, type[BaseAnalysisService]] = {
    "product": ProductAnalysisService,
    "order": OrderAnalysisService,
    "inventory": InventoryAnalysisService,
}


class AnalysisService:
    """分析服务门面：按 ``analysis_type`` 分派到具体 service。"""

    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        llm_client: LLMClient | None = None,
        clock: Any | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self._llm_client = llm_client
        self._clock = clock

    def analyze(self, analysis_type: str, store_id: int | None = None) -> dict[str, Any]:
        service_cls = _SERVICES.get(analysis_type)
        if service_cls is None:
            raise ValueError(
                f"未知分析类型：{analysis_type!r}（允许 {ANALYSIS_TYPES}）"
            )
        service = service_cls(
            self.session,
            self.context,
            llm_client=self._llm_client,
            clock=self._clock,
        )
        return service.analyze(store_id)

    # 便捷方法
    def product(self, store_id: int | None = None) -> dict[str, Any]:
        return self.analyze("product", store_id)

    def order(self, store_id: int | None = None) -> dict[str, Any]:
        return self.analyze("order", store_id)

    def inventory(self, store_id: int | None = None) -> dict[str, Any]:
        return self.analyze("inventory", store_id)


__all__ = ["AnalysisService", "ANALYSIS_TYPES"]
