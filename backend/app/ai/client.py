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
from app.ai.errors import LLMError, LLMUnavailableError
from app.ai.providers.base import LLMProvider
from app.ai.types import ChatCompletionRequest, ChatCompletionResponse, LLMUsage
from app.ai.usage import UsageLedger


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
        self._precheck_budget(request, org_id)

        started = self._clock()
        try:
            response = self.provider.chat(request)
        except LLMError as exc:
            latency_ms = round((self._clock() - started) * 1000.0, 3)
            self.ledger.record(
                organization_id=org_id,
                provider=self.provider.name,
                model=model or request.model or self.config.model or "unknown",
                usage=LLMUsage(),
                cost_usd=0.0,
                latency_ms=latency_ms,
                status="error",
                error_code=getattr(exc, "code", "error"),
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
        response.meta.setdefault("cost_usd", cost)
        return response


__all__ = ["LLMClient"]
