"""P2.10-01 OpenAI-compatible Provider（OpenAI / DeepSeek / 自定义 endpoint）。

统一走 ``POST {base_url}/chat/completions``（OpenAI Chat Completions 协议）。模型名、endpoint、
温度、最大 token、超时、重试上限、成本单价、结构化格式**全部来自配置，代码不写死**。

关键行为：

- **超时**：传输层超时 -> ``LLMTimeoutError``；可重试。
- **重试上限**：网络错误/超时/429/5xx 重试最多 ``max_retries`` 次（共 ``max_retries+1`` 次尝试），
  401/403 不重试；4xx（非 429）不重试。
- **结构化 JSON**：``response_format=json_object`` 时下发 ``response_format={"type":"json_object"}``，
  并对返回 content 解析 JSON；非法 JSON -> ``LLMInvalidResponseError``。
- **供应商错误不原样暴露**：仅按状态码分类到安全异常，消息不含原始 body/message。
- **密钥安全**：API Key 只用于 ``Authorization`` 头；不写日志、不进 payload、不进 prompt。
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from app.ai.config import LLMProviderConfig
from app.ai.errors import (
    LLMAuthenticationError,
    LLMConfigError,
    LLMConnectionError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUpstreamError,
)
from app.ai.providers.base import LLMProvider
from app.ai.transport import (
    HttpTransport,
    HttpTransportResponse,
    HttpxTransport,
    TransportConnectionError,
    TransportTimeout,
)
from app.ai.types import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    LLMUsage,
    ResponseFormat,
)

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(LLMProvider):
    """OpenAI Chat Completions 兼容 provider。"""

    provider_type = "openai_compatible"

    def __init__(
        self,
        config: LLMProviderConfig,
        *,
        transport: HttpTransport | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        super().__init__(config)
        self._transport: HttpTransport = transport or HttpxTransport()
        self._sleep = sleep
        if config.provider_type == "deepseek":
            self.provider_type = "deepseek"
        elif config.provider_type == "custom":
            self.provider_type = "custom"

    # --- 内部 ---
    def _endpoint(self) -> str:
        base = (self.config.base_url or "").rstrip("/")
        if not base:
            raise LLMConfigError("缺少 base_url", provider=self.name, code="missing_base_url")
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = self.config.api_key_value
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if self.config.extras.get("organization"):
            headers["OpenAI-Organization"] = str(self.config.extras["organization"])
        return headers

    def _payload(self, request: ChatCompletionRequest) -> dict[str, Any]:
        model = request.model or self.config.model
        if not model:
            raise LLMConfigError("缺少 model", provider=self.name, code="missing_model")
        payload: dict[str, Any] = {
            "model": model,
            "messages": [m.to_provider_dict() for m in request.messages],
            "max_tokens": request.max_tokens if request.max_tokens is not None else self.config.max_tokens,
            "temperature": (
                request.temperature if request.temperature is not None else self.config.temperature
            ),
        }
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.stop:
            payload["stop"] = request.stop
        if request.response_format == ResponseFormat.JSON_OBJECT:
            payload["response_format"] = {"type": "json_object"}
        # 供应商特有参数透传（不覆盖核心字段）
        for key, value in request.extra.items():
            payload.setdefault(key, value)
        return payload

    def _map_transport_error(self, exc: Exception) -> Exception:
        if isinstance(exc, TransportTimeout):
            return LLMTimeoutError("LLM 请求超时", provider=self.name, code="timeout")
        if isinstance(exc, TransportConnectionError):
            return LLMConnectionError("LLM 连接失败", provider=self.name, code="connection_error")
        return LLMConnectionError("LLM 传输失败", provider=self.name, code="transport_error")

    @staticmethod
    def _is_retryable_status(status: int) -> bool:
        return status == 429 or 500 <= status <= 599

    def _error_for_status(self, status: int) -> Exception:
        if status in (401, 403):
            return LLMAuthenticationError(
                "LLM 认证失败（API Key 无效或无权限）", provider=self.name,
                code="authentication_error", http_status=status,
            )
        if status == 429:
            return LLMRateLimitError(
                "LLM 上游限流（稍后重试）", provider=self.name,
                code="rate_limited", http_status=status,
            )
        if 500 <= status <= 599:
            return LLMUpstreamError(
                f"LLM 上游不可用（HTTP {status}）", provider=self.name,
                code="upstream_error", http_status=status,
            )
        # 其它 4xx：请求非法；不重试，不回显原文
        return LLMUpstreamError(
            f"LLM 请求被拒绝（HTTP {status}）", provider=self.name,
            code="bad_request", http_status=status,
        )

    def _parse_response(
        self, response: HttpTransportResponse, model: str, latency_ms: float
    ) -> ChatCompletionResponse:
        data = response.json()
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMInvalidResponseError(
                "LLM 响应结构非法（缺少 choices）", provider=self.name, code="invalid_structure"
            )
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise LLMInvalidResponseError(
                "LLM 响应 content 非字符串", provider=self.name, code="invalid_structure"
            )
        usage = LLMUsage.from_provider(data.get("usage"))
        structured: dict[str, Any] | None = None
        # 若请求要求 JSON 或返回看似 JSON，则尝试结构化解析（非法 JSON -> 明确错误）
        if self._structured_expected:
            try:
                parsed = json.loads(content) if content.strip() else {}
            except (ValueError, TypeError) as exc:
                raise LLMInvalidResponseError(
                    "LLM 返回非法 JSON（结构化模式解析失败）",
                    provider=self.name, code="invalid_json",
                ) from exc
            if not isinstance(parsed, dict):
                raise LLMInvalidResponseError(
                    "LLM 返回 JSON 非对象（结构化模式需要 object）",
                    provider=self.name, code="invalid_json",
                )
            structured = parsed
        return ChatCompletionResponse(
            id=str(data.get("id") or f"chatcmpl-{uuid.uuid4().hex}"),
            provider=self.provider_type,
            model=str(data.get("model") or model),
            content=content,
            finish_reason=first.get("finish_reason"),
            usage=usage,
            structured=structured,
            latency_ms=round(latency_ms, 3),
            request_id=str(data.get("id")) if data.get("id") else None,
            meta={"http_status": response.status_code},
        )

    def chat(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.config.validate_for_use()
        url = self._endpoint()
        payload = self._payload(request)
        model = str(payload["model"])
        self._structured_expected = request.response_format == ResponseFormat.JSON_OBJECT

        max_attempts = max(0, int(self.config.max_retries)) + 1
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            started = time.monotonic()
            try:
                response = self._transport.post_json(
                    url, self._headers(), payload, self.config.timeout_seconds
                )
            except (TransportTimeout, TransportConnectionError) as exc:
                last_exc = self._map_transport_error(exc)
                if attempt < max_attempts - 1:
                    self._backoff(attempt)
                    continue
                raise last_exc
            except Exception as exc:  # noqa: BLE001 - 未知传输错误安全映射
                mapped = self._map_transport_error(exc)
                raise mapped from exc

            latency_ms = (time.monotonic() - started) * 1000
            status = response.status_code
            if 200 <= status < 300:
                # 安全日志：只记 provider/model/状态/延迟，无密钥/正文
                logger.info(
                    "llm_call provider=%s model=%s status=%s latency_ms=%.1f",
                    self.name, model, status, latency_ms,
                )
                return self._parse_response(response, model, latency_ms)

            # 错误路径：分类；可重试状态按次数退避
            error = self._error_for_status(status)
            if self._is_retryable_status(status) and attempt < max_attempts - 1:
                last_exc = error
                self._backoff(attempt)
                continue
            logger.warning(
                "llm_call_failed provider=%s model=%s status=%s code=%s",
                self.name, model, status, getattr(error, "code", "error"),
            )
            raise error

        # 理论不可达
        raise last_exc or LLMUpstreamError("LLM 调用失败", provider=self.name)

    def _backoff(self, attempt: int) -> None:
        delay = max(0.0, float(self.config.retry_backoff_seconds)) * (2 ** attempt)
        if delay > 0:
            try:
                self._sleep(delay)
            except Exception:  # noqa: BLE001 - 退避失败不影响重试
                pass

    def test_connection(self) -> dict[str, Any]:
        """轻量探测：发一条最小 chat 请求；返回非敏感诊断。"""
        request = ChatCompletionRequest(
            messages=[{"role": "user", "content": "ping"}],  # type: ignore[list-item]
            max_tokens=1,
            temperature=0.0,
        )
        started = time.monotonic()
        try:
            resp = self.chat(request)
            return {
                "ok": True,
                "provider": self.name,
                "provider_type": self.provider_type,
                "model": resp.model,
                "latency_ms": round((time.monotonic() - started) * 1000, 2),
                "mock": False,
                "error_code": None,
            }
        except Exception as exc:  # noqa: BLE001 - 返回安全诊断
            return {
                "ok": False,
                "provider": self.name,
                "provider_type": self.provider_type,
                "model": self.config.model,
                "latency_ms": round((time.monotonic() - started) * 1000, 2),
                "mock": False,
                "error_code": getattr(exc, "code", "error"),
                "message": str(exc),
            }


__all__ = ["OpenAICompatibleProvider"]
