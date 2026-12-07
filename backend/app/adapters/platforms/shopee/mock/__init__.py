"""Mock Shopee 客户端（可替换，契约 §2.6）。

覆盖场景：签名、请求参数、分页、业务错误、Token 失效、限流、网络超时、重试、
不支持能力、Local/CB 差异、凭证缺失、Secret 泄露检测。

**Mock 通过 ≠ 真实联调通过**：真实 Shopee = NOT VERIFIED。所有响应带
``MOCK_*`` 标识，绝不描述为真实平台成功。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from ..client import RawResponse
from ..exceptions import RateLimitError, TransientError

_MOCK = "MOCK"


@dataclass
class MockShopeeClient:
    """内存 Mock 客户端。

    - ``calls`` 记录每次调用（api_path/method/params），供测试断言请求参数与签名。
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
        self.calls.append({"api_path": api_path, "method": method, "params": dict(params or {})})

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
