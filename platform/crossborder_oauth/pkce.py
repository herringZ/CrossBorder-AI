"""PKCE 支持性核实（结论：Shopee 官方授权文档未明确，标记「待验证」）。

核实方式：检索 Shopee Open Platform 官方文档
- 授权文档《Authorization and Authentication》: https://open.shopee.com/developer-guide/20
- v2 API 参考（token/get、access_token/get 等）
在官方正文与参数中**未出现** ``PKCE`` / ``code_challenge`` / ``code_challenge_method`` /
``code_verifier`` 等字样，授权链接参数仅为 partner_id / auth_type / redirect_uri /
response_type / state。

因此**不能假设 Shopee 支持 PKCE**。本模块提供生成能力以备将来核实后启用，但默认不启用，
结论与依据显式记录，供审计。
"""
from __future__ import annotations

import base64
import hashlib
import secrets

SHOPEE_PKCE_DOC_URL = "https://open.shopee.com/developer-guide/20"
SHOPEE_API_CALLS_DOC_URL = "https://open.shopee.com/developer-guide/16"

# 官方是否支持 PKCE 的核实状态（unverified = 官方文档未明确）
PKCE_SUPPORT_STATUS = "unverified"


def shopee_pkce_support() -> dict:
    """返回 PKCE 支持性核实结论（不臆断）。"""
    return {
        "status": PKCE_SUPPORT_STATUS,
        "official_url": SHOPEE_PKCE_DOC_URL,
        "searched": ["Authorization and Authentication", "API calls", "v2 auth token APIs"],
        "found": False,
        "note": (
            "官方授权文档与 v2 API 参考未提及 PKCE / code_challenge / code_verifier；"
            "不得假设支持，标记待验证；默认不启用 PKCE。"
        ),
    }


def generate_pkce_pair() -> dict[str, str]:
    """生成 PKCE verifier/challenge（S256）。仅在官方确认支持后再启用。"""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return {
        "code_verifier": verifier,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
