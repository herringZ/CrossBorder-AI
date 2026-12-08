"""P2.10-05 库存分析 service。

指标**全部来自** ``BusinessStatsService.low_stock_stats``（stats API 聚合）。核心口径：

- **未设阈值不误判**：无 SKU 覆盖且无店铺默认阈值 -> 无法判定（``no_threshold``），
  绝不把「没配」当成 0 阈值把所有 SKU 判为低库存；
- **None ≠ 0**：``available`` 缺失无法判定（``no_available``），不当作 0 参与判定；
- 低库存判定：``available <= 生效阈值``。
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


class InventoryAnalysisService(BaseAnalysisService):
    """库存分析。"""

    analysis_type = "inventory"

    def compute(self, store_id: int | None) -> dict[str, Any]:
        ls = self.stats.low_stock_stats(store_id)
        dq = self._data_quality(store_id)

        low = int(ls["low_stock_count"])
        evaluated = int(ls["evaluated_count"])
        no_threshold = int(ls["no_threshold_count"])
        no_available = int(ls["no_available_count"])
        samples = list(ls.get("samples", []))

        metrics: dict[str, Any] = {
            "inventory.low_stock_count": low,
            "inventory.evaluated_count": evaluated,
            "inventory.no_threshold_count": no_threshold,
            "inventory.no_available_count": no_available,
            "inventory.low_stock_ratio": _ratio(low, evaluated),
            "inventory.sample": samples,
        }

        warnings: list[str] = []
        dq_summary = dq.get("summary", {})
        if int(dq_summary.get("failed", 0) or 0) > 0:
            warnings.append(
                f"数据质量存在 {dq_summary['failed']} 项 failed 规则，库存指标可能受影响"
                "（详见 evidence.stats_snapshot.data_quality）。"
            )

        rows_present = evaluated + no_threshold + no_available
        sufficient = rows_present > 0
        data_sufficiency = DataSufficiency(
            sufficient=sufficient,
            reason=(
                "存在库存快照数据"
                if sufficient
                else "本组织（可选店铺）无任何库存快照数据"
            ),
            row_basis={
                "inventory.evaluated_count": evaluated,
                "inventory.no_threshold_count": no_threshold,
                "inventory.no_available_count": no_available,
            },
        )

        evidence = {
            "stats_endpoints": [
                f"{SOURCE_STATS_API}/inventory/low-stock",
                f"{SOURCE_STATS_API}/data-quality",
                f"{SOURCE_STATS_API}/sync",
            ],
            "stats_snapshot": {"low_stock_stats": ls, "data_quality": dq},
            "derived_metrics": {
                "inventory.low_stock_ratio": {
                    "formula": "inventory.low_stock_count / inventory.evaluated_count",
                    "inputs": {"inventory.low_stock_count": low, "inventory.evaluated_count": evaluated},
                }
            },
        }
        ai_context = {"store_id": store_id, "note": "缺失≠0；未设阈值不判定；勿新增数字"}

        return {
            "metrics": metrics,
            "warnings": warnings,
            "limitations": [],
            "evidence": evidence,
            "data_sufficiency": data_sufficiency,
            "ai_context": ai_context,
        }

    def build_findings(self, metrics: dict[str, Any]) -> list[Finding]:
        low = int(metrics["inventory.low_stock_count"])
        evaluated = int(metrics["inventory.evaluated_count"])
        no_threshold = int(metrics["inventory.no_threshold_count"])
        no_available = int(metrics["inventory.no_available_count"])
        ratio = metrics.get("inventory.low_stock_ratio")

        rows_present = evaluated + no_threshold + no_available
        if rows_present == 0:
            return [
                finding(
                    "INVENTORY_NO_DATA",
                    Severity.INFO,
                    "无库存数据",
                    "本组织（可选店铺）当前无库存快照数据，无法形成库存结论。",
                    metric_refs=["inventory.evaluated_count"],
                )
            ]

        findings: list[Finding] = []
        if no_threshold > 0:
            findings.append(
                finding(
                    "INVENTORY_NO_THRESHOLD",
                    Severity.WARNING,
                    "库存行未配置阈值",
                    f"有 {no_threshold} 条库存行未配置 SKU 覆盖与店铺默认阈值，无法判定低库存"
                    "（「没配」不等于 0 阈值）。",
                    metric_refs=["inventory.no_threshold_count"],
                    recommended_action="为相关店铺/SKU 配置低库存阈值，否则无法有效预警。",
                )
            )
        if no_available > 0:
            findings.append(
                finding(
                    "INVENTORY_NO_AVAILABLE",
                    Severity.WARNING,
                    "库存可用量缺失",
                    f"有 {no_available} 条库存行 available 缺失，未参与低库存判定（缺失≠0）。",
                    metric_refs=["inventory.no_available_count"],
                    recommended_action="核对库存同步，补齐 available 字段后再评估。",
                )
            )
        if low > 0:
            severity = Severity.CRITICAL if (ratio is not None and ratio >= 0.5) else Severity.WARNING
            findings.append(
                finding(
                    "INVENTORY_LOW_STOCK",
                    severity,
                    "存在低库存 SKU",
                    f"已评估 {evaluated} 条库存中，{low} 条低库存"
                    + (f"（低库存占比 {ratio:.2%}）" if ratio is not None else "")
                    + "（available <= 生效阈值）。",
                    metric_refs=[
                        "inventory.low_stock_count",
                        "inventory.evaluated_count",
                        "inventory.low_stock_ratio",
                    ],
                    recommended_action="对低库存 SKU 及时补货或调整阈值，避免断货。",
                )
            )
        if evaluated > 0 and low == 0:
            findings.append(
                finding(
                    "INVENTORY_HEALTHY",
                    Severity.INFO,
                    "已评估库存无低库存",
                    f"已评估 {evaluated} 条库存，未发现低库存。",
                    metric_refs=["inventory.evaluated_count", "inventory.low_stock_count"],
                )
            )
        return findings


__all__ = ["InventoryAnalysisService"]
