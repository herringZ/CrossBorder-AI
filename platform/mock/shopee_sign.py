"""Shopee Open API v2 签名工具（纯本地实现，不联网）。

签名规则来自 Shopee Open Platform 官方文档《API calls》:
    base_string = 见 build_base_string 的三类拼接规则
    sign = HMAC-SHA256(partner_key, base_string) 的十六进制小写

三个 API 类型的 base string 顺序（严格）：
    Shop     : partner_id + api_path + timestamp + access_token + shop_id
    Merchant : partner_id + api_path + timestamp + access_token + merchant_id
    Public   : partner_id + api_path + timestamp

本模块只做签名计算，不发任何网络请求；所有 key / token 均为调用方传入。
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
    """按官方规则拼接 base string（path 不含 host）。"""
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
    raise ValueError(f"未知 api_type: {api_type!r}（应为 shop/merchant/public）")


def sign(partner_key: str, base_string: str) -> str:
    """HMAC-SHA256(partner_key, base_string) -> 十六进制小写字符串。"""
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
    """生成带签名的 query string（不含 host、不含 path）。

    返回形如：`partner_id=..&timestamp=..&sign=..&access_token=..&shop_id=..&<extra>`。
    `extra` 为业务请求参数（如 page_size、item_id_list 等）。
    """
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


def build_signed_url(
    host: str,
    api_type: str,
    partner_id: int,
    partner_key: str,
    path: str,
    **kwargs,
) -> str:
    """生成完整请求 URL。host 例：https://partner.shopeemobile.com（生产）/ 沙箱域名。"""
    return host.rstrip("/") + path + "?" + build_signed_query(
        api_type, partner_id, partner_key, path, **kwargs
    )


if __name__ == "__main__":  # 简易手动演示（占位值，非真实凭证）
    demo = build_signed_url(
        "https://partner.shopeemobile.com",
        SHOP,
        partner_id=123456,
        partner_key="MOCK_PARTNER_KEY_DO_NOT_USE",
        path="/api/v2/shop/get_shop_info",
        access_token="MOCK_ACCESS_TOKEN",
        shop_id=1234567,
        timestamp=1655714431,
    )
    print(demo)
