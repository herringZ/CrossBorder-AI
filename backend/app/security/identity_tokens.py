"""P2.7-001 多租户身份：配对码/设备凭证的 HMAC 哈希与高熵生成工具。

安全要点：
- 配对码/设备凭证**只存 HMAC-SHA256(value, pepper)**，明文仅创建时返回一次，绝不落库。
- 校验使用 ``hmac.compare_digest`` 常量时间比较。
- 配对码使用去混淆字符集 + 高熵（≥40bit），短 TTL + 限次 + 限流防枚举/暴力。
- `user_ref` 为不透明对外标识（不可逆、稳定），不暴露内部 `users.id`。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

# 去混淆字符集（去掉 I/L/O/U/0/1），30 字符 ≈ 4.9bit/字符。
# 配对码长度 10 → 约 49bit 熵，满足 ≥40bit 且短时+限次+限流。
_PAIRING_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"


def hmac_sha256_hex(value: str, pepper: str) -> str:
    """HMAC-SHA256(value, pepper) -> hex（用于配对码/设备凭证存储）。"""
    return hmac.new(
        pepper.encode("utf-8"), value.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def constant_time_equals(a: str | None, b: str | None) -> bool:
    """常量时间比较两个字符串（None 视为不匹配）。"""
    if not a or not b:
        return False
    return hmac.compare_digest(a, b)


def generate_pairing_code(length: int = 10) -> str:
    """生成高熵配对码，形如 ``ABCDE-FGHIJ``（明文仅返回一次）。"""
    chars = [secrets.choice(_PAIRING_ALPHABET) for _ in range(length)]
    half = length // 2
    return "".join(chars[:half]) + "-" + "".join(chars[half:])


def generate_device_secret() -> str:
    """生成高熵设备凭证（43 字符 base64url，明文仅返回一次）。"""
    return secrets.token_urlsafe(32)


def _opaque(prefix: str, nbytes: int = 12) -> str:
    raw = secrets.token_bytes(nbytes)
    token = base64.b32encode(raw).decode("ascii").rstrip("=")
    return f"{prefix}{token}"


def generate_device_ref() -> str:
    """生成不透明设备对外标识，如 ``dev_XXXXXXXX``。"""
    return _opaque("dev_", 10)


def generate_code_ref() -> str:
    """生成配对码对外引用（不透明），如 ``pc_XXXXXXXX``。"""
    return _opaque("pc_", 9)


def code_display_prefix(code: str) -> str:
    """返回展示用末 4 位（不足以重建明文）。"""
    compact = code.replace("-", "")
    return compact[-4:] if len(compact) >= 4 else compact


def credential_display_prefix(secret: str) -> str:
    """返回设备凭证展示用末 4 位。"""
    return secret[-4:] if len(secret) >= 4 else secret


def user_ref_from_id(user_id: int) -> str:
    """由内部 user_id 派生稳定、不可逆的对外 ``user_ref``（不泄露主键）。"""
    digest = hashlib.sha256(f"user:{int(user_id)}".encode("utf-8")).digest()
    token = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"usr_{token[:20]}"


def new_jti() -> str:
    """生成 JWT 唯一 id（jti）。"""
    return secrets.token_urlsafe(16)


def generate_invite_ref() -> str:
    """生成不透明邀请对外引用，如 ``inv_XXXXXXXX``。"""
    return _opaque("inv_", 9)


def generate_member_ref() -> str:
    """生成不透明成员对外引用，如 ``mem_XXXXXXXX``。"""
    return _opaque("mem_", 9)


def generate_opaque_token(nbytes: int = 32) -> str:
    """生成高熵不透明令牌（邀请 / 刷新 / 重置），明文仅返回一次。"""
    return secrets.token_urlsafe(nbytes)


def token_display_prefix(token: str) -> str:
    """返回令牌展示用末 4 位（不足以重建明文）。"""
    return token[-4:] if len(token) >= 4 else token


def auth_token_pepper() -> str:
    """邀请 / 刷新 / 重置令牌 HMAC pepper（缺省回退 DEVICE_CREDENTIAL_PEPPER）。"""
    from app.core.config import get_settings

    settings = get_settings()
    pepper = settings.auth_token_pepper or settings.device_credential_pepper
    if not pepper:
        from app.security.identity_errors import IdentityConfigError

        raise IdentityConfigError("令牌 HMAC pepper 未配置")
    return str(pepper)


def hash_auth_token(token: str) -> str:
    """HMAC-SHA256(token, auth_token_pepper) -> hex（邀请 / 刷新 / 重置仅存 Hash）。"""
    return hmac_sha256_hex(token, auth_token_pepper())
