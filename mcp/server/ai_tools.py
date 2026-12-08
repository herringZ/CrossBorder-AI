"""CrossBorder AI MCP — P2.10-09 AI 分析 / 运营建议 / 报告工具（**只读**）。

新增 7 个 AI 工具（供 DSH 自然语言分析接入），全部经 ``BizApiClient`` 调后端**只读 REST API**
（复用后端分析 / 运营建议 / 报告 Service 层；MCP **不直连 DB、不复制业务逻辑、不重算指标**）：

    analyze_store_performance     店铺/组织经营表现（GET /api/v1/analytics/store）
    analyze_product_performance   商品表现分析（GET /api/v1/analytics/product）
    analyze_order_performance     订单表现分析（GET /api/v1/analytics/order，金额**按币种隔离**）
    analyze_inventory_risk        库存风险分析（GET /api/v1/analytics/inventory，低库存阈值）
    get_operation_suggestions     运营建议/待办列表（GET /api/v1/operation-suggestions）
    generate_operation_report     生成日报/周报（POST /api/v1/operation-reports/generate，仅写报告记录）
    list_operation_reports        日报/周报历史（GET /api/v1/operation-reports）

边界与安全（强制，与团队 P2.10 约束一致）：
- **只读**：分析/查询工具仅 GET；``generate_operation_report`` 仅创建「报告记录」，**不改任何业务数据**
  （报告内容全部来自后端只读 stats/analytics），不进入 Phase 3。无 execute/SQL/任意 HTTP 绕过。
- **无 org 参数**：工具 schema 不含 org/organization_id/user_id/device_id；org 由后端 SEC-1 依用户
  JWT 的 ``sub`` 实时解析（身份来自每请求设备凭证 → 短期用户 JWT，见 server.identity）。
- **店铺归属**：带 ``store_id`` 时先经后端只读 ``GET /api/v1/stores``（按用户 org 过滤）做归属预校验，
  跨租户/不存在 -> 403，**不发起任何聚合查询、不泄露跨租户数据**。
- **数据来源/统计时间/is_mock**：每个结果都带 ``data_source``、``as_of``（统计生成时间）、``data_as_of``
  （数据截止/最近成功同步，若有）与 ``is_mock``（是否 Mock/离线 AI；真实平台/模型 = NOT VERIFIED）。
- **默认无 PII / 不泄 secret**：仅透传后端业务聚合；无买家明文 PII / token / 密钥 / 设备凭证 / JWT；
  MCP 边界 ``_redact`` 递归剔除 ``organization_id``/``user_id``/``device_id`` 等内部标识。
- **错误可解释**：统一结构化错误信封 ``{ok:false,error:{code,message,http_status}}``（fail-closed）。
"""
from __future__ import annotations

from typing import Annotated, Any, Awaitable, Callable, Literal

from pydantic import Field

from mcp.server.mcpserver import Context

from .biz_client import BizApiClient
from .biz_tools import _ensure_store_owned, _now_iso, _run

#: 分析/报告/建议列表的返回上限（与后端约定一致）。
_MAX_LIMIT = 200


def _decorate(
    data: Any, *, data_source: str, is_mock_default: bool = False
) -> dict[str, Any]:
    """为后端结果补充「数据来源 + 统计时间 + is_mock」元信息（不改变后端业务口径）。"""
    out: dict[str, Any] = dict(data) if isinstance(data, dict) else {"value": data}
    out.setdefault("data_source", data_source)
    if "is_mock" not in out:
        out["is_mock"] = bool(is_mock_default)
    if "as_of" not in out:
        # 统计时间：优先后端生成时间 / 数据截止；否则本次调用时间。
        out["as_of"] = out.get("generated_at") or out.get("data_as_of") or _now_iso()
    return out


_StoreArg = Annotated[
    int | None,
    Field(
        description=(
            "Optional store id (server-enforced ownership). Must belong to the authenticated "
            "user's org; cross-tenant/absent -> 403. Omit for an org-wide analysis."
        ),
        ge=1,
    ),
]


# ---------------------------------------------------------------------------
# 分析工具（只读；复用后端 /api/v1/analytics/* 分析 Service 层）
# ---------------------------------------------------------------------------
async def analyze_store_performance(ctx: Context, store_id: _StoreArg = None) -> dict:
    """Store/org performance snapshot (read-only): overview aggregates + data freshness.

    Returns an analysis envelope with ``data_source``, ``as_of``/``data_as_of``, ``is_mock`` and
    ``metrics`` (products/skus/orders/inventory/sync). No org parameter; internal ids redacted.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.analytics_store(store_id=store_id)
        return _decorate(data, data_source="stats_api")

    return await _run("analyze_store_performance", ctx, call)


async def analyze_product_performance(ctx: Context, store_id: _StoreArg = None) -> dict:
    """Product AI analysis (read-only): backend stats aggregation + rule findings + LLM insight.

    Metrics come exclusively from the backend stats API; the LLM only explains (never fabricates
    metrics). Returns ``{analysis_type:'product', metrics, findings, ai_insight, data_source,
    data_as_of, is_mock, warnings, limitations, data_sufficiency, ...}``. No org parameter.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.analytics("product", store_id=store_id)
        return _decorate(data, data_source="stats_api")

    return await _run("analyze_product_performance", ctx, call)


async def analyze_order_performance(ctx: Context, store_id: _StoreArg = None) -> dict:
    """Order AI analysis (read-only). Amounts are per-currency and NEVER summed across currencies.

    Returns ``{analysis_type:'order', metrics(amount_by_currency ...), findings, ai_insight,
    data_source, data_as_of, is_mock, ...}``. No org parameter; no buyer plaintext PII.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.analytics("order", store_id=store_id)
        return _decorate(data, data_source="stats_api")

    return await _run("analyze_order_performance", ctx, call)


async def analyze_inventory_risk(ctx: Context, store_id: _StoreArg = None) -> dict:
    """Inventory risk AI analysis (read-only): low-stock thresholds + rule findings + LLM insight.

    Low-stock uses the shared backend thresholds (store default + SKU override; unset/missing are
    not falsely flagged). Returns ``{analysis_type:'inventory', metrics, findings, ai_insight,
    data_source, data_as_of, is_mock, ...}``. No org parameter.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.analytics("inventory", store_id=store_id)
        return _decorate(data, data_source="stats_api")

    return await _run("analyze_inventory_risk", ctx, call)


# ---------------------------------------------------------------------------
# 运营建议 / 报告（只读查询 + 人工触发生成报告记录；不改业务数据）
# ---------------------------------------------------------------------------
async def get_operation_suggestions(
    ctx: Context,
    store_id: _StoreArg = None,
    status: Annotated[
        str | None,
        Field(description="Optional status filter: pending | accepted | dismissed | completed."),
    ] = None,
    priority: Annotated[
        str | None, Field(description="Optional priority filter: low | medium | high.")
    ] = None,
    limit: Annotated[
        int, Field(description="Max suggestions to return (1..200).", ge=1, le=_MAX_LIMIT)
    ] = 50,
) -> dict:
    """List operation suggestions/todos (read-only). Decisions are recorded elsewhere, never executed.

    Returns ``{items, total, data_source:'operation_suggestions', as_of, is_mock:false}``.
    No org parameter; internal ids redacted; no secret/PII.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.list_operation_suggestions(
            status=status, store_id=store_id, priority=priority, limit=limit
        )
        return _decorate(data or {}, data_source="operation_suggestions")

    return await _run("get_operation_suggestions", ctx, call)


async def generate_operation_report(
    ctx: Context,
    report_type: Annotated[
        Literal["daily", "weekly"],
        Field(description="Report type: daily | weekly."),
    ],
    store_id: _StoreArg = None,
    force: Annotated[
        bool,
        Field(
            description=(
                "When true, force a new version (version increments, history retained). "
                "Default false returns an existing report for the same period+cutoff (idempotent)."
            )
        ),
    ] = False,
) -> dict:
    """Generate a daily/weekly operation report (writes ONLY a report record, never business data).

    Report content comes exclusively from backend read-only stats/analytics. When there is no
    successful sync the report is marked STALE (data expired; no fabricated content). Returns the
    report view ``{id, report_type, status, data_cutoff, data_source, is_mock, generated_at,
    summary, content, ...}``. No org parameter.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.generate_operation_report(
            report_type, store_id=store_id, force=force
        )
        return _decorate(data or {}, data_source="operation_reports")

    return await _run("generate_operation_report", ctx, call)


async def list_operation_reports(
    ctx: Context,
    store_id: _StoreArg = None,
    report_type: Annotated[
        Literal["daily", "weekly"] | None,
        Field(description="Optional report type filter: daily | weekly."),
    ] = None,
    limit: Annotated[
        int, Field(description="Max reports to return (1..200).", ge=1, le=_MAX_LIMIT)
    ] = 20,
) -> dict:
    """List daily/weekly operation report history (read-only).

    Returns ``{reports, total, data_source:'operation_reports', as_of, is_mock}``. No org parameter;
    internal ids redacted; no secret/PII.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.list_operation_reports(
            report_type=report_type, store_id=store_id, limit=limit
        )
        reports = (data or {}).get("reports") if isinstance(data, dict) else None
        is_mock = any(bool(r.get("is_mock")) for r in (reports or []) if isinstance(r, dict))
        out = _decorate(data or {}, data_source="operation_reports", is_mock_default=is_mock)
        # 列表无单一 generated_at：以本次调用时间作为统计时间。
        out["as_of"] = _now_iso()
        return out

    return await _run("list_operation_reports", ctx, call)


#: (function, tool name, description) —— 注册到 MCP server。
TOOL_SPECS: list[tuple[Callable[..., Awaitable[dict]], str, str]] = [
    (
        analyze_store_performance,
        "analyze_store_performance",
        "Store/org performance snapshot (read-only): products/SKUs/orders/inventory/sync aggregates "
        "from backend stats API + data_source/as_of/is_mock. Optional store_id is ownership-checked "
        "server-side. No org parameter; internal ids redacted.",
    ),
    (
        analyze_product_performance,
        "analyze_product_performance",
        "Product AI analysis (read-only): backend stats aggregation + deterministic findings + LLM "
        "insight (LLM only explains; never fabricates metrics). Returns metrics/findings/ai_insight + "
        "data_source/as_of/is_mock. No org parameter.",
    ),
    (
        analyze_order_performance,
        "analyze_order_performance",
        "Order AI analysis (read-only): totals/status_distribution and amount_by_currency — amounts "
        "are per-currency and NEVER summed across currencies. Returns findings/ai_insight + "
        "data_source/as_of/is_mock. No org parameter; no buyer plaintext PII.",
    ),
    (
        analyze_inventory_risk,
        "analyze_inventory_risk",
        "Inventory risk AI analysis (read-only): low-stock thresholds (store default + SKU override; "
        "unset/missing not falsely flagged) + findings + LLM insight. Returns data_source/as_of/is_mock. "
        "No org parameter.",
    ),
    (
        get_operation_suggestions,
        "get_operation_suggestions",
        "List operation suggestions/todos (read-only) filtered by status/priority/store. Decisions are "
        "recorded elsewhere and never executed. Returns data_source/as_of/is_mock. No org parameter.",
    ),
    (
        generate_operation_report,
        "generate_operation_report",
        "Generate a daily/weekly operation report (writes ONLY a report record, never business data). "
        "Content comes from backend read-only stats/analytics; no successful sync -> STALE (not "
        "fabricated). No org parameter.",
    ),
    (
        list_operation_reports,
        "list_operation_reports",
        "List daily/weekly operation report history (read-only). Returns data_source/as_of/is_mock. "
        "No org parameter; internal ids redacted.",
    ),
]


def register_ai_tools(mcp: Any) -> None:
    """把 7 个 AI 分析 / 运营建议 / 报告工具注册到 MCPServer 实例（schema 由函数签名自动生成）。"""
    for fn, name, description in TOOL_SPECS:
        mcp.add_tool(fn, name=name, description=description)


__all__ = [
    "analyze_store_performance",
    "analyze_product_performance",
    "analyze_order_performance",
    "analyze_inventory_risk",
    "get_operation_suggestions",
    "generate_operation_report",
    "list_operation_reports",
    "register_ai_tools",
    "TOOL_SPECS",
]
