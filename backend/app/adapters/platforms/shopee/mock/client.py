"""Mock Shopee 客户端实现（契约 §2.6 / 目录 mock/client.py）。

L2 修复：``calls`` 请求记录**不得保留明文 access_token / Authorization / Secret**。
所有被记录的请求参数在落 ``calls`` 前统一脱敏（深拷贝后改写），既满足「请求参数
可验证」（offset/page_size/item_status/时间窗等非敏感字段保留原值），又不泄露凭证。
**Mock 通过 ≠ 真实联调通过**：真实 Shopee = NOT VERIFIED。
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from ..client import RawResponse
from ..exceptions import RateLimitError, TransientError

_MOCK = "MOCK"

# 敏感键名（键名命中即整值脱敏）
_SENSITIVE_KEY = re.compile(
    r"(token|secret|authorization|api[_-]?key|partner[_-]?key|password|credential)",
    re.IGNORECASE,
)
# 查询串/文本中形如 key=value 的敏感赋值（仅脱敏值，保留键名便于调试与断言）
_SENSITIVE_ASSIGN = re.compile(
    r"(access_token|refresh_token|token|secret|partner_key|api_key|authorization)=([^&\s'\"]*)",
    re.IGNORECASE,
)
_REDACTED = "***REDACTED***"


def _redact_text(text: str) -> str:
    return _SENSITIVE_ASSIGN.sub(lambda m: f"{m.group(1)}={_REDACTED}", text)


def redact(value: Any) -> Any:
    """递归深拷贝并脱敏敏感字段（供 calls 记录使用；不改变原对象）。"""
    if isinstance(value, dict):
        return {
            k: (_REDACTED if _SENSITIVE_KEY.search(str(k)) else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _redact_text(value)
    return copy.deepcopy(value)


@dataclass
class MockShopeeClient:
    """内存 Mock 客户端。

    - ``calls`` 记录每次调用（api_path/method/**脱敏后** params），供测试断言请求参数与签名；
      明文 access_token / Secret 不会进入 ``calls``。
    - ``fail_script`` 可注入一次性错误序列，模拟限流/超时/Token 失效/业务错误。
    - ``pages`` 可按 api_path 提供分页数据。
    """

    calls: list[dict[str, Any]] = field(default_factory=list)
    # 每个 key 为 api_path，value 为「下一次调用要抛的异常类列表」的队列
    fail_script: dict[str, list[Exception]] = field(default_factory=dict)
    # 每个 api_path 的分页数据：list[list[dict]]，每页一个 list
    pages: dict[str, list[list[dict[str, Any]]]] = field(default_factory=dict)
    # 额外静态响应（api_path -> response dict）
    static: dict[str, dict[str, Any]] = field(default_factory=dict)

    # --- 内部 ---
    def _next_failure(self, api_path: str) -> Exception | None:
        q = self.fail_script.get(api_path)
        if q:
            return q.pop(0)
        return None

    # --- ShopeeClient 接口 ---
    def call(
        self, api_path: str, method: str = "GET", params: dict[str, Any] | None = None
    ) -> RawResponse:
        # L2：记录前脱敏（深拷贝，不影响真实 params 使用）
        self.calls.append(
            {"api_path": api_path, "method": method, "params": redact(dict(params or {}))}
        )

        # 注入的失败（限流/超时/Token 失效异常）——用于验证 retry / 错误传播
        injected = self._next_failure(api_path)
        if injected is not None:
            raise injected

        # 分页数据
        page_data = self.pages.get(api_path)
        if page_data is not None:
            offset = int((params or {}).get("offset", 0))
            page_size = int((params or {}).get("page_size", 20))
            # 依据 offset 计算页码
            page_index = offset // max(page_size, 1)
            if page_index < len(page_data):
                items = copy.deepcopy(page_data[page_index])
                more = page_index + 1 < len(page_data)
                return RawResponse(
                    error="",
                    request_id=f"{_MOCK}-req-{len(self.calls)}",
                    response={
                        "mock": True,
                        "item": items,
                        "has_next_page": more,
                        "next_offset": (page_index + 1) * page_size if more else 0,
                        "total_count": sum(len(p) for p in page_data),
                    },
                )
            return RawResponse(
                error="",
                request_id=f"{_MOCK}-req-{len(self.calls)}",
                response={"mock": True, "item": [], "has_next_page": False, "total_count": 0},
            )

        # 静态响应
        if api_path in self.static:
            return RawResponse(
                error="",
                request_id=f"{_MOCK}-req-{len(self.calls)}",
                response=copy.deepcopy(self.static[api_path]),
            )

        # 默认空成功
        return RawResponse(
            error="",
            request_id=f"{_MOCK}-req-{len(self.calls)}",
            response={"mock": True},
        )


# 便捷异常工厂
def rate_limit(msg: str = "mock rate limited", retry_after: float | None = 0.01) -> RateLimitError:
    return RateLimitError(msg, retry_after=retry_after, api_name="mock")


def transient(msg: str = "mock timeout") -> TransientError:
    return TransientError(msg, api_name="mock")


__all__ = ["MockShopeeClient", "rate_limit", "transient", "redact"]
