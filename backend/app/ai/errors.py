"""P2.10-01 LLM 统一错误体系。

设计原则：

- **供应商错误不原样暴露**：所有异常消息均为面向调用方的*安全文本*，绝不包含供应商原始
  响应体（可能含请求内容/PII/内部字段）。原始状态码仅以 ``http_status`` 数值保留用于诊断，
  不回显 body / message 原文。
- **错误可分类**：调用方可据异常类型决定是否重试/降级/报错；``code`` 为稳定的安全短码。
- 每个异常均可携带 ``provider`` 名称（不含密钥）。
"""
from __future__ import annotations


class LLMError(Exception):
    """LLM 层基类错误（安全消息：不含密钥、不含供应商原文）。"""

    code: str = "llm_error"

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        if code is not None:
            self.code = code
        self.http_status = http_status


class LLMConfigError(LLMError):
    """配置缺失/非法（含生产非 Mock 缺 API Key 的 fail-closed）。"""

    code = "config_error"


class LLMAuthenticationError(LLMError):
    """认证/鉴权失败（401/403；API Key 无效或无权限）。不重试。"""

    code = "authentication_error"


class LLMTimeoutError(LLMError):
    """请求超时（可重试）。"""

    code = "timeout"


class LLMConnectionError(LLMError):
    """网络/连接失败（可重试）。"""

    code = "connection_error"


class LLMRateLimitError(LLMError):
    """上游限流（429；可重试，退避后）。"""

    code = "rate_limited"


class LLMUpstreamError(LLMError):
    """上游 5xx 或其它非预期状态（5xx 可重试；4xx 其它不重试）。"""

    code = "upstream_error"


class LLMUnavailableError(LLMError):
    """Provider 不可用（全局/单 provider 已禁用，或缺少必需凭证）。"""

    code = "unavailable"


class LLMInvalidResponseError(LLMError):
    """响应非法（结构不符 / 非法 JSON，尤其结构化 JSON 模式下）。"""

    code = "invalid_response"


class LLMBudgetExceededError(LLMError):
    """成本超出上限（单次请求或按组织累计；调用被拒绝）。"""

    code = "budget_exceeded"


class LLMInputTooLargeError(LLMError):
    """输入（prompt）超过字符上限；调用被拒绝（防 prompt 膨胀/成本放大/超上下文）。"""

    code = "input_too_large"


__all__ = [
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
    "LLMInputTooLargeError",
]
