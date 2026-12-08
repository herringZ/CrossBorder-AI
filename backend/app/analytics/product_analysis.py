"""P2.10-03 商品分析 service。

指标**全部来自** ``BusinessStatsService.product_stats`` / ``sku_stats``（stats API 聚合），
外加数据质量与同步新鲜度证据。LLM 只解释/建议，不产生指标；数据不足时不下结论。
"""
from __future__ import annotations

from typing import Any

from app.analytics.base import BaseAnalysisService, finding
from app.analytics.definitions import SOURCE_STATS_API
from app.analytics.schema import DataSufficiency, Finding, Severity


def _ratio(num: int | float | None, den: int | float | None) -> float | None:
    if den is None or int(den) == 0:
        return None
    if num is None:
        return None
    return round(float(num) / float(den), 6)


class ProductAnalysisService(BaseAnalysisService):
    """商品分析。"""

    analysis_type = "product"

    def compute(self, store_id: int | None) -> dict[str, Any]:
        p = self.stats.product_stats(store_id)
        s = self.stats.sku_stats(store_id)
        dq = self._data_quality(store_id)

        total = int(p["total"])
        active = int(p["active"])
        soft_deleted = int(p["soft_deleted"])
        sku_total = int(s["total"])

        metrics: dict[str, Any] = {
            "product.total": total,
            "product.active": active,
            "product.soft_deleted": soft_deleted,
            "product.by_status": dict(p["by_status"]),
            "product.active_rate": _ratio(active, total),
            "product.soft_deleted_rate": _ratio(soft_deleted, total),
            "sku.total": sku_total,
        }

        warnings: list[str] = []
        limitations: list[str] = []
        dq_summary = dq.get("summary", {})
        if int(dq_summary.get("failed", 0) or 0) > 0:
            warnings.append(
                f"数据质量存在 {dq_summary['failed']} 项 failed 规则，商品指标可能受影响"
                "（详见 evidence.stats_snapshot.data_quality）。"
            )

        sufficient = (total > 0) or (sku_total > 0)
        data_sufficiency = DataSufficiency(
            sufficient=sufficient,
            reason=(
                "存在商品/SKU 数据"
                if sufficient
                else "本组织（可选店铺）无任何商品与 SKU 数据"
            ),
            row_basis={"product.total": total, "sku.total": sku_total},
        )

        evidence = {
            "stats_endpoints": [
                f"{SOURCE_STATS_API}/products",
                f"{SOURCE_STATS_API}/data-quality",
                f"{SOURCE_STATS_API}/sync",
            ],
            "stats_snapshot": {
                "product_stats": p,
                "sku_stats": s,
                "data_quality": dq,
            },
            "derived_metrics": {
                "product.active_rate": {
                    "formula": "product.active / product.total",
                    "inputs": {"product.active": active, "product.total": total},
                },
                "product.soft_deleted_rate": {
                    "formula": "product.soft_deleted / product.total",
                    "inputs": {"product.soft_deleted": soft_deleted, "product.total": total},
                },
            },
        }
        ai_context = {"store_id": store_id, "note": "仅含后端聚合指标，勿新增数字"}

        return {
            "metrics": metrics,
            "warnings": warnings,
            "limitations": limitations,
            "evidence": evidence,
            "data_sufficiency": data_sufficiency,
            "ai_context": ai_context,
        }

    def build_findings(self, metrics: dict[str, Any]) -> list[Finding]:
        total = int(metrics["product.total"])
        active = int(metrics["product.active"])
        soft_deleted = int(metrics["product.soft_deleted"])
        by_status: dict[str, int] = metrics.get("product.by_status", {}) or {}
        sku_total = int(metrics["sku.total"])

        if total == 0 and sku_total == 0:
            return [
                finding(
                    "PRODUCT_NO_DATA",
                    Severity.INFO,
                    "无商品数据",
                    "本组织（可选店铺）当前无商品/SKU 数据，无法形成商品结论。",
                    metric_refs=["product.total", "sku.total"],
                )
            ]

        findings: list[Finding] = []
        if soft_deleted > 0:
            rate = metrics.get("product.soft_deleted_rate")
            severity = Severity.WARNING if (rate is not None and rate >= 0.2) else Severity.INFO
            findings.append(
                finding(
                    "PRODUCT_SOFT_DELETED",
                    severity,
                    "存在软删除商品",
                    f"软删除商品 {soft_deleted} 个"
                    + (f"（软删除率 {rate:.2%}）" if rate is not None else "")
                    + "，行数据保留可复活，非物理删除。",
                    metric_refs=["product.soft_deleted", "product.soft_deleted_rate", "product.total"],
                    recommended_action="核对平台是否已删除/下架该批商品，确认是否需要恢复或清理。",
                )
            )
        unknown = int(by_status.get("UNKNOWN", 0) or 0)
        if unknown > 0:
            findings.append(
                finding(
                    "PRODUCT_UNKNOWN_STATUS",
                    Severity.WARNING,
                    "存在未知状态商品",
                    f"有 {unknown} 个商品状态未知（归入 UNKNOWN 桶，未丢弃、未猜测）。",
                    metric_refs=["product.by_status"],
                    recommended_action="检查同步映射，确认是否有平台新增/未识别的商品状态。",
                )
            )
        banned = int(by_status.get("BANNED", 0) or 0)
        if banned > 0:
            findings.append(
                finding(
                    "PRODUCT_BANNED_PRESENT",
                    Severity.WARNING,
                    "存在被禁/封禁商品",
                    f"有 {banned} 个商品处于 BANNED（被禁/封禁）状态，可能影响销售。",
                    metric_refs=["product.by_status"],
                    recommended_action="排查违规原因并整改，或按平台要求处理该类商品。",
                )
            )
        if total > 0 and active == 0:
            findings.append(
                finding(
                    "PRODUCT_NONE_ACTIVE",
                    Severity.WARNING,
                    "无在架商品",
                    f"商品总数 {total}，但在架数为 0，全部为软删除或不可售状态。",
                    metric_refs=["product.active", "product.total"],
                    recommended_action="确认是否误删/下架，必要时恢复或重新上架。",
                )
            )
        return findings


__all__ = ["ProductAnalysisService"]
