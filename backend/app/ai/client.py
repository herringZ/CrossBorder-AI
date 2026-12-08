"""P2.10-01 LLMClient：统一调用编排（可用性 → 成本预检 → 调用 → 用量/耗时记录）。

职责分层：
- ``LLMProvider``：真正与供应商通信（重试/超时/结构化解析）。
- ``LLMClient``：横切关注点——启用/可用校验、**成本上限预检（fail-fast）**、
  **失败/成功均记录 usage 与延迟**（供按组织统计与审计）。

不编造指标：本层仅原样记录 provider 返回的 usage/内容，不做业务计算。
"""
from __future__ import annotations

import time
from typing import Any, Callable

from app.ai.config import LLMProviderConfig
from app.ai.cost import BudgetGuard, CostEstimator, estimate_prompt_tokens
from app.ai.errors import (
    LLMBudgetExceededError,
    LLMError,
    LLMInputTooLargeError,
    LLMUnavailableError,
)
from app.ai.providers.base import LLMProvider
from app.ai.types import ChatCompletionRequest, ChatCompletionResponse, LLMUsage
from app.ai.usage import UsageLedger
from app.core.alerting import emit_alert


class LLMClient:
    """面向业务层的 LLM 调用入口。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        usage_ledger: UsageLedger | None = None,
        organization_id: int | None = None,
        max_cost_usd_per_org: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider = provider
        self.ledger = usage_ledger or UsageLedger()
        self.organization_id = organization_id
        self.max_cost_usd_per_org = max_cost_usd_per_org
        self._clock = clock

    @property
    def config(self) -> LLMProviderConfig:
        return self.provider.config

    def _precheck_budget(self, request: ChatCompletionRequest, org_id: int | None) -> None:
        cfg = self.config
        # 输入上限（prompt 总字符数；防止 prompt 膨胀 / 成本放大 / 超上下文）。
        from app.core.config import get_settings

        settings = get_settings()
        max_input_chars = int(getattr(settings, "llm_max_input_chars", 0) or 0)
        if max_input_chars > 0:
            total_chars = sum(len(m.content or "") for m in request.messages)
            if total_chars > max_input_chars:
                raise LLMInputTooLargeError(
                    f"LLM 输入超过上限（{total_chars} > {max_input_chars} 字符）；调用被拒绝",
                    provider=self.provider.name,
                    code="input_too_large",
                )
        prompt_estimate = sum(estimate_prompt_tokens(m.content) for m in request.messages)
        max_completion = request.max_tokens if request.max_tokens is not None else cfg.max_tokens
        bound = CostEstimator.estimate_bound(
            prompt_estimate,
            max_completion,
            cfg.input_cost_per_1k_usd,
            cfg.output_cost_per_1k_usd,
        )
        # 单次请求成本上限（预检最坏情况）
        BudgetGuard(cfg.max_cost_usd_per_request, scope="request").check(bound)
        # 按组织累计成本上限（预检：已用 + 本次最坏）
        if self.max_cost_usd_per_org is not None and org_id is not None:
            used = float(self.ledger.summary(org_id)["cost_usd"])
            BudgetGuard(self.max_cost_usd_per_org, scope="organization").check(used + bound)

    def chat(
        self,
        request: ChatCompletionRequest,
        *,
        organization_id: int | None = None,
        model: str | None = None,
    ) -> ChatCompletionResponse:
        org_id = organization_id if organization_id is not None else self.organization_id
        if not self.provider.is_available():
            raise LLMUnavailableError(
                f"LLM provider '{self.provider.name}' 不可用（禁用或缺凭证）",
                provider=self.provider.name,
                code="unavailable",
            )
        try:
            self._precheck_budget(request, org_id)
        except LLMInputTooLargeError as exc:
            emit_alert(
                "llm_input_too_large",
                severity="warning",
                organization_id=org_id,
                detail={"provider": self.provider.name, "code": exc.code},
            )
            raise
        except LLMBudgetExceededError as exc:
            emit_alert(
                "llm_budget_exceeded",
                severity="warning",
                organization_id=org_id,
                detail={"provider": self.provider.name, "code": exc.code},
            )
            raise

        cost_before = self._org_cost(org_id)

        started = self._clock()
        try:
            response = self.provider.chat(request)
        except LLMError as exc:
            latency_ms = round((self._clock() - started) * 1000.0, 3)
            code = getattr(exc, "code", "error")
            if code in ("authentication_error", "rate_limited"):
                emit_alert(
                    f"llm_{code}",
                    severity="warning" if code == "rate_limited" else "error",
                    organization_id=org_id,
                    detail={"provider": self.provider.name, "code": code},
                )
            self.ledger.record(
                organization_id=org_id,
                provider=self.provider.name,
                model=model or request.model or self.config.model or "unknown",
                usage=LLMUsage(),
                cost_usd=0.0,
                latency_ms=latency_ms,
                status="error",
                error_code=code,
                request_id=None,
            )
            raise

        latency_ms = response.latency_ms or round((self._clock() - started) * 1000.0, 3)
        cost = CostEstimator.estimate(
            response.usage,
            self.config.input_cost_per_1k_usd,
            self.config.output_cost_per_1k_usd,
        )
        self.ledger.record(
            organization_id=org_id,
            provider=self.provider.name,
            model=response.model,
            usage=response.usage,
            cost_usd=cost,
            latency_ms=latency_ms,
            status="success",
            error_code=None,
            request_id=response.request_id,
        )
        # 实际单次成本兜底校验（一般最坏上界已覆盖）
        BudgetGuard(self.config.max_cost_usd_per_request, scope="request").check(cost)
        self._maybe_alert_org_cost(org_id, cost_before)
        response.meta.setdefault("cost_usd", cost)
        return response

    def _org_cost(self, org_id: int | None) -> float | None:
        """按组织累计成本（仅在配置了告警阈值时读取，避免无谓开销）。"""
        if org_id is None:
            return None
        from app.core.config import get_settings

        threshold = getattr(get_settings(), "ai_org_cost_alert_usd", None)
        if threshold is None:
            return None
        try:
            return float(self.ledger.summary(org_id)["cost_usd"])
        except Exception:  # noqa: BLE001 - 告警读取失败不影响主流程
            return None

    def _maybe_alert_org_cost(self, org_id: int | None, cost_before: float | None) -> None:
        """组织累计成本跨越告警阈值时发送一次结构化告警（不阻断）。"""
        if org_id is None or cost_before is None:
            return
        from app.core.config import get_settings

        threshold = getattr(get_settings(), "ai_org_cost_alert_usd", None)
        if threshold is None:
            return
        try:
            used = float(self.ledger.summary(org_id)["cost_usd"])
        except Exception:  # noqa: BLE001
            return
        if cost_before < float(threshold) <= used:
            emit_alert(
                "org_cost_threshold",
                severity="warning",
                organization_id=org_id,
                detail={
                    "used_usd": round(used, 6),
                    "threshold_usd": float(threshold),
                },
            )


__all__ = ["LLMClient"]
