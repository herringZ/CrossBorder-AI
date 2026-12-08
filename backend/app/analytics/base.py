"""P2.10-02/03/04/05 分析服务基类（统一结构 + 数据充足度 + LLM 门控 + 可追溯证据）。

流程（所有子类共用）：

1. 子类 ``compute(store_id)``：**只调用后端 stats API（BusinessStatsService）聚合出指标**，
   绝不塞全表；返回 metrics / stats 快照 / 告警 / 限制 / 数据充足度 / AI 上下文。
2. 子类 ``build_findings(metrics)``：确定性规则结论（非 LLM），可追溯 ``metric_refs``。
3. 基类：数据充足时才尝试 LLM 洞察（叙述，永不改指标）；不足则不下结论。
4. 基类 ``_assemble`` 组装统一信封并附带指标口径证据（metric_provenance）。

强制约束：指标只来自后端；LLM 只解释/建议；只读；缺失≠0；币种隔离；未知状态保留 UNKNOWN。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.ai.registry import get_provider_registry, get_usage_ledger
from app.analytics.definitions import ANALYSIS_VERSION, SOURCE_STATS_API, metric_provenance
from app.analytics.insight import build_ai_insight
from app.analytics.schema import (
    AIInsight,
    AnalysisEnvelope,
    DataSufficiency,
    Finding,
    Severity,
)
from app.security.tenant import TenantContext
from app.services.business_stats import BusinessStatsService
from app.services.data_quality import evaluate_data_quality


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class BaseAnalysisService(ABC):
    """分析服务基类。"""

    analysis_type: str = "base"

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
        self._clock = clock or now_utc

    # --- 便捷访问 ---
    @property
    def stats(self) -> BusinessStatsService:
        return BusinessStatsService(self.session, self.context)

    def _now(self) -> datetime:
        value = self._clock()
        if isinstance(value, datetime):
            return value
        return now_utc()

    # --- 子类实现 ---
    @abstractmethod
    def compute(self, store_id: int | None) -> dict[str, Any]:
        """聚合指标与证据（**只能用 stats API**）。"""

    @abstractmethod
    def build_findings(self, metrics: dict[str, Any]) -> list[Finding]:
        """确定性规则结论。"""

    # --- 公共采集 ---
    def _freshness(self, store_id: int | None) -> dict[str, Any]:
        """数据新鲜度（来自 stats API /sync）：last_success_at + 失败任务数。"""
        sync = self.stats.sync_stats(store_id, recent_limit=1)
        return {
            "last_success_at": sync.get("last_success_at"),
            "failure_count": int(sync.get("failure_count", 0) or 0),
            "total_jobs": int(sync.get("total_jobs", 0) or 0),
        }

    def _data_quality(self, store_id: int | None) -> dict[str, Any]:
        return evaluate_data_quality(self.session, self.context.organization_id, store_id)

    def _base_limitations(self, data_as_of: datetime | None) -> list[str]:
        limitations = [
            "指标全部来自后端 stats API（本地镜像聚合），非实时平台直连；数据新鲜度见 data_as_of。",
            "数据来源为本地镜像（可能来自 Mock 同步）；真实平台数据核验 = NOT VERIFIED。",
            "本分析只读，不执行任何写操作，不进入 Phase 3。",
        ]
        if data_as_of is None:
            limitations.append("无成功同步记录，数据新鲜度未知（data_as_of=None），请以实际同步状态为准。")
        return limitations

    # --- LLM 客户端解析 ---
    def _resolve_client(self) -> tuple[LLMClient | None, list[str]]:
        warnings: list[str] = []
        if self._llm_client is not None:
            return self._llm_client, warnings
        try:
            registry = get_provider_registry()
            provider = registry.get()
        except Exception as exc:  # noqa: BLE001 - 任何不可用都降级
            code = getattr(exc, "code", "unavailable")
            warnings.append(
                f"AI 不可用（{code}；llm_enabled=false 或无可用 provider）；"
                "本次仅返回后端指标与规则结论，未使用 LLM 叙述。"
            )
            return None, warnings
        return (
            LLMClient(
                provider,
                usage_ledger=get_usage_ledger(),
                organization_id=self.context.organization_id,
                # P2.10-11：按组织累计成本上限（超额即拒绝 LLM 调用，防成本失控）。
                max_cost_usd_per_org=self._org_cost_cap(),
            ),
            warnings,
        )

    @staticmethod
    def _org_cost_cap() -> float | None:
        from app.core.config import get_settings

        cap = getattr(get_settings(), "llm_max_cost_usd_per_org", None)
        return float(cap) if cap is not None else None

    # --- 组装 ---
    def _assemble(
        self,
        *,
        store_id: int | None,
        metrics: dict[str, Any],
        findings: list[Finding],
        warnings: list[str],
        limitations: list[str],
        evidence: dict[str, Any],
        data_as_of: datetime | None,
        data_sufficiency: DataSufficiency,
        ai_insight: AIInsight | None,
    ) -> dict[str, Any]:
        # 自动为**每个**指标补充口径证据，确保可追溯（缺定义会在测试中暴露）。
        evidence = dict(evidence)
        evidence.setdefault("source", SOURCE_STATS_API)
        evidence["metric_provenance"] = metric_provenance(list(metrics.keys()))
        envelope = AnalysisEnvelope(
            analysis_type=self.analysis_type,
            analysis_version=ANALYSIS_VERSION,
            org={"scope": "self", "organization_id": self.context.organization_id},
            store={"store_id": int(store_id) if store_id is not None else None},
            org_scope="self",
            organization_id=self.context.organization_id,
            store_id=int(store_id) if store_id is not None else None,
            time_range={
                "kind": "snapshot",
                "from": None,
                "to": None,
                "timezone": "UTC",
                "note": "统计为本地镜像当前快照聚合，非按日期区间过滤",
            },
            generated_at=self._now(),
            data_as_of=data_as_of,
            data_source="stats_api",
            is_mock=bool(ai_insight.is_mock) if ai_insight is not None else False,
            metrics=metrics,
            findings=findings,
            warnings=warnings,
            evidence=evidence,
            limitations=limitations,
            ai_insight=ai_insight,
            data_sufficiency=data_sufficiency,
        )
        return envelope.model_dump(mode="json")

    # --- 主流程 ---
    def analyze(self, store_id: int | None = None) -> dict[str, Any]:
        computed = self.compute(store_id)
        metrics: dict[str, Any] = computed["metrics"]
        findings = self.build_findings(metrics)
        warnings: list[str] = list(computed.get("warnings", []))
        limitations: list[str] = list(computed.get("limitations", []))
        evidence: dict[str, Any] = computed.get("evidence", {})
        data_sufficiency: DataSufficiency = computed["data_sufficiency"]
        ai_context: dict[str, Any] = computed.get("ai_context", {})

        freshness = self._freshness(store_id)
        data_as_of = _parse_iso(freshness["last_success_at"])
        if freshness["failure_count"] > 0:
            warnings.append(f"存在 {freshness['failure_count']} 个失败的同步任务，数据可能不完整。")

        limitations.extend(self._base_limitations(data_as_of))
        evidence.setdefault("data_freshness", freshness)

        ai_insight: AIInsight | None = None
        if not data_sufficiency.sufficient:
            limitations.append(
                "数据不足（" + data_sufficiency.reason + "），AI 不下结论、不推测；仅返回空/零指标与说明。"
            )
        else:
            client, client_warnings = self._resolve_client()
            warnings.extend(client_warnings)
            if client is None:
                limitations.append("AI 不可用，未生成 LLM 叙述；真实模型联调 = NOT VERIFIED。")
            else:
                ai_insight, ai_warnings, ai_limitations = build_ai_insight(
                    client,
                    analysis_type=self.analysis_type,
                    metrics=metrics,
                    findings=findings,
                    context=ai_context,
                    organization_id=self.context.organization_id,
                )
                warnings.extend(ai_warnings)
                limitations.extend(ai_limitations)

        return self._assemble(
            store_id=store_id,
            metrics=metrics,
            findings=findings,
            warnings=warnings,
            limitations=limitations,
            evidence=evidence,
            data_as_of=data_as_of,
            data_sufficiency=data_sufficiency,
            ai_insight=ai_insight,
        )


def finding(
    code: str,
    severity: Severity,
    title: str,
    detail: str,
    *,
    metric_refs: list[str] | None = None,
    recommended_action: str | None = None,
) -> Finding:
    """构造 Finding 的便捷函数。"""
    return Finding(
        code=code,
        severity=severity,
        title=title,
        detail=detail,
        metric_refs=list(metric_refs or []),
        recommended_action=recommended_action,
    )


__all__ = ["BaseAnalysisService", "now_utc", "finding"]
