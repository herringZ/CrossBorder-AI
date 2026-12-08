"""P2.10-09 分析 REST API（供 Web AI 工作台与 MCP/DSH 工具复用；**只读、租户隔离**）。

背景：P2.10-02/03/04/05 的 ``app/analytics`` 分析层（商品/订单/库存 AI 分析）当时
**仅提供服务、未绑定 HTTP 路由**（t2 明确「路由接线留给 Web/Agent/MCP 任务」）。本路由即该
接线点：把分析层以**只读 GET** 暴露给 Web 与 MCP，二者复用同一 Service 层，MCP 不直连 DB、
不复制业务逻辑、不重算指标。

端点（前缀 ``/api/v1/analytics``，全部只读、需认证 + 多租户）：

- ``GET /analytics/store``      店铺/组织经营表现快照（overview 聚合 + 数据新鲜度；无 LLM）
- ``GET /analytics/product``    商品 AI 分析（后端 stats 聚合 + 规则结论 + LLM 解释）
- ``GET /analytics/order``      订单 AI 分析（金额**按币种隔离**，绝不跨币种相加）
- ``GET /analytics/inventory``  库存 AI 分析（低库存阈值判定；未设阈值/缺失不误判）

安全（强制，与团队 P2.10 约束一致）：
- **指标只来自后端 stats API**（``BusinessStatsService`` 聚合），**LLM 只解释/建议、绝不产生指标**；
  LLM 叙述与 ``metrics`` 结构隔离，无法在指标核对的数字会被标记 ``verified=false``（疑似编造）。
- **org 仅服务端解析**（``get_tenant_context`` SEC-1）；若带 ``store_id`` 则先做**店铺归属校验**
  （跨租户/不存在 -> 403，不发起任何聚合查询、不泄露跨租户数据）。
- **只读**：全部 GET，无任何写操作，不进入 Phase 3。
- **无 secret/PII**：仅暴露业务聚合；订单分析不含买家明文 PII / token / 密钥。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.analytics.definitions import ANALYSIS_VERSION
from app.analytics.service import AnalysisService
from app.db.session import get_db
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.agent_tools import ToolPermissionError, validate_store
from app.services.business_stats import BusinessStatsService
from app.services.rate_limit import ai_rate_limit

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


def get_analytics_llm_client() -> LLMClient | None:
    """LLM 客户端依赖：默认 None（由 registry 解析 provider）；测试可 override 注入 MockProvider。"""
    return None


def _ensure_store_owned(db: Session, ctx: TenantContext, store_id: int | None) -> None:
    """店铺归属校验（跨租户/不存在 -> 403；不发起后续聚合）。"""
    try:
        validate_store(db, ctx, store_id)
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


def _store_performance(db: Session, ctx: TenantContext, store_id: int | None) -> dict[str, Any]:
    """店铺/组织经营表现快照：overview 聚合 + 数据新鲜度（无 LLM，纯后端聚合）。"""
    _ensure_store_owned(db, ctx, store_id)
    stats = BusinessStatsService(db, ctx)
    overview = stats.overview(store_id)
    sync = stats.sync_stats(store_id, recent_limit=1)
    now = datetime.now(timezone.utc)
    sync_block = (overview.get("sync") or {}) if isinstance(overview, dict) else {}
    cutoff = sync_block.get("last_success_at")
    failure = int(sync_block.get("failure_count", 0) or 0)
    warnings = [f"存在 {failure} 个失败的同步任务，数据可能不完整。"] if failure else []
    limitations = [
        "指标全部来自后端 stats API（本地镜像聚合），非实时平台直连；数据新鲜度见 data_as_of。",
        "数据来源为本地镜像（可能来自 Mock 同步）；真实平台数据核验 = NOT VERIFIED。",
        "本分析只读，不执行任何写操作，不进入 Phase 3。",
    ]
    if cutoff is None:
        limitations.append("无成功同步记录，数据新鲜度未知（data_as_of=None），请以实际同步状态为准。")
    return {
        "analysis_type": "store",
        "analysis_version": ANALYSIS_VERSION,
        "store_id": int(store_id) if store_id is not None else None,
        "generated_at": now.isoformat(),
        "data_as_of": cutoff,
        "data_source": "stats_api",
        "is_mock": False,
        "metrics": overview,
        "findings": [],
        "warnings": warnings,
        "limitations": limitations,
        "data_sufficiency": {
            "sufficient": bool(overview),
            "reason": "" if overview else "无可用聚合数据",
            "row_basis": {"source": "stats.overview"},
        },
        "evidence": {"stats_snapshot": overview, "data_freshness": sync},
    }


def _analysis(
    analysis_type: str,
    store_id: int | None,
    ctx: TenantContext,
    db: Session,
    llm_client: LLMClient | None,
) -> dict[str, Any]:
    _ensure_store_owned(db, ctx, store_id)
    # P2.10-11：AI 分析端点频率限制（按 org+user；超限 429）。
    ai_rate_limit(
        organization_id=ctx.organization_id, user_id=ctx.user_id,
        scope=f"analytics:{analysis_type}",
    )
    return AnalysisService(db, ctx, llm_client=llm_client).analyze(analysis_type, store_id)


@router.get("/store")
def store_performance(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    return _store_performance(db, ctx, store_id)


@router.get("/product")
def product_analysis(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_analytics_llm_client),
) -> dict:
    return _analysis("product", store_id, ctx, db, llm_client)


@router.get("/order")
def order_analysis(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_analytics_llm_client),
) -> dict:
    return _analysis("order", store_id, ctx, db, llm_client)


@router.get("/inventory")
def inventory_analysis(
    store_id: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    llm_client: LLMClient | None = Depends(get_analytics_llm_client),
) -> dict:
    return _analysis("inventory", store_id, ctx, db, llm_client)


__all__ = ["router", "get_analytics_llm_client"]
