"""P2.10-01 LLM 值对象（Pydantic v2）。

- ``ChatMessage`` / ``ChatCompletionRequest``：与供应商无关的请求模型；
- ``LLMUsage``：token 用量（prompt/completion/total）；
- ``ChatCompletionResponse``：统一响应（含延迟、usage、结构化 JSON、安全元信息）；
- ``LLMUsageRecord``：供成本/用量审计与按组织统计的持久化友好记录。

约束：``ChatCompletionRequest`` **绝不携带 API Key**（密钥只在 provider 传输层头部使用），
因此不会进入 Prompt / 日志 / MCP 工具参数。
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRole(str, Enum):
    """对话角色。"""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ResponseFormat(str, Enum):
    """输出格式：纯文本 / 结构化 JSON（JSON mode）。"""

    TEXT = "text"
    JSON_OBJECT = "json_object"


class ChatMessage(BaseModel):
    """单条对话消息。"""

    model_config = ConfigDict(extra="forbid")

    role: ChatRole
    content: str | None = None
    name: str | None = None

    def to_provider_dict(self) -> dict[str, Any]:
        """转换为 OpenAI-compatible 消息结构（省略 None 字段）。"""
        data: dict[str, Any] = {"role": self.role.value, "content": self.content}
        if self.name:
            data["name"] = self.name
        return data


class ChatCompletionRequest(BaseModel):
    """与供应商无关的对话补全请求。

    - ``model`` 覆盖 provider 默认模型；``max_tokens`` / ``temperature`` / ``top_p`` /
      ``stop`` 覆盖 provider 默认参数（配置化，不写死）。
    - ``response_format=JSON_OBJECT`` 要求模型返回 JSON，并驱动响应侧结构化解析。
    - ``extra`` 透传供应商特有参数（如 ``frequency_penalty``），由调用方显式提供。
    """

    model_config = ConfigDict(extra="forbid")

    messages: list[ChatMessage] = Field(..., min_length=1)
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    stop: list[str] | None = None
    response_format: ResponseFormat = ResponseFormat.TEXT
    extra: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("messages")
    @classmethod
    def _non_empty(cls, value: list[ChatMessage]) -> list[ChatMessage]:
        if not value:
            raise ValueError("messages 不能为空")
        return value


class LLMUsage(BaseModel):
    """token 用量。"""

    model_config = ConfigDict(extra="ignore")

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_provider(cls, raw: dict[str, Any] | None) -> "LLMUsage":
        """从供应商 usage 字典构造（缺失字段容错为 0）。"""
        raw = raw or {}
        prompt = int(raw.get("prompt_tokens") or 0)
        completion = int(raw.get("completion_tokens") or 0)
        total = int(raw.get("total_tokens") or (prompt + completion))
        return cls(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


class ChatCompletionResponse(BaseModel):
    """统一对话补全响应。"""

    model_config = ConfigDict(extra="ignore")

    id: str
    provider: str
    model: str
    content: str
    finish_reason: str | None = None
    usage: LLMUsage = Field(default_factory=LLMUsage)
    structured: dict[str, Any] | None = None
    latency_ms: float = 0.0
    request_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # 安全元信息（不含密钥/原始响应体）
    meta: dict[str, Any] = Field(default_factory=dict)


class LLMUsageRecord(BaseModel):
    """一次 LLM 调用的用量/成本审计记录（按组织聚合的基础）。"""

    model_config = ConfigDict(extra="ignore")

    organization_id: int | None = None
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    status: str = "success"  # success | error
    error_code: str | None = None
    request_id: str | None = None
    # P2.11-03：用量来源区分（provider=供应商真实 usage / estimated=估算 / none=无用量）。
    usage_source: str = "provider"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


__all__ = [
    "ChatRole",
    "ResponseFormat",
    "ChatMessage",
    "ChatCompletionRequest",
    "LLMUsage",
    "ChatCompletionResponse",
    "LLMUsageRecord",
]
