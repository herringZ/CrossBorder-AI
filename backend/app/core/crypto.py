"""对称加密工具：平台凭证（Token）在库内加密保存 + 密钥轮换支持。

- 主密钥来自环境变量 ``CREDENTIAL_ENCRYPTION_KEY``，绝不硬编码。
- 支持 ``CREDENTIAL_ENCRYPTION_OLD_KEYS``（逗号分隔）做平滑轮换：
  使用 ``MultiFernet``，加密用当前主密钥、解密可回退到旧密钥。
- 支持两种密钥输入：标准 Fernet key（32 字节 urlsafe base64），或任意口令
  （内部用 SHA-256 派生为合法 Fernet key，便于本地开发）。
- 生产环境应使用密钥管理系统下发 Fernet key，并按 ``CREDENTIAL_KEY_VERSION`` 递增轮换。
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import get_settings


class EncryptionError(RuntimeError):
    """加密/解密失败。"""


def generate_encryption_key() -> str:
    """生成一个新的 Fernet 主密钥（写入环境变量 CREDENTIAL_ENCRYPTION_KEY）。"""
    return Fernet.generate_key().decode("ascii")


def _normalize_key(raw: str) -> bytes:
    """把任意口令规范化为合法 Fernet key。"""
    candidate = raw.strip().encode("utf-8")
    try:
        Fernet(candidate)
        return candidate
    except Exception:  # noqa: BLE001 - 非标准 key，派生之
        digest = hashlib.sha256(candidate).digest()
        return base64.urlsafe_b64encode(digest)


def _key_materials() -> list[bytes]:
    settings = get_settings()
    if not settings.credential_encryption_key:
        raise EncryptionError(
            "CREDENTIAL_ENCRYPTION_KEY 未配置，拒绝加解密平台凭证"
        )
    keys = [_normalize_key(settings.credential_encryption_key)]
    raw_old = settings.credential_encryption_old_keys or ""
    for part in raw_old.split(","):
        part = part.strip()
        if part:
            keys.append(_normalize_key(part))
    return keys


def _multifernet() -> MultiFernet:
    """当前主密钥在前（加密用）、旧密钥在后（解密回退）。"""
    return MultiFernet([Fernet(k) for k in _key_materials()])


def current_key_version() -> int:
    return get_settings().credential_key_version


def encrypt(plaintext: str) -> str:
    """明文 -> 密文（Fernet token，ASCII 文本；使用当前主密钥）。"""
    return _multifernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    """密文 -> 明文（支持用旧密钥回退解密，便于轮换）。"""
    try:
        return _multifernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise EncryptionError("凭证解密失败（密钥不匹配或数据被篡改）") from exc
