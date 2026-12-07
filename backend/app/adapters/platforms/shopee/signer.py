"""Shopee Open API v2 签名（契约 §5 / SHOPEE_INTEGRATION）。

签名规则（官方《API calls》）：
    base_string:
      Shop     : partner_id + api_path + timestamp + access_token + shop_id
      Merchant : partner_id + api_path + timestamp + access_token + merchant_id
      Public   : partner_id + api_path + timestamp
    sign = HMAC-SHA256(partner_key, base_string) 十六进制小写

本模块仅做本地签名计算，**不发网络请求**；partner_key / access_token 均由
调用方（服务端内部）传入，绝不落日志/响应。Adapter DTO 只暴露签名后的 query。
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional
from urllib.parse import urlencode

SHOP = "shop"
MERCHANT = "merchant"
PUBLIC = "public"


def build_base_string(
    api_type: str,
    partner_id: int,
    path: str,
    timestamp: int,
    access_token: Optional[str] = None,
    shop_id: Optional[int] = None,
    merchant_id: Optional[int] = None,
) -> str:
    t = api_type.lower()
    if t == SHOP:
        if access_token is None or shop_id is None:
            raise ValueError("Shop API 需要 access_token 与 shop_id")
        return f"{partner_id}{path}{timestamp}{access_token}{shop_id}"
    if t == MERCHANT:
        if access_token is None or merchant_id is None:
            raise ValueError("Merchant API 需要 access_token 与 merchant_id")
        return f"{partner_id}{path}{timestamp}{access_token}{merchant_id}"
    if t == PUBLIC:
        return f"{partner_id}{path}{timestamp}"
    raise ValueError(f"未知 api_type: {api_type!r}")


def sign(partner_key: str, base_string: str) -> str:
    return hmac.new(
        partner_key.encode("utf-8"),
        base_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def build_signed_query(
    api_type: str,
    partner_id: int,
    partner_key: str,
    path: str,
    access_token: Optional[str] = None,
    shop_id: Optional[int] = None,
    merchant_id: Optional[int] = None,
    timestamp: Optional[int] = None,
    extra: Optional[dict] = None,
) -> str:
    ts = int(timestamp if timestamp is not None else time.time())
    base = build_base_string(
        api_type, partner_id, path, ts,
        access_token=access_token, shop_id=shop_id, merchant_id=merchant_id,
    )
    s = sign(partner_key, base)
    params: list[tuple[str, object]] = [("partner_id", partner_id), ("timestamp", ts), ("sign", s)]
    t = api_type.lower()
    if t == SHOP:
        params.append(("access_token", access_token))
        params.append(("shop_id", shop_id))
    elif t == MERCHANT:
        params.append(("access_token", access_token))
        params.append(("merchant_id", merchant_id))
    if extra:
        for k, v in extra.items():
            params.append((k, v))
    return urlencode(params)
