"""激活码 Hash 与生成工具。

安全约定：**激活码明文绝不落库**，数据库中只保存 HMAC-SHA256(code, pepper)。
pepper 来自环境变量 ``LICENSE_CODE_PEPPER``。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from app.core.config import get_settings

# 去除易混淆字符（0/O、1/I/L 等）
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class LicenseHashError(RuntimeError):
    """激活码 Hash 配置/计算错误。"""


def _pepper() -> bytes:
    pepper = get_settings().license_code_pepper
    if not pepper:
        raise LicenseHashError("LICENSE_CODE_PEPPER 未配置，拒绝计算激活码 Hash")
    return pepper.encode("utf-8")


def hash_activation_code(code: str) -> str:
    """激活码明文 -> 不可逆 Hash（十六进制）。"""
    normalized = (code or "").strip().upper()
    if not normalized:
        raise ValueError("激活码不能为空")
    return hmac.new(_pepper(), normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_activation_code(code: str, code_hash: str) -> bool:
    """常量时间比较校验激活码。"""
    return hmac.compare_digest(hash_activation_code(code), code_hash or "")


def generate_activation_code(prefix: str = "CBAI", groups: int = 4, group_len: int = 5) -> str:
    """生成一个可读的分组激活码（仅用于签发时一次性展示，入库只存 Hash）。"""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(groups * group_len))
    chunks = [raw[i : i + group_len] for i in range(0, len(raw), group_len)]
    return f"{prefix}-" + "-".join(chunks)
