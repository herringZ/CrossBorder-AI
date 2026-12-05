"""通用小工具：时间、哈希。"""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone


def utcnow() -> datetime:
    """当前 UTC 时间（naive，匹配模型 DateTime 列的存储习惯）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def sha256_hex(value: str) -> str:
    """SHA-256 十六进制小写。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hmac_sha256_hex(secret: str, value: str) -> str:
    """HMAC-SHA256(secret, value) 十六进制小写（用于 state 绑定哈希）。"""
    return hmac.new(
        secret.encode("utf-8"), value.encode("utf-8"), hashlib.sha256
    ).hexdigest()
