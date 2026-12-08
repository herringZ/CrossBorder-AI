"""P2.10-01 LLMClient：统一调用编排（可用性 → 成本预检 → 调用 → 用量/耗时记录）。

职责分层：
- ``LLMProvider``：真正与供应商通信（重试/超时/结构化解析）。
- ``LLMClient``：横切关注点——启用/可用校验、**成本上限预检（fail-fast）**、
  **失败/成功均记录 usage 与延迟**（供按组织统计与审计）。

P2.11-03 增强（可选，不改变既有调用契约）：
- 注入 ``cost_ledger`` 时，在调用前做**Redis 原子配额预检/占用**（reserve），
  成功后 **settle**（预占->真实成本）、失败 **rollback**；并落 **MySQL 持久化台账**（request_id 防重复计费）。
- 区分 **Provider 真实 usage**（provider）/本地估算（estimated）/无用量（none）。

不编造指标：本层仅原样记录 provider 返回的 usage/内容，不做业务计算。
"""
from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING, Callable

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

if TYPE_CHECKING:  # pragma: no cover - 仅类型提示，避免运行时强依赖
    from app.ai.cost_ledger import CostLedger, Reservation


def detect_usage_source(response: ChatCompletionResponse, provider_type: str) -> str:
    """判定用量来源：provider（真实 usage）| estimated（本地估算）| none（无用量）。"""
    meta = response.meta or {}
    explicit = meta.get("usage_source")
    if explicit:
        return str(explicit)
    tokens = int(getattr(response.usage, "total_tokens", 0) or 0)
    if meta.get("mock") or provider_type == "mock":
        return "estimated" if tokens > 0 else "none"
    return "provider" if tokens > 0 else "none"


class LLMClient:
    """面向业务层的 LLM 调用入口。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        usage_ledger: UsageLedger | None = None,
        organization_id: int | None = None,
        max_cost_usd_per_org: float | None = None,
        cost_ledger: "CostLedger | None" = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider = provider
        self.ledger = usage_ledger or UsageLedger()
        self.organization_id = organization_id
        self.max_cost_usd_per_org = max_cost_usd_per_org
        self.cost_ledger = cost_ledger
        self._clock = clock

    @property
    def config(self) -> LLMProviderConfig:
        return self.provider.config

    def _precheck_budget(
        self, request: ChatCompletionRequest, org_id: int | None
    ) -> float:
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
        return float(bound)

    def chat(
        self,
        request: ChatCompletionRequest,
        *,
        organization_id: int | None = None,
        model: str | None = None,
        request_id: str | None = None,
    ) -> ChatCompletionResponse:
        org_id = organization_id if organization_id is not None else self.organization_id
        if not self.provider.is_available():
            raise LLMUnavailableError(
                f"LLM provider '{self.provider.name}' 不可用（禁用或缺凭证）",
                provider=self.provider.name,
                code="unavailable",
            )
        try:
            bound = self._precheck_budget(request, org_id)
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

        # --- P2.11-03：Redis 原子配额预检/占用（可选）---
        reservation: "Reservation | None" = None
        if self.cost_ledger is not None and org_id is not None:
            rid = request_id or f"llm_{uuid.uuid4().hex}"
            # P2.12-08 缺陷修复（成本控制不因 Redis 故障失效）：配额后端（Redis）在运行期
            # 不可用（连接失败/超时等）时，**fail-closed 拒绝调用**，绝不静默绕过配额放行未计费
            # 的 LLM 调用；并把底层异常统一收敛为 ``LLMUnavailableError``，使上层（Agent Runtime）
            # 走优雅降级而非 500。reserve 失败时未占用额度，无需 rollback。
            try:
                reservation = self.cost_ledger.reserve(org_id, rid, est_cost_usd=bound)
            except LLMError:
                raise
            except Exception as exc:  # noqa: BLE001 - 配额后端不可用一律 fail-closed
                emit_alert(
                    "llm_cost_quota_backend_unavailable",
                    severity="error",
                    organization_id=org_id,
                    detail={"provider": self.provider.name, "reason": type(exc).__name__},
                )
                raise LLMUnavailableError(
                    "LLM 成本配额后端不可用（"
                    + type(exc).__name__
                    + "）；已按 fail-closed 拒绝调用，成本控制不失效",
                    provider=self.provider.name,
                    code="quota_backend_unavailable",
                ) from exc
            if not reservation.allowed:
                emit_alert(
                    "llm_cost_quota_exceeded",
                    severity="warning",
                    organization_id=org_id,
                    detail={"provider": self.provider.name, "reason": reservation.reason},
                )
                raise LLMBudgetExceededError(
                    "组织 LLM 成本配额已用尽（" + str(reservation.reason) + "）；调用被拒绝",
                    provider=self.provider.name,
                    code="quota_exceeded",
                )

        cost_before = self._org_cost(org_id)

        started = self._clock()
        try:
            response = self.provider.chat(request)
        except LLMError as exc:
            latency_ms = round((self._clock() - started) * 1000.0, 3)
            code = getattr(exc, "code", "error")
            if reservation is not None:
                self.cost_ledger.rollback(  # type: ignore[union-attr]
                    reservation,
                    provider=self.provider.name,
                    model=model or request.model or self.config.model or "unknown",
                    latency_ms=latency_ms,
                    error_code=code,
                )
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
                usage_source="none",
            )
            raise

        latency_ms = response.latency_ms or round((self._clock() - started) * 1000.0, 3)
        cost = CostEstimator.estimate(
            response.usage,
            self.config.input_cost_per_1k_usd,
            self.config.output_cost_per_1k_usd,
        )
        usage_source = detect_usage_source(response, self.provider.provider_type)
        # --- P2.11-03：结算（预占 -> 真实成本）+ 持久化台账（request_id 防重复计费）---
        if reservation is not None:
            self.cost_ledger.settle(  # type: ignore[union-attr]
                reservation,
                actual_cost_usd=cost,
                provider=self.provider.name,
                model=response.model,
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
                total_tokens=response.usage.total_tokens,
                usage_source=usage_source,
                latency_ms=latency_ms,
                status="success",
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
            usage_source=usage_source,
        )
        # 实际单次成本兜底校验（一般最坏上界已覆盖）
        BudgetGuard(self.config.max_cost_usd_per_request, scope="request").check(cost)
        self._maybe_alert_org_cost(org_id, cost_before)
        response.meta.setdefault("cost_usd", cost)
        response.meta.setdefault("usage_source", usage_source)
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


__all__ = ["LLMClient", "detect_usage_source"]
