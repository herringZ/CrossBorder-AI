"""P2.10-02/03/04/05 业务指标与分析层（只读、指标来自后端、LLM 只解释/建议）。

模块结构：

- ``definitions``：指标口径（**唯一权威来源**；金额按币种隔离、None≠0、未知状态保留 UNKNOWN）。
- ``schema``：统一分析结构（AnalysisEnvelope / Finding / AIInsight / DataSufficiency）。
- ``insight``：LLM 洞察构建 + 防编造护栏（叙述与指标严格隔离）。
- ``base``：分析基类（数据充足度、LLM 门控、证据与可追溯）。
- ``product_analysis`` / ``order_analysis`` / ``inventory_analysis``：三类分析 service。
- ``service``：``AnalysisService`` 统一入口。

强制约束（团队 P2.10）：

- 数据计算由后端 stats API（``BusinessStatsService``）负责，先聚合再交 LLM，不塞全表；
- LLM 只「理解/解释/建议」，**绝不编造指标**（指标永远来自后端；叙述与指标结构隔离）；
- 只读：不写库、不进入 Phase 3；
- 凭证/真实模型缺：AI 降级为仅返回后端指标与规则结论并标注 NOT VERIFIED。
"""
from __future__ import annotations

from app.analytics.base import BaseAnalysisService, finding, now_utc
from app.analytics.definitions import (
    ANALYSIS_TYPES,
    ANALYSIS_VERSION,
    METRIC_DEFINITIONS,
    SOURCE_STATS_API,
    metric_definition,
    metric_provenance,
)
from app.analytics.inventory_analysis import InventoryAnalysisService
from app.analytics.order_analysis import OrderAnalysisService
from app.analytics.product_analysis import ProductAnalysisService
from app.analytics.schema import (
    AIInsight,
    AIInsightPayload,
    AnalysisEnvelope,
    DataSufficiency,
    Finding,
    Severity,
)
from app.analytics.service import AnalysisService

__all__ = [
    # service / facade
    "AnalysisService",
    "BaseAnalysisService",
    "ProductAnalysisService",
    "OrderAnalysisService",
    "InventoryAnalysisService",
    # schema
    "AnalysisEnvelope",
    "Finding",
    "Severity",
    "AIInsight",
    "AIInsightPayload",
    "DataSufficiency",
    # definitions
    "ANALYSIS_TYPES",
    "ANALYSIS_VERSION",
    "SOURCE_STATS_API",
    "METRIC_DEFINITIONS",
    "metric_definition",
    "metric_provenance",
    # helpers
    "finding",
    "now_utc",
]
