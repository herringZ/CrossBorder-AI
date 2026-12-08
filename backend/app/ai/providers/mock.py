"""P2.10-01 MockProvider（离线、确定性，无网络/无凭证）。

用途：
- 单测/本地开发：无需真实模型与网络即可跑通 LLM 调用链（含结构化 JSON、usage、延迟、错误）。
- 作为默认 provider（``llm_provider_type=mock``），配合 ``llm_enabled`` 开关；**生产禁用**。

能力：
- ``response_map``：按最后一条 user 内容精确映射返回文本；
- ``default_content``：默认回显；
- ``json_response``：结构化 JSON 模式下返回的 dict（未提供则回退为 {"echo": ...}）；
- ``fail_times`` / ``raise_error``：模拟前 N 次失败或指定异常，便于测试重试/错误处理；
- 估算 token 用量（字符数/4），返回固定延迟，便于成本/统计断言。
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Callable

from app.ai.config import LLMProviderConfig
from app.ai.errors import LLMInvalidResponseError
from app.ai.providers.base import LLMProvider
from app.ai.types import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    LLMUsage,
    ResponseFormat,
)


def _estimate_tokens(text: str | None) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


class MockProvider(LLMProvider):
    """离线确定性 provider。"""

    provider_type = "mock"

    def __init__(
        self,
        config: LLMProviderConfig | None = None,
        *,
        response_map: dict[str, str] | None = None,
        default_content: str = "MOCK_RESPONSE",
        json_response: dict[str, Any] | None = None,
        latency_ms: float = 1.0,
        fail_times: int = 0,
        raise_error: Exception | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        config = config or LLMProviderConfig(name="mock", provider_type="mock")
        super().__init__(config)
        self._response_map = response_map or {}
        self._default_content = default_content
        self._json_response = json_response
        self._latency_ms = float(latency_ms)
        self._fail_times = int(fail_times)
        self._raise_error = raise_error
        self._clock = clock
        self.calls: list[ChatCompletionRequest] = []  # 供测试观测

    # --- 内部 ---
    @staticmethod
    def _last_user_text(request: ChatCompletionRequest) -> str:
        for message in reversed(request.messages):
            if message.role.value == "user" and message.content:
                return message.content
        return request.messages[-1].content or "" if request.messages else ""

    def _prompt_tokens(self, request: ChatCompletionRequest) -> int:
        return sum(_estimate_tokens(m.content) for m in request.messages)

    def chat(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls.append(request)
        if self._raise_error is not None:
            raise self._raise_error
        if self._fail_times > 0:
            self._fail_times -= 1
            from app.ai.errors import LLMUpstreamError

            raise LLMUpstreamError("Mock 模拟上游错误", provider=self.name, code="mock_failure")

        prompt_tokens = self._prompt_tokens(request)
        user_text = self._last_user_text(request)

        if request.response_format == ResponseFormat.JSON_OBJECT:
            payload = self._json_response if self._json_response is not None else {"echo": user_text}
            content = json.dumps(payload, ensure_ascii=False)
            structured = payload
            # 模拟非法 JSON（用于测试解析错误路径）
            if self.config.extras.get("mock_invalid_json"):
                content = "{not-valid-json"
                structured = None
                raise LLMInvalidResponseError(
                    "LLM 返回非法 JSON（结构化模式解析失败）", provider=self.name, code="invalid_json"
                )
        else:
            content = self._response_map.get(user_text, self._default_content)
            structured = None

        completion_tokens = _estimate_tokens(content)
        usage = LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )
        return ChatCompletionResponse(
            id=f"mock-{uuid.uuid4().hex}",
            provider=self.provider_type,
            model=request.model or self.config.model or "mock-model",
            content=content,
            finish_reason="stop",
            usage=usage,
            structured=structured,
            latency_ms=self._latency_ms,
            request_id=f"mock-{uuid.uuid4().hex}",
            meta={"mock": True},
        )

    def test_connection(self) -> dict[str, Any]:
        return {
            "ok": True,
            "provider": self.name,
            "provider_type": self.provider_type,
            "model": self.config.model or "mock-model",
            "latency_ms": 0.0,
            "mock": True,
            "error_code": None,
        }


__all__ = ["MockProvider"]
