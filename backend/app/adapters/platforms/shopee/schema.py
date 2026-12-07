"""Shopee 响应包络 / 字段结构校验（真实 HTTP 客户端使用）。

官方响应统一包络（《API calls》）::

    {"error": "", "message": "", "warning": ..., "request_id": "...", "response": {...}}

校验目标（防御上游返回非预期结构，fail-closed 抛 ``SchemaValidationError``）：

1. 包络必须是 JSON 对象；``error``/``message``/``warning`` 为字符串（字符串化容错）；
2. ``response`` 必须是对象（缺失按 ``{}``，非对象报错）；
3. 对已知 API 的列表型字段做**存在即类型**校验（缺字段不报错，避免因官方可选字段差异误伤）。

本模块不含任何 Secret / PII；仅做结构校验与归一。
"""
from __future__ import annotations

from typing import Any

from .exceptions import SchemaValidationError

#: 校验规则版本（结构变更时递增，便于排查）。
SCHEMA_VERSION = "shopee_v2_envelope_1"

#: 已知 API 的响应列表字段类型（仅"存在则校验类型"，缺省不报错）。
_RESPONSE_SCHEMA: dict[str, dict[str, type]] = {
    "/api/v2/shop/get_shop_info": {},
    "/api/v2/product/get_item_list": {"item": list},
    "/api/v2/product/get_item_base_info": {"item_list": list},
    "/api/v2/product/get_item_extra_info": {"item_list": list},
    "/api/v2/product/get_model_list": {"model": list, "tier_variation": list},
    "/api/v2/order/get_order_list": {"order_list": list},
    "/api/v2/order/get_order_detail": {"order_list": list},
    "/api/v2/order/get_shipment_list": {"shipment_list": list},
}


def _as_str(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def validate_envelope(
    payload: Any,
    *,
    api_name: str,
    default_request_id: str | None = None,
) -> dict[str, Any]:
    """校验并归一官方响应包络，返回规范化 dict。

    返回键：``error / message / warning / request_id / response``。
    结构非法时抛 ``SchemaValidationError``（继承 ``UpstreamError``，不可重试）。
    """
    if not isinstance(payload, dict):
        raise SchemaValidationError(
            "响应包络非 JSON 对象", api_name=api_name, request_id=default_request_id
        )

    error_raw = payload.get("error", "")
    if error_raw is not None and not isinstance(error_raw, str):
        # 官方 error 正常为字符串；非字符串视为结构异常（不猜测）
        raise SchemaValidationError(
            "响应 error 字段类型非法",
            api_name=api_name,
            request_id=payload.get("request_id") or default_request_id,
        )

    warning_raw = payload.get("warning")
    response = payload.get("response")
    if response is None:
        response = {}
    if not isinstance(response, dict):
        raise SchemaValidationError(
            "响应 response 字段非对象",
            api_name=api_name,
            request_id=payload.get("request_id") or default_request_id,
        )

    return {
        "error": _as_str(error_raw),
        "message": _as_str(payload.get("message")),
        "warning": None if warning_raw is None else _as_str(warning_raw),
        "request_id": payload.get("request_id") or default_request_id,
        "response": response,
    }


def validate_response_schema(
    api_path: str,
    response: dict[str, Any],
    *,
    api_name: str | None = None,
) -> None:
    """对已知 API 的响应字段做"存在即类型"校验（缺字段不报错）。"""
    spec = _RESPONSE_SCHEMA.get(api_path)
    if not spec:
        return
    for key, expected_type in spec.items():
        if key in response and not isinstance(response[key], expected_type):
            raise SchemaValidationError(
                f"响应字段 {key!r} 类型应为 {expected_type.__name__}",
                api_name=api_name or api_path,
            )


__all__ = ["SCHEMA_VERSION", "validate_envelope", "validate_response_schema"]
