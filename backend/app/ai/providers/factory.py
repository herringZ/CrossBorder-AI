"""P2.10-01 LLMProviderFactory：按配置构建 provider。

- 支持 ``openai_compatible`` / ``deepseek`` / ``custom``（均为 OpenAI 兼容，配置化 endpoint/模型）
  与 ``mock``。
- **生产约束（fail-closed）**：``production=True`` 时禁止 Mock；非 Mock 缺 API Key -> ``LLMConfigError``。
- 可注入 ``transport`` 以便单测（无网络）。
"""
from __future__ import annotations

from typing import Any

from app.ai.config import LLMProviderConfig
from app.ai.errors import LLMConfigError
from app.ai.providers.base import LLMProvider
from app.ai.providers.mock import MockProvider
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.ai.transport import HttpTransport

_OPENAI_FAMILY = ("openai_compatible", "deepseek", "custom")


class LLMProviderFactory:
    """provider 工厂。"""

    def __init__(
        self,
        *,
        transport: HttpTransport | None = None,
        # 传输工厂：当 transport 为 None 时按需创建（避免纯 mock 场景 import httpx）
        transport_factory: Any = None,
    ) -> None:
        self._transport = transport
        self._transport_factory = transport_factory

    def _get_transport(self) -> HttpTransport | None:
        if self._transport is not None:
            return self._transport
        if self._transport_factory is not None:
            return self._transport_factory()
        return None  # provider 内部默认 HttpxTransport

    def create(
        self, config: LLMProviderConfig, *, production: bool = False
    ) -> LLMProvider:
        """按配置构建 provider。"""
        config.validate_for_use(production=production)
        if config.provider_type == "mock":
            return MockProvider(config)
        if config.provider_type in _OPENAI_FAMILY:
            return OpenAICompatibleProvider(config, transport=self._get_transport())
        raise LLMConfigError(
            f"不支持的 provider_type：{config.provider_type!r}",
            provider=config.name,
            code="unsupported_provider_type",
        )


__all__ = ["LLMProviderFactory"]
