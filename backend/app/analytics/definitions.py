"""P2.10-02 业务指标口径定义（商品 / 订单 / 库存 / 数据质量）。

本模块是「指标口径」的**唯一权威来源**：所有分析 service 产出的 ``metrics`` 都必须以
``metric_id``（点分命名）对应此处的定义，从而保证「指标与 stats API 一致、可追溯」。

核心口径（强制）：

- **金额按币种隔离**：订单金额只按 ``currency`` 分桶汇总，**绝不跨币种相加/换算**；
  缺币种的订单归入单独桶，不并入任何币种合计。见 ``order.amount_by_currency``。
- **None ≠ 0**：缺失值保持 ``None``（如 ``available`` 缺失、比率分母为 0 时的比率），
  绝不用 0 顶替；缺失与「真的为 0」必须可区分。
- **未知状态保留 UNKNOWN**：订单/商品未知状态统一归入 ``UNKNOWN`` 桶，不丢弃、不猜测。
- **只读**：本层不做任何写操作，不进入 Phase 3。

每个指标定义包含：
    name         中文名
    definition   口径说明（含边界）
    unit         单位
    source       数据来源（stats API 端点 + service 方法；派生指标标注公式）
    null_policy  缺失值处理口径
    currency_policy  币种处理口径（默认不涉及）
    kind         base（直接来自 stats API）| derived（由 base 确定性派生）
"""
from __future__ import annotations

from typing import Any

#: stats API 前缀（指标唯一数据来源）。
SOURCE_STATS_API = "/api/v1/stats"

#: 分析结构版本（结构升级时递增，供下游缓存/契约对齐）。
ANALYSIS_VERSION = "1.0"

#: 分析类型取值。
ANALYSIS_TYPES = ("product", "order", "inventory")


def _def(
    metric_id: str,
    name: str,
    definition: str,
    *,
    unit: str = "count",
    source: str,
    kind: str = "base",
    null_policy: str = "缺失保持 None，不当作 0",
    currency_policy: str = "不涉及",
    formula: str | None = None,
) -> dict[str, Any]:
    return {
        "metric_id": metric_id,
        "name": name,
        "definition": definition,
        "unit": unit,
        "source": source,
        "kind": kind,
        "null_policy": null_policy,
        "currency_policy": currency_policy,
        "formula": formula,
    }


METRIC_DEFINITIONS: dict[str, dict[str, Any]] = {
    # ------------------------- 商品 -------------------------
    "product.total": _def(
        "product.total", "商品总数",
        "本组织（可选店铺）当前本地镜像中的商品行总数（含软删除）。",
        source=f"{SOURCE_STATS_API}/products#total",
    ),
    "product.active": _def(
        "product.active", "在架商品数",
        "未软删除（is_deleted=False）的商品数。",
        source=f"{SOURCE_STATS_API}/products#active",
    ),
    "product.soft_deleted": _def(
        "product.soft_deleted", "软删除商品数",
        "is_deleted=True 的商品数（保留可复活，非物理删除）。",
        source=f"{SOURCE_STATS_API}/products#soft_deleted",
    ),
    "product.by_status": _def(
        "product.by_status", "商品状态分布",
        "按归一化 item_status 分组的商品数；未知/缺失状态归入 UNKNOWN，不丢弃。",
        unit="map",
        source=f"{SOURCE_STATS_API}/products#by_status",
        null_policy="缺失状态归入 UNKNOWN 桶，不当作正常状态",
    ),
    "product.active_rate": _def(
        "product.active_rate", "在架率",
        "active / total；total=0 时返回 None（避免除零，0 不等于未知）。",
        unit="ratio",
        source="derived",
        kind="derived",
        null_policy="total=0 -> None",
        formula="product.active / product.total",
    ),
    "product.soft_deleted_rate": _def(
        "product.soft_deleted_rate", "软删除率",
        "soft_deleted / total；total=0 时返回 None。",
        unit="ratio",
        source="derived",
        kind="derived",
        null_policy="total=0 -> None",
        formula="product.soft_deleted / product.total",
    ),
    "sku.total": _def(
        "sku.total", "SKU 总数",
        "本组织（可选店铺）本地镜像中的 SKU/型号行总数。",
        source=f"{SOURCE_STATS_API}/products#（sku_stats）",
    ),
    # ------------------------- 订单 -------------------------
    "order.total": _def(
        "order.total", "订单总数",
        "本组织（可选店铺）本地镜像中的订单行总数。",
        source=f"{SOURCE_STATS_API}/orders#total",
    ),
    "order.status_distribution": _def(
        "order.status_distribution", "订单状态分布",
        "按归一化 order_status 分组的订单数；未知状态归入 UNKNOWN（原文保留在 order_status_raw）。",
        unit="map",
        source=f"{SOURCE_STATS_API}/orders#status_distribution",
        null_policy="缺失状态为 None 桶，未知为 UNKNOWN 桶（二者不混同）",
    ),
    "order.amount_by_currency": _def(
        "order.amount_by_currency", "订单金额（按币种）",
        "按 currency 分组的订单数与金额合计；**每币种独立**，绝不跨币种相加或换算；"
        "缺币种订单单独成桶（currency=None），不并入任何币种。",
        unit="list[{currency, order_count, total_amount}]",
        source=f"{SOURCE_STATS_API}/orders#amount_by_currency",
        null_policy="缺币种 -> currency=None 桶；金额缺失不当作 0 参与其它币种",
        currency_policy="按币种隔离，禁止跨币种合并",
    ),
    "order.completed_count": _def(
        "order.completed_count", "已完成订单数",
        "status_distribution['COMPLETED'] 的值（缺失为 0，但仅表示无该状态订单）。",
        source=f"{SOURCE_STATS_API}/orders#status_distribution",
        kind="derived",
        formula="order.status_distribution['COMPLETED'] or 0",
    ),
    "order.completion_rate": _def(
        "order.completion_rate", "完成率",
        "已完成订单数 / 订单总数；total=0 时返回 None。",
        unit="ratio",
        source="derived",
        kind="derived",
        null_policy="total=0 -> None",
        formula="order.completed_count / order.total",
    ),
    "order.unknown_status_count": _def(
        "order.unknown_status_count", "未知状态订单数",
        "status_distribution['UNKNOWN'] 的值；未知状态保留计数，不丢数据。",
        source=f"{SOURCE_STATS_API}/orders#status_distribution",
        kind="derived",
        formula="order.status_distribution['UNKNOWN'] or 0",
    ),
    "order.missing_currency_order_count": _def(
        "order.missing_currency_order_count", "缺币种订单数",
        "amount_by_currency 中 currency=None 桶的 order_count；这些订单金额不并入任何币种。",
        source=f"{SOURCE_STATS_API}/orders#amount_by_currency",
        kind="derived",
        currency_policy="缺币种单独桶，禁止并入其它币种",
        formula="amount_by_currency[currency is None].order_count or 0",
    ),
    "order.currency_count": _def(
        "order.currency_count", "币种数量",
        "amount_by_currency 中出现的不同币种数（不含 None 桶）。",
        source=f"{SOURCE_STATS_API}/orders#amount_by_currency",
        kind="derived",
        formula="count(distinct currency where currency is not None)",
    ),
    # ------------------------- 库存 -------------------------
    "inventory.low_stock_count": _def(
        "inventory.low_stock_count", "低库存 SKU 数",
        "已评估且 available <= 生效阈值（店铺默认或 SKU 覆盖）的库存行数。",
        source=f"{SOURCE_STATS_API}/inventory/low-stock#low_stock_count",
    ),
    "inventory.evaluated_count": _def(
        "inventory.evaluated_count", "已评估库存行数",
        "具备生效阈值且 available 非空的库存行数（可判定低库存的样本数）。",
        source=f"{SOURCE_STATS_API}/inventory/low-stock#evaluated_count",
    ),
    "inventory.no_threshold_count": _def(
        "inventory.no_threshold_count", "无阈值库存行数",
        "未配置 SKU 覆盖且无店铺默认阈值、无法判定的库存行数（‘没配’不等于 0 阈值）。",
        source=f"{SOURCE_STATS_API}/inventory/low-stock#no_threshold_count",
    ),
    "inventory.no_available_count": _def(
        "inventory.no_available_count", "库存缺失行数",
        "available 为空的库存行数（缺失≠0，不参与低库存判定）。",
        source=f"{SOURCE_STATS_API}/inventory/low-stock#no_available_count",
    ),
    "inventory.low_stock_ratio": _def(
        "inventory.low_stock_ratio", "低库存占比",
        "low_stock_count / evaluated_count；evaluated_count=0 时返回 None。",
        unit="ratio",
        source="derived",
        kind="derived",
        null_policy="evaluated_count=0 -> None",
        formula="inventory.low_stock_count / inventory.evaluated_count",
    ),
    "inventory.sample": _def(
        "inventory.sample", "低库存样本",
        "低库存库存行样本（最多 20 条，供人工复核，非全量）。",
        unit="list",
        source=f"{SOURCE_STATS_API}/inventory/low-stock#samples",
    ),
    # ------------------------- 数据质量 / 新鲜度 -------------------------
    "data_quality.summary": _def(
        "data_quality.summary", "数据质量摘要",
        "数据质量规则体检汇总（passed/warnings/failed/healthy）。",
        unit="map",
        source=f"{SOURCE_STATS_API}/data-quality#summary",
    ),
    "sync.last_success_at": _def(
        "sync.last_success_at", "最近成功同步时间",
        "最近一次 SUCCESS/PARTIAL_SUCCESS 同步完成时间；无记录为 None（新鲜度未知）。",
        unit="iso8601",
        source=f"{SOURCE_STATS_API}/sync#last_success_at",
        null_policy="无成功同步记录 -> None（不伪造时间）",
    ),
    "sync.failure_count": _def(
        "sync.failure_count", "同步失败任务数",
        "状态为 FAILED 的同步任务数。",
        source=f"{SOURCE_STATS_API}/sync#failure_count",
    ),
}


def metric_definition(metric_id: str) -> dict[str, Any] | None:
    """返回单个指标定义（不存在返回 None）。"""
    return METRIC_DEFINITIONS.get(metric_id)


def metric_provenance(metric_ids: list[str]) -> dict[str, dict[str, Any]]:
    """按给定 metric_id 列表返回口径子集（用于 evidence.metric_provenance 可追溯）。"""
    out: dict[str, dict[str, Any]] = {}
    for mid in metric_ids:
        definition = METRIC_DEFINITIONS.get(mid)
        if definition is not None:
            out[mid] = definition
    return out


__all__ = [
    "SOURCE_STATS_API",
    "ANALYSIS_VERSION",
    "ANALYSIS_TYPES",
    "METRIC_DEFINITIONS",
    "metric_definition",
    "metric_provenance",
]
