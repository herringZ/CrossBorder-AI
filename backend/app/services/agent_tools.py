"""P2.10-06 Agent 工具注册表（只读、schema、无 org 越权、无 secret/PII）。

设计原则（团队强制）：

- **只读工具**：所有工具仅调用后端只读 Service（``BusinessStatsService`` / ``AnalysisService`` /
  建议列表），绝不提供任何写能力、不进入 Phase 3。
- **服务端身份 + 无 org 越权**：工具参数**只允许 ``store_id``**（可空），绝无 ``organization_id``；
  工具执行前由 ``ToolRegistry`` 用 ``TenantContext`` 校验店铺归属，跨 org 店铺 -> ``ToolPermissionError``。
- **输入/输出 schema**：每个工具声明 ``input_schema`` / ``output_schema``（JSON Schema 摘要），
  用于前端展示与参数白名单校验（未知参数 -> ``ToolParamError``）。
- **无 secret/PII**：工具仅暴露聚合指标（stats/analytics 输出），无 API Key / Token / 买家明文 PII。
- **数据计算由后端**：指标全部来自 stats API；工具返回 ``data``（权威）+ 确定性 ``backend_summary``，
  LLM 仅在此之上「理解/解释/建议」。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.service import AnalysisService
from app.security.tenant import TenantContext
from app.services.business_stats import BusinessStatsService
from app.services.data_quality import evaluate_data_quality


class ToolError(Exception):
    """工具执行错误基类（安全消息）。"""

    code = "tool_error"


class ToolNotFoundError(ToolError):
    code = "tool_not_found"


class ToolParamError(ToolError):
    code = "invalid_param"


class ToolPermissionError(ToolError):
    code = "forbidden"


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _base_limitations() -> list[str]:
    return [
        "指标全部来自后端 stats API（本地镜像聚合），非实时平台直连；数据新鲜度见 data_as_of。",
        "数据来源为本地镜像（可能来自 Mock 同步）；真实平台数据核验 = NOT VERIFIED。",
        "本工具只读，不执行任何写操作，不进入 Phase 3。",
    ]


def _fmt_currency(amount: float | None) -> str:
    return "缺失" if amount is None else str(amount)


# ---------------------------------------------------------------------------
# 汇总（确定性，仅基于后端数据；用于 LLM 不可用时的兜底与权威摘要）
# ---------------------------------------------------------------------------
def _sum_overview(d: dict[str, Any]) -> str:
    p, o, inv, sync, skus = d["products"], d["orders"], d["inventory"], d["sync"], d["skus"]
    lines = [
        f"商品：总数 {p['total']}，在架 {p['active']}，软删除 {p['soft_deleted']}；SKU {skus['total']}。",
        "订单：总数 "
        + str(o["total"])
        + "；状态分布 "
        + ("，".join(f"{k}={v}" for k, v in o["status_distribution"].items()) or "无")
        + "。",
    ]
    if o["amount_by_currency"]:
        lines.append(
            "金额（按币种隔离，绝不跨币种相加）："
            + "；".join(
                f"{a['currency'] or '缺币种'} 订单 {a['order_count']} 笔、金额 {_fmt_currency(a['total_amount'])}"
                for a in o["amount_by_currency"]
            )
            + "。"
        )
    else:
        lines.append("金额：暂无订单金额数据。")
    lines.append(
        f"库存：低库存 {inv['low_stock_count']}（已评估 {inv['evaluated_count']}，"
        f"无阈值 {inv['no_threshold_count']}，库存缺失 {inv['no_available_count']}）。"
    )
    lines.append(
        f"同步：任务 {sync['total_jobs']}，失败 {sync['failure_count']}，"
        f"最近成功同步 {sync['last_success_at'] or '无'}。"
    )
    return "\n".join(lines)


def _sum_products(d: dict[str, Any]) -> str:
    return (
        f"商品：总数 {d['total']}，在架 {d['active']}，软删除 {d['soft_deleted']}；"
        "按状态 " + ("，".join(f"{k}={v}" for k, v in d["by_status"].items()) or "无") + "。"
    )


def _sum_orders(d: dict[str, Any]) -> str:
    parts = [
        "订单：总数 "
        + str(d["total"])
        + "；状态分布 "
        + ("，".join(f"{k}={v}" for k, v in d["status_distribution"].items()) or "无")
        + "。"
    ]
    if d["amount_by_currency"]:
        parts.append(
            "金额（按币种隔离，绝不跨币种相加）："
            + "；".join(
                f"{a['currency'] or '缺币种'} 订单 {a['order_count']} 笔、金额 {_fmt_currency(a['total_amount'])}"
                for a in d["amount_by_currency"]
            )
            + "。"
        )
    else:
        parts.append("金额：暂无订单金额数据。")
    return "\n".join(parts)


def _sum_inventory(d: dict[str, Any]) -> str:
    return (
        f"低库存：{d['low_stock_count']}；已评估 {d['evaluated_count']}，"
        f"无阈值 {d['no_threshold_count']}，库存缺失 {d['no_available_count']}。"
    )


def _sum_sync(d: dict[str, Any]) -> str:
    return (
        f"同步：任务 {d['total_jobs']}，失败 {d['failure_count']}，"
        f"最近成功 {d['last_success_at'] or '无'}；按状态 "
        + ("，".join(f"{k}={v}" for k, v in d["by_status"].items()) or "无")
        + "。"
    )


def _sum_data_quality(d: dict[str, Any]) -> str:
    s = d["summary"]
    lines = [
        f"数据质量：共 {s['total']} 项检查，通过 {s['passed']}，告警 {s['warnings']}，失败 {s['failed']}；"
        f"健康={'是' if s['healthy'] else '否'}。"
    ]
    failed = [c for c in d["checks"] if c["status"] == "failed"]
    if failed:
        lines.append("失败项：" + "；".join(f"{c['rule']}({c['count']})" for c in failed))
    return "\n".join(lines)


def _sum_analysis(env: dict[str, Any]) -> str:
    """分析信封的确定性摘要（指标 + 规则结论 + AI 叙述；AI 叙述仅解释）。"""
    lines: list[str] = []
    ds = env.get("data_sufficiency") or {}
    if ds.get("sufficient") is False:
        lines.append(f"数据不足（{ds.get('reason', '')}），不给出结论。")
    findings = env.get("findings") or []
    if findings:
        lines.append("规则结论：" + "；".join(f"[{f['severity']}] {f['title']}" for f in findings))
    metrics = env.get("metrics") or {}
    if metrics:
        lines.append("关键指标：" + "；".join(f"{k}={_short(v)}" for k, v in metrics.items()))
    insight = env.get("ai_insight")
    if insight and insight.get("summary"):
        lines.append("AI 解读（仅解释，不改变指标）：" + insight["summary"])
    return "\n".join(lines) if lines else "无可用结论。"


def _short(value: Any) -> str:
    if isinstance(value, (dict, list)):
        try:
            import json

            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            text = str(value)
        return text if len(text) <= 120 else text[:117] + "..."
    return str(value)


def _sum_suggestions(d: dict[str, Any]) -> str:
    items = d.get("items") or []
    if not items:
        return "当前没有待处理的运营建议。"
    lines = [f"待处理运营建议 {len(items)} 条："]
    for it in items[:20]:
        lines.append(f"- [{it['priority']}] {it['title']}（{it['status']}）")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# handler：((session, context, params, llm_client) -> ToolResult dict)
# ---------------------------------------------------------------------------
def _stats_handler(method_name: str, summarize: Callable[[dict], str], *, store_arg: bool = True):
    def handler(session: Session, context: TenantContext, params: dict, llm_client=None) -> dict:  # noqa: ANN001
        svc = BusinessStatsService(session, context)
        store_id = params.get("store_id") if store_arg else None
        if method_name == "overview":
            data = svc.overview(store_id)
            sync = data["sync"]
        elif method_name == "product_stats":
            data = svc.product_stats(store_id)
            sync = svc.sync_stats(store_id, recent_limit=1)
        elif method_name == "order_stats":
            data = svc.order_stats(store_id)
            sync = svc.sync_stats(store_id, recent_limit=1)
        elif method_name == "low_stock_stats":
            data = svc.low_stock_stats(store_id)
            sync = svc.sync_stats(store_id, recent_limit=1)
        elif method_name == "sync_stats":
            data = svc.sync_stats(store_id)
            sync = data
        else:  # pragma: no cover - 防御
            raise ToolError(f"未知 stats 方法：{method_name}")
        warnings: list[str] = []
        failure = int(sync.get("failure_count", 0) or 0)
        if failure > 0:
            warnings.append(f"存在 {failure} 个失败的同步任务，数据可能不完整。")
        return {
            "data": data,
            "data_as_of": _parse_iso(sync.get("last_success_at")),
            "is_mock": False,
            "warnings": warnings,
            "limitations": _base_limitations(),
            "source": "stats_api",
            "backend_summary": summarize(data),
        }

    return handler


def _data_quality_handler(session: Session, context: TenantContext, params: dict, llm_client=None) -> dict:  # noqa: ANN001
    store_id = params.get("store_id")
    data = evaluate_data_quality(session, context.organization_id, store_id)
    svc = BusinessStatsService(session, context)
    sync = svc.sync_stats(store_id, recent_limit=1)
    return {
        "data": data,
        "data_as_of": _parse_iso(sync.get("last_success_at")),
        "is_mock": False,
        "warnings": [],
        "limitations": _base_limitations(),
        "source": "stats_api",
        "backend_summary": _sum_data_quality(data),
    }


def _analysis_handler(analysis_type: str):
    def handler(session: Session, context: TenantContext, params: dict, llm_client=None) -> dict:  # noqa: ANN001
        svc = AnalysisService(session, context, llm_client=llm_client)
        env = svc.analyze(analysis_type, params.get("store_id"))
        return {
            "data": env,
            "data_as_of": _parse_iso(env.get("data_as_of")),
            "is_mock": bool(env.get("is_mock")),
            "warnings": list(env.get("warnings") or []),
            "limitations": list(env.get("limitations") or []),
            "source": env.get("data_source", "stats_api"),
            "backend_summary": _sum_analysis(env),
        }

    return handler


def _suggestions_handler(session: Session, context: TenantContext, params: dict, llm_client=None) -> dict:  # noqa: ANN001
    # 延迟导入避免循环依赖
    from app.services.operation_suggestions import OperationSuggestionsService

    svc = OperationSuggestionsService(session, context)
    items = svc.list(status="pending", store_id=params.get("store_id"))
    data = {"items": items, "total": len(items)}
    return {
        "data": data,
        "data_as_of": None,
        "is_mock": False,
        "warnings": [],
        "limitations": ["建议列表来自运营建议服务（只读）；决策仅记录，不执行任何业务写。"],
        "source": "operation_suggestions",
        "backend_summary": _sum_suggestions(data),
    }


_STORE_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "store_id": {
            "type": ["integer", "null"],
            "description": "可选店铺 ID（须属当前组织；跨 org 将被拒绝）。缺省=全组织聚合。",
        }
    },
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ToolSpec:
    """只读工具声明。"""

    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    handler: Callable[..., dict]
    summarize: Callable[[dict], str]
    read_only: bool = True
    requires_store: bool = True
    category: str = "stats"


def _output_schema(source: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "data": {"type": "object", "description": f"权威聚合数据（来源 {source}）"},
            "data_source": {"type": "string"},
            "data_as_of": {"type": ["string", "null"], "description": "数据截止（最近成功同步时间，UTC）"},
            "is_mock": {"type": "boolean"},
            "warnings": {"type": "array", "items": {"type": "string"}},
            "limitations": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["data", "data_source"],
    }


_STATS_OUT = _output_schema("stats_api")
_ANALYSIS_OUT = _output_schema("stats_api")


def _build_registry() -> dict[str, ToolSpec]:
    specs = [
        ToolSpec(
            "stats.overview", "组织/店铺运营总览（商品/SKU/订单/库存/同步 聚合）",
            _STORE_INPUT_SCHEMA, _STATS_OUT,
            _stats_handler("overview", _sum_overview), _sum_overview,
        ),
        ToolSpec(
            "stats.products", "商品统计（总数/在架/软删/按状态/SKU）",
            _STORE_INPUT_SCHEMA, _STATS_OUT,
            _stats_handler("product_stats", _sum_products), _sum_products,
        ),
        ToolSpec(
            "stats.orders", "订单统计（总数/状态分布/金额按币种隔离）",
            _STORE_INPUT_SCHEMA, _STATS_OUT,
            _stats_handler("order_stats", _sum_orders), _sum_orders,
        ),
        ToolSpec(
            "stats.inventory", "库存低库存统计（阈值判定；未设阈值/缺失不误判）",
            _STORE_INPUT_SCHEMA, _STATS_OUT,
            _stats_handler("low_stock_stats", _sum_inventory), _sum_inventory,
        ),
        ToolSpec(
            "stats.sync", "同步任务统计（按状态/失败数/最近成功/最近任务）",
            _STORE_INPUT_SCHEMA, _STATS_OUT,
            _stats_handler("sync_stats", _sum_sync), _sum_sync,
        ),
        ToolSpec(
            "stats.data_quality", "数据质量体检（唯一键/孤儿/负库存/必填/软删观测）",
            _STORE_INPUT_SCHEMA, _STATS_OUT,
            _data_quality_handler, _sum_data_quality,
        ),
        ToolSpec(
            "analysis.product", "商品 AI 分析（后端 stats 聚合 + 规则结论 + LLM 解释）",
            _STORE_INPUT_SCHEMA, _ANALYSIS_OUT,
            _analysis_handler("product"), _sum_analysis, category="analysis",
        ),
        ToolSpec(
            "analysis.order", "订单 AI 分析（金额按币种隔离；规则结论 + LLM 解释）",
            _STORE_INPUT_SCHEMA, _ANALYSIS_OUT,
            _analysis_handler("order"), _sum_analysis, category="analysis",
        ),
        ToolSpec(
            "analysis.inventory", "库存 AI 分析（低库存阈值判定；规则结论 + LLM 解释）",
            _STORE_INPUT_SCHEMA, _ANALYSIS_OUT,
            _analysis_handler("inventory"), _sum_analysis, category="analysis",
        ),
        ToolSpec(
            "operation.suggestions", "待处理运营建议/待办列表（只读；决策仅记录不执行）",
            _STORE_INPUT_SCHEMA, _output_schema("operation_suggestions"),
            _suggestions_handler, _sum_suggestions, category="operation",
        ),
    ]
    return {spec.name: spec for spec in specs}


TOOL_REGISTRY: dict[str, ToolSpec] = _build_registry()


def list_tools() -> list[dict[str, Any]]:
    """工具清单（安全视图：名称/描述/schema/只读标记；无 secret/PII）。"""
    return [
        {
            "name": s.name,
            "description": s.description,
            "category": s.category,
            "read_only": s.read_only,
            "requires_store": s.requires_store,
            "input_schema": s.input_schema,
            "output_schema": s.output_schema,
        }
        for s in TOOL_REGISTRY.values()
    ]


def get_tool(name: str) -> ToolSpec:
    spec = TOOL_REGISTRY.get(name)
    if spec is None:
        raise ToolNotFoundError(f"未知工具：{name}")
    return spec


def validate_store(session: Session, context: TenantContext, store_id: int | None) -> int | None:
    """校验店铺归属当前租户；跨 org/不存在 -> ``ToolPermissionError``（不泄露存在性）。"""
    if store_id is None:
        return None
    from app.models.store import Store

    store = session.execute(
        select(Store.id).where(
            Store.id == int(store_id),
            Store.organization_id == int(context.organization_id),
        )
    ).scalar_one_or_none()
    if store is None:
        raise ToolPermissionError("店铺不存在或不属于当前组织")
    return int(store_id)


def execute_tool(
    name: str,
    session: Session,
    context: TenantContext,
    params: dict[str, Any] | None = None,
    *,
    llm_client: Any | None = None,
) -> dict[str, Any]:
    """执行只读工具（含参数白名单 + 店铺归属校验）。"""
    spec = get_tool(name)
    params = dict(params or {})
    # 参数白名单：只允许 schema 声明的键（绝无 organization_id 等越权参数）。
    allowed = set((spec.input_schema.get("properties") or {}).keys())
    unknown = set(params) - allowed
    if unknown:
        raise ToolParamError(f"非法参数：{sorted(unknown)}")
    if spec.requires_store:
        params["store_id"] = validate_store(session, context, params.get("store_id"))
    return spec.handler(session, context, params, llm_client)


__all__ = [
    "ToolError",
    "ToolNotFoundError",
    "ToolParamError",
    "ToolPermissionError",
    "ToolSpec",
    "TOOL_REGISTRY",
    "list_tools",
    "get_tool",
    "validate_store",
    "execute_tool",
]
