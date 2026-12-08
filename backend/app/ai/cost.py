"""P2.10-01 LLM 成本估算与预算上限。

- ``CostEstimator``：按 token 用量与单价（美元/1K tokens）估算成本。
- ``estimate_prompt_tokens``：调用前粗略估算 prompt token（字符数/4，至少 1），
  用于**预检**成本上限（fail-fast，避免超支后才报错）。
- ``BudgetGuard``：单次请求 / 按组织累计成本上限校验，超额抛 ``LLMBudgetExceededError``。
"""
from __future__ import annotations

from app.ai.errors import LLMBudgetExceededError
from app.ai.types import LLMUsage


def estimate_prompt_tokens(text: str | None) -> int:
    """token 估算**上界**（用于调用前预算预检，避免低估导致绕过成本上限）。

    - CJK（中/日/韩）字符近似 1 token/字符；
    - 其余字符近似 1 token/3 字符（比 4 更保守，取上界）。
    REV-AI-02：此前 ``len//4`` 对中文低估约 3-4 倍，中文 prompt 可击穿单次/组织成本上限。
    """
    if not text:
        return 1
    cjk = sum(
        1
        for ch in text
        if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af"
    )
    other = len(text) - cjk
    return max(1, cjk + other // 3)


class CostEstimator:
    """按 token 用量估算美元成本。"""

    @staticmethod
    def estimate(
        usage: LLMUsage,
        input_cost_per_1k_usd: float,
        output_cost_per_1k_usd: float,
    ) -> float:
        prompt = max(0, int(usage.prompt_tokens))
        completion = max(0, int(usage.completion_tokens))
        cost = (
            prompt / 1000.0 * float(input_cost_per_1k_usd)
            + completion / 1000.0 * float(output_cost_per_1k_usd)
        )
        return round(cost, 8)

    @classmethod
    def estimate_bound(
        cls,
        prompt_tokens_estimate: int,
        max_completion_tokens: int,
        input_cost_per_1k_usd: float,
        output_cost_per_1k_usd: float,
    ) -> float:
        """调用前的**最坏情况**成本上界（prompt 估算 + 最大输出 token）。"""
        usage = LLMUsage(
            prompt_tokens=max(0, int(prompt_tokens_estimate)),
            completion_tokens=max(0, int(max_completion_tokens)),
            total_tokens=max(0, int(prompt_tokens_estimate)) + max(0, int(max_completion_tokens)),
        )
        return cls.estimate(usage, input_cost_per_1k_usd, output_cost_per_1k_usd)


class BudgetGuard:
    """成本上限守卫。

    - ``max_cost_usd``：上限值；``None`` 表示不限。
    - ``scope``：用于错误信息（``request`` / ``organization``）。
    """

    def __init__(self, max_cost_usd: float | None, *, scope: str = "request") -> None:
        self.max_cost_usd = max_cost_usd
        self.scope = scope

    def check(self, cost_usd: float) -> None:
        if self.max_cost_usd is not None and cost_usd > self.max_cost_usd + 1e-12:
            raise LLMBudgetExceededError(
                f"LLM 成本超限（{self.scope}）：预计 {cost_usd:.6f} USD > 上限 "
                f"{self.max_cost_usd:.6f} USD",
                code="budget_exceeded",
            )


__all__ = ["CostEstimator", "BudgetGuard", "estimate_prompt_tokens"]
