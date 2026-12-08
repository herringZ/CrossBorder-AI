"""P2.10-02 统一分析结构（Pydantic v2）。

统一分析信封 ``AnalysisEnvelope`` 的关键字段（团队强制结构）：

- ``analysis_type``   分析类型：product / order / inventory
- ``org_scope``       org 作用域（服务端解析，不自客户端信任）
- ``store_id``        可选店铺（须属本 org）
- ``time_range``      统计时间口径（本地镜像为快照，非日期区间过滤）
- ``generated_at``    生成时间（UTC）
- ``data_as_of``      数据新鲜度（最近成功同步时间；未知为 None）
- ``data_source``     指标来源（固定 stats_api；LLM 不产生指标）
- ``is_mock``         是否使用 Mock/离线 AI（真实模型联调=NOT VERIFIED 时必为 True）
- ``metrics``         **全部来自后端 stats API** 的指标（点分 metric_id -> 值）
- ``findings``        后端确定性规则结论（可追溯 metric_refs）
- ``warnings``        非阻断告警（字符串）
- ``evidence``        证据（stats 快照 + 口径 + 派生公式），保证可追溯
- ``limitations``     限制与未验证声明
- ``ai_insight``      LLM 仅「理解/解释/建议」的叙述（**与 metrics 结构隔离，绝不并入指标**）
- ``data_sufficiency`` 数据充足度（不足时不下结论、不编造）
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Severity(str, Enum):
    """结论/告警严重度。"""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Finding(BaseModel):
    """后端确定性规则结论（非 LLM 生成；每项可追溯到指标）。"""

    model_config = ConfigDict(extra="forbid")

    code: str
    severity: Severity
    title: str
    detail: str
    metric_refs: list[str] = Field(default_factory=list)
    recommended_action: str | None = None


class AIInsightPayload(BaseModel):
    """LLM 结构化输出契约（只允许叙述字段，**不接受任何指标字段**）。"""

    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    key_observations: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class AIInsight(BaseModel):
    """LLM 洞察（叙述）。与 ``metrics`` 严格隔离，不参与任何数值计算。"""

    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    provider_type: str
    is_mock: bool
    summary: str = ""
    key_observations: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    # 叙述中出现的、无法在给定指标中核对的数字 -> 判为「未验证/疑似编造」
    verified: bool = False
    guard: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
    request_id: str | None = None
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DataSufficiency(BaseModel):
    """数据充足度判定：不足时禁止 LLM 下结论。"""

    model_config = ConfigDict(extra="forbid")

    sufficient: bool
    reason: str
    row_basis: dict[str, Any] = Field(default_factory=dict)


class AnalysisEnvelope(BaseModel):
    """统一分析信封（序列化为 JSON 友好 dict）。"""

    model_config = ConfigDict(extra="forbid")

    analysis_type: str
    analysis_version: str
    org: dict[str, Any] = Field(default_factory=dict)
    store: dict[str, Any] = Field(default_factory=dict)
    org_scope: str = "self"
    organization_id: int | None = None
    store_id: int | None = None
    time_range: dict[str, Any] = Field(default_factory=dict)
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    data_as_of: datetime | None = None
    data_source: str
    is_mock: bool = False
    metrics: dict[str, Any] = Field(default_factory=dict)
    findings: list[Finding] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    ai_insight: AIInsight | None = None
    data_sufficiency: DataSufficiency


__all__ = [
    "Severity",
    "Finding",
    "AIInsightPayload",
    "AIInsight",
    "DataSufficiency",
    "AnalysisEnvelope",
]
