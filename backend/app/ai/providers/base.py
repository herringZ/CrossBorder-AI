"""P2.10-01 LLMProvider 抽象基类。

所有 provider 实现统一接口：

- ``chat(request) -> ChatCompletionResponse``：对话补全（含重试、超时、结构化解析）。
- ``test_connection() -> dict``：轻量连通性探测，返回**非敏感**诊断（无密钥/原文）。
- ``is_available() -> bool``：是否可用（启用状态 + 必需凭证齐备）。

约定：provider 自行记录延迟到 ``ChatCompletionResponse.latency_ms``；错误以 ``app.ai.errors``
中的异常类型抛出（消息安全，不回显供应商原文）。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.ai.config import LLMProviderConfig
from app.ai.types import ChatCompletionRequest, ChatCompletionResponse


class LLMProvider(ABC):
    """LLM provider 基类。"""

    provider_type: str = "base"

    def __init__(self, config: LLMProviderConfig) -> None:
        self.config = config

    @property
    def name(self) -> str:
        return self.config.name

    def is_available(self) -> bool:
        """是否可用：启用且（如需要）具备 API Key。"""
        if not self.config.enabled:
            return False
        if self.config.requires_api_key and not self.config.has_api_key():
            return False
        return True

    @abstractmethod
    def chat(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        """执行一次对话补全。"""
        raise NotImplementedError

    @abstractmethod
    def test_connection(self) -> dict[str, Any]:
        """轻量连通性测试（返回非敏感诊断）。"""
        raise NotImplementedError


__all__ = ["LLMProvider"]
