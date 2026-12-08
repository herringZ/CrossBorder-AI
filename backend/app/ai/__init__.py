"""P2.10-01 统一 LLM Provider 抽象层。

本包提供与具体供应商解耦的 LLM 调用抽象：

- **值对象**：``ChatMessage`` / ``ChatCompletionRequest`` / ``ChatCompletionResponse`` /
  ``LLMUsage`` / ``LLMUsageRecord``；结构化 JSON 通过 ``ResponseFormat.JSON_OBJECT`` 请求。
- **错误体系**：统一异常（``LLMConfigError`` / ``LLMAuthenticationError`` /
  ``LLMTimeoutError`` / ``LLMRateLimitError`` / ``LLMUpstreamError`` /
  ``LLMInvalidResponseError`` / ``LLMBudgetExceededError`` / ``LLMUnavailableError``），
  **供应商原始回包/错误文本不回显**（只暴露安全错误码与分类）。
- **Provider**：``LLMProvider`` 接口 + ``OpenAICompatibleProvider``（OpenAI/DeepSeek/自定义
  endpoint，模型名/base_url/参数**全配置化、禁写死**）+ ``MockProvider``（离线确定性，无网络）。
- **Factory**：``LLMProviderFactory`` 按配置构建 provider（生产禁止 Mock/缺密钥 fail-closed）。
- **配置与密钥安全**：``LLMProviderConfig``（API Key 用 ``SecretStr``，``to_safe_dict`` 只写掩码；
  ``ProviderConfigStore`` 加密落库、读取掩码；密钥不入日志/Prompt/MCP）。
- **成本与用量**：``CostEstimator`` / ``BudgetGuard``（按 token 计价、成本上限）/ ``UsageLedger``
  （按组织统计调用量、token、成本、平均耗时、错误数）。
- **编排**：``LLMClient`` 统一执行「可用性校验 → 成本上限预检 → 调用(含重试) → usage/耗时记录」。

安全与边界（与团队强制约束一致）：

- 数据计算由后端 stats API 负责，LLM 只做理解/解释/建议；本层只负责**调用与审计**，不编造指标。
- 只读：本层不执行任何平台写操作，不进入 Phase 3。
- 凭证/真实模型缺失：默认 ``llm_enabled=False``；生产非 Mock 缺 API Key 直接 ``LLMConfigError``（fail-closed）。
- 真实模型联调 = **NOT VERIFIED**（无真实凭证/网络证据；用 ``MockProvider`` 单测覆盖）。
"""
from __future__ import annotations

from app.ai.client import LLMClient
from app.ai.config import (
    ALLOWED_PROVIDER_TYPES,
    LLMProviderConfig,
    config_from_settings,
    configs_from_settings,
    decrypt_api_key,
    encrypt_api_key,
    mask_secret,
)
from app.ai.cost import BudgetGuard, CostEstimator, estimate_prompt_tokens
from app.ai.errors import (
    LLMAuthenticationError,
    LLMBudgetExceededError,
    LLMConfigError,
    LLMConnectionError,
    LLMError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
    LLMUpstreamError,
)
from app.ai.providers.base import LLMProvider
from app.ai.providers.factory import LLMProviderFactory
from app.ai.providers.mock import MockProvider
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.ai.registry import (
    ProviderRegistry,
    get_provider_registry,
    get_usage_ledger,
    reset_ai_runtime,
)
from app.ai.store import InMemoryProviderConfigStore, ProviderConfigStore
from app.ai.transport import (
    HttpTransport,
    HttpTransportResponse,
    HttpxTransport,
    TransportConnectionError,
    TransportError,
    TransportTimeout,
)
from app.ai.types import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    ChatRole,
    LLMUsage,
    LLMUsageRecord,
    ResponseFormat,
)
from app.ai.usage import InMemoryUsageStore, UsageLedger, UsageStore

__all__ = [
    # client
    "LLMClient",
    # config / secrets
    "ALLOWED_PROVIDER_TYPES",
    "LLMProviderConfig",
    "config_from_settings",
    "configs_from_settings",
    "encrypt_api_key",
    "decrypt_api_key",
    "mask_secret",
    "ProviderConfigStore",
    "InMemoryProviderConfigStore",
    # cost
    "CostEstimator",
    "BudgetGuard",
    "estimate_prompt_tokens",
    # errors
    "LLMError",
    "LLMConfigError",
    "LLMAuthenticationError",
    "LLMTimeoutError",
    "LLMConnectionError",
    "LLMRateLimitError",
    "LLMUpstreamError",
    "LLMUnavailableError",
    "LLMInvalidResponseError",
    "LLMBudgetExceededError",
    # providers
    "LLMProvider",
    "LLMProviderFactory",
    "MockProvider",
    "OpenAICompatibleProvider",
    # registry
    "ProviderRegistry",
    "get_provider_registry",
    "get_usage_ledger",
    "reset_ai_runtime",
    # transport
    "HttpTransport",
    "HttpTransportResponse",
    "HttpxTransport",
    "TransportError",
    "TransportTimeout",
    "TransportConnectionError",
    # types
    "ChatRole",
    "ChatMessage",
    "ChatCompletionRequest",
    "ChatCompletionResponse",
    "LLMUsage",
    "LLMUsageRecord",
    "ResponseFormat",
    # usage
    "UsageLedger",
    "UsageStore",
    "InMemoryUsageStore",
]
