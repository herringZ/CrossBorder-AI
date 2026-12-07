"""Shopee Adapter 错误模型（契约 §7）。

所有异常**绝不携带明文 Secret / token / PII**；只带非敏感的元数据
（api_name / code / request_id / 归一化 message）。
"""
from __future__ import annotations


class ShopeeAdapterError(Exception):
    """Adapter 错误基类。

    字段刻意只含**非敏感**信息：``api_name`` / ``code`` / ``request_id`` /
    ``message``。绝不放入 token / secret / 买家 PII。
    """

    code: str = "adapter_error"

    def __init__(
        self,
        message: str = "",
        *,
        api_name: str | None = None,
        request_id: str | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.api_name = api_name
        self.request_id = request_id
        if code is not None:
            self.code = code

    def to_dict(self) -> dict:
        return {
            "error": self.__class__.__name__,
            "code": self.code,
            "api_name": self.api_name,
            "request_id": self.request_id,
            "message": self.message,
        }


class AuthenticationError(ShopeeAdapterError):
    """token 缺失/失效。"""

    code = "authentication_error"


class PermissionDeniedError(ShopeeAdapterError):
    """App 无该 API 权限（Console 未获批）。"""

    code = "permission_denied"


class CapabilityNotSupportedError(ShopeeAdapterError):
    """能力不被该店铺类型/站点支持，或已被禁用（fail-closed）。"""

    code = "capability_not_supported"


class CapabilityRequiresApprovalError(ShopeeAdapterError):
    """能力需额外审批（如订单 PII）但未获批。"""

    code = "capability_requires_approval"


class ValidationError(ShopeeAdapterError):
    """参数不合法（本地前置校验）。"""

    code = "validation_error"


class NotFoundError(ShopeeAdapterError):
    """资源不存在。"""

    code = "not_found"


class RateLimitError(ShopeeAdapterError):
    """限流。可退避重试（retry_after 官方未公布 -> UNVERIFIED）。"""

    code = "rate_limit"

    def __init__(self, message: str = "", *, retry_after: float | None = None, **kw) -> None:
        super().__init__(message, **kw)
        self.retry_after = retry_after


class TransientError(ShopeeAdapterError):
    """可重试的上游抖动（超时 / 5xx）。"""

    code = "transient_error"


class UpstreamError(ShopeeAdapterError):
    """其他上游错误。"""

    code = "upstream_error"


class SchemaValidationError(UpstreamError):
    """上游响应结构不符合约定（包络 / 已知字段类型校验失败）。

    属于"上游返回了预期之外的结构"，**不可重试**（fail-closed），与参数本地校验
    ``ValidationError`` 区分：后者是调用方入参不合法。
    """

    code = "schema_validation_error"


class PartialFailureError(ShopeeAdapterError):
    """批量部分失败（保留 success_list / failure_list）。"""

    code = "partial_failure"

    def __init__(self, message: str = "", *, success_list=None, failure_list=None, **kw) -> None:
        super().__init__(message, **kw)
        self.success_list = success_list or []
        self.failure_list = failure_list or []


class CredentialMissingError(AuthenticationError):
    """凭证缺失（未授权 / 未配置）。"""

    code = "credential_missing"
