"""P2.10-01 LLM 用量与成本台账（按组织统计）。

- ``UsageStore``：用量记录存储抽象（默认 ``InMemoryUsageStore``；后续可替换为 DB 实现）。
- ``UsageLedger``：记录每次调用（含失败），并**按组织**聚合调用量/token/成本/平均耗时/错误数。
- 记录内容不含 Prompt/响应正文与密钥，仅用量与安全元信息（满足隐私与日志脱敏要求）。

说明：本层为纯内存参考实现，便于单测与无 DB 环境；持久化由后续任务在此协议之上接入，
不改变调用方契约。
"""
from __future__ import annotations

import threading
from typing import Any, Protocol, runtime_checkable

from app.ai.types import LLMUsage, LLMUsageRecord


@runtime_checkable
class UsageStore(Protocol):
    """用量记录存储协议。"""

    def add(self, record: LLMUsageRecord) -> None:
        ...

    def list(self, organization_id: int | None = None) -> list[LLMUsageRecord]:
        ...

    def clear(self) -> None:
        ...


class InMemoryUsageStore:
    """线程安全的内存用量存储（参考实现）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: list[LLMUsageRecord] = []

    def add(self, record: LLMUsageRecord) -> None:
        with self._lock:
            self._records.append(record)

    def list(self, organization_id: int | None = None) -> list[LLMUsageRecord]:
        with self._lock:
            records = list(self._records)
        if organization_id is None:
            return records
        return [r for r in records if r.organization_id == organization_id]

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


def _empty_summary() -> dict[str, Any]:
    return {
        "calls": 0,
        "success_calls": 0,
        "error_calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "avg_latency_ms": 0.0,
        "by_provider": {},
    }


class UsageLedger:
    """用量/成本台账：记录 + 按组织聚合。"""

    def __init__(self, store: UsageStore | None = None) -> None:
        self.store: UsageStore = store or InMemoryUsageStore()

    def record(
        self,
        *,
        organization_id: int | None,
        provider: str,
        model: str,
        usage: LLMUsage | None = None,
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
        status: str = "success",
        error_code: str | None = None,
        request_id: str | None = None,
        usage_source: str = "provider",
    ) -> LLMUsageRecord:
        usage = usage or LLMUsage()
        record = LLMUsageRecord(
            organization_id=organization_id,
            provider=provider,
            model=model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=float(cost_usd),
            latency_ms=float(latency_ms),
            status=status,
            error_code=error_code,
            request_id=request_id,
            usage_source=usage_source,
        )
        self.store.add(record)
        return record

    def summary(self, organization_id: int | None) -> dict[str, Any]:
        """按组织聚合用量与成本。"""
        records = self.store.list(organization_id)
        return self._aggregate(records)

    def summary_by_org(self) -> dict[int, dict[str, Any]]:
        """返回 {organization_id: summary}（organization_id 为 None 的归入 -1 桶便于观测）。"""
        buckets: dict[int, list[LLMUsageRecord]] = {}
        for record in self.store.list(None):
            key = -1 if record.organization_id is None else int(record.organization_id)
            buckets.setdefault(key, []).append(record)
        return {org: self._aggregate(recs) for org, recs in buckets.items()}

    @staticmethod
    def _aggregate(records: list[LLMUsageRecord]) -> dict[str, Any]:
        summary = _empty_summary()
        latency_total = 0.0
        for r in records:
            summary["calls"] += 1
            if r.status == "success":
                summary["success_calls"] += 1
            else:
                summary["error_calls"] += 1
            summary["prompt_tokens"] += r.prompt_tokens
            summary["completion_tokens"] += r.completion_tokens
            summary["total_tokens"] += r.total_tokens
            summary["cost_usd"] = round(summary["cost_usd"] + r.cost_usd, 8)
            latency_total += r.latency_ms
            bucket = summary["by_provider"].setdefault(
                r.provider,
                {"calls": 0, "total_tokens": 0, "cost_usd": 0.0},
            )
            bucket["calls"] += 1
            bucket["total_tokens"] += r.total_tokens
            bucket["cost_usd"] = round(bucket["cost_usd"] + r.cost_usd, 8)
        if records:
            summary["avg_latency_ms"] = round(latency_total / len(records), 3)
        return summary

    def clear(self) -> None:
        self.store.clear()


__all__ = ["UsageStore", "InMemoryUsageStore", "UsageLedger"]
