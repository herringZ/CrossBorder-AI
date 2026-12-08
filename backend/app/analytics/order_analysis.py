"""P2.10-04 订单分析 service。

指标**全部来自** ``BusinessStatsService.order_stats``（stats API 聚合）。核心口径：

- **金额按币种隔离**：``order.amount_by_currency`` 每币种独立，绝不跨币种相加/换算；
  缺币种订单进单独桶，不计入任何币种合计；
- **未知状态保留 UNKNOWN**：状态分布保留 UNKNOWN 桶，不丢弃、不猜测；
- **None ≠ 0**：完成率在 total=0 时为 None（不伪造 0）。
"""
from __future__ import annotations

from typing import Any

from app.analytics.base import BaseAnalysisService, finding
from app.analytics.definitions import SOURCE_STATS_API
from app.analytics.schema import DataSufficiency, Finding, Severity


def _ratio(num: int | float | None, den: int | float | None) -> float | None:
    if den is None or int(den) == 0 or num is None:
        return None
    return round(float(num) / float(den), 6)


class OrderAnalysisService(BaseAnalysisService):
    """订单分析。"""

    analysis_type = "order"

    def compute(self, store_id: int | None) -> dict[str, Any]:
        o = self.stats.order_stats(store_id)
        dq = self._data_quality(store_id)

        total = int(o["total"])
        status_distribution: dict[str, int] = dict(o["status_distribution"])
        amount_by_currency: list[dict[str, Any]] = list(o["amount_by_currency"])

        completed = int(status_distribution.get("COMPLETED", 0) or 0)
        unknown = int(status_distribution.get("UNKNOWN", 0) or 0)
        missing_currency = sum(
            int(item.get("order_count", 0) or 0)
            for item in amount_by_currency
            if item.get("currency") is None
        )
        currency_count = len(
            {item.get("currency") for item in amount_by_currency if item.get("currency") is not None}
        )

        metrics: dict[str, Any] = {
            "order.total": total,
            "order.status_distribution": status_distribution,
            "order.amount_by_currency": amount_by_currency,
            "order.completed_count": completed,
            "order.completion_rate": _ratio(completed, total),
            "order.unknown_status_count": unknown,
            "order.missing_currency_order_count": missing_currency,
            "order.currency_count": currency_count,
        }

        warnings: list[str] = []
        limitations: list[str] = [
            "金额按币种隔离汇总，未做任何跨币种相加或汇率换算；各币种金额不可直接相加。",
        ]
        dq_summary = dq.get("summary", {})
        if int(dq_summary.get("failed", 0) or 0) > 0:
            warnings.append(
                f"数据质量存在 {dq_summary['failed']} 项 failed 规则，订单指标可能受影响"
                "（详见 evidence.stats_snapshot.data_quality）。"
            )

        data_sufficiency = DataSufficiency(
            sufficient=total > 0,
            reason=("存在订单数据" if total > 0 else "本组织（可选店铺）无任何订单数据"),
            row_basis={"order.total": total},
        )

        evidence = {
            "stats_endpoints": [
                f"{SOURCE_STATS_API}/orders",
                f"{SOURCE_STATS_API}/data-quality",
                f"{SOURCE_STATS_API}/sync",
            ],
            "stats_snapshot": {"order_stats": o, "data_quality": dq},
            "derived_metrics": {
                "order.completed_count": {
                    "formula": "order.status_distribution['COMPLETED'] or 0",
                    "inputs": {"status_distribution": status_distribution},
                },
                "order.completion_rate": {
                    "formula": "order.completed_count / order.total",
                    "inputs": {"order.completed_count": completed, "order.total": total},
                },
                "order.unknown_status_count": {
                    "formula": "order.status_distribution['UNKNOWN'] or 0",
                    "inputs": {"status_distribution": status_distribution},
                },
                "order.missing_currency_order_count": {
                    "formula": "sum(order_count where currency is None)",
                    "inputs": {"amount_by_currency": amount_by_currency},
                },
                "order.currency_count": {
                    "formula": "count(distinct currency where currency is not None)",
                    "inputs": {"amount_by_currency": amount_by_currency},
                },
            },
        }
        ai_context = {"store_id": store_id, "note": "金额按币种分别陈述，勿跨币种相加，勿新增数字"}

        return {
            "metrics": metrics,
            "warnings": warnings,
            "limitations": limitations,
            "evidence": evidence,
            "data_sufficiency": data_sufficiency,
            "ai_context": ai_context,
        }

    def build_findings(self, metrics: dict[str, Any]) -> list[Finding]:
        total = int(metrics["order.total"])
        status_distribution: dict[str, int] = metrics.get("order.status_distribution", {}) or {}
        amount_by_currency: list[dict[str, Any]] = metrics.get("order.amount_by_currency", []) or []
        completed = int(metrics.get("order.completed_count", 0) or 0)
        unknown = int(metrics.get("order.unknown_status_count", 0) or 0)
        missing_currency = int(metrics.get("order.missing_currency_order_count", 0) or 0)
        currency_count = int(metrics.get("order.currency_count", 0) or 0)

        if total == 0:
            return [
                finding(
                    "ORDER_NO_DATA",
                    Severity.INFO,
                    "无订单数据",
                    "本组织（可选店铺）当前无订单数据，无法形成订单结论。",
                    metric_refs=["order.total"],
                )
            ]

        findings: list[Finding] = []
        if unknown > 0:
            findings.append(
                finding(
                    "ORDER_UNKNOWN_STATUS",
                    Severity.WARNING,
                    "存在未知状态订单",
                    f"有 {unknown} 笔订单状态未知（归入 UNKNOWN 桶，原文保留于 order_status_raw）。",
                    metric_refs=["order.unknown_status_count", "order.status_distribution"],
                    recommended_action="核对平台订单状态枚举，确认是否有新增/未识别状态需补充映射。",
                )
            )
        if missing_currency > 0:
            findings.append(
                finding(
                    "ORDER_MISSING_CURRENCY",
                    Severity.WARNING,
                    "存在缺币种订单",
                    f"有 {missing_currency} 笔订单缺少币种，未计入任何币种金额合计（金额按币种隔离，"
                    "缺币种不并入其它币种）。",
                    metric_refs=["order.missing_currency_order_count", "order.amount_by_currency"],
                    recommended_action="核对币种字段来源，补齐缺失币种后再评估金额。",
                )
            )
        if currency_count > 1:
            findings.append(
                finding(
                    "ORDER_MULTI_CURRENCY",
                    Severity.INFO,
                    "多币种订单",
                    f"订单涉及 {currency_count} 种币种；金额按币种隔离展示，未跨币种合并或换算。",
                    metric_refs=["order.currency_count", "order.amount_by_currency"],
                )
            )
        cancelled = int(status_distribution.get("CANCELLED", 0) or 0)
        if cancelled > 0:
            findings.append(
                finding(
                    "ORDER_CANCELLED_PRESENT",
                    Severity.INFO,
                    "存在已取消订单",
                    f"已取消订单 {cancelled} 笔。",
                    metric_refs=["order.status_distribution"],
                )
            )
        if completed > 0:
            rate = metrics.get("order.completion_rate")
            findings.append(
                finding(
                    "ORDER_COMPLETED",
                    Severity.INFO,
                    "已完成订单",
                    f"已完成订单 {completed} 笔"
                    + (f"（完成率 {rate:.2%}）" if rate is not None else "")
                    + "。",
                    metric_refs=["order.completed_count", "order.completion_rate", "order.total"],
                )
            )
        return findings


__all__ = ["OrderAnalysisService"]
