"""密码哈希（stdlib scrypt，无外部依赖）。

格式：``scrypt$<n>$<r>$<p>$<b64salt>$<b64hash>``
- 每用户随机 salt（16 字节），常量时间比较（``hmac.compare_digest``）。
- scrypt 参数默认 N=2^14, r=8, p=1, dklen=64（内存约 16MB/次，平衡安全与测试耗时）。
- 绝不记录/返回明文密码；``verify_password`` 对格式异常返回 False（fail-closed）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 64
_SALT_BYTES = 16
_MAXMEM = 64 * 1024 * 1024


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def hash_password(password: str) -> str:
    """生成密码哈希（scrypt + 随机 salt）。"""
    if not isinstance(password, str):
        raise ValueError("password 必须为字符串")
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
        maxmem=_MAXMEM,
    )
    return (
        f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}"
        f"${_b64e(salt)}${_b64e(derived)}"
    )


def verify_password(password: str, stored: str | None) -> bool:
    """校验密码；格式异常/空值一律返回 False（不抛异常，永不回显明文）。"""
    if not password or not stored:
        return False
    try:
        algorithm, n_s, r_s, p_s, salt_b64, hash_b64 = stored.split("$")
        if algorithm != "scrypt":
            return False
        salt = _b64d(salt_b64)
        expected = _b64d(hash_b64)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
            maxmem=_MAXMEM,
        )
    except Exception:  # noqa: BLE001 - 任意解析/参数异常均视为校验失败
        return False
    return hmac.compare_digest(derived, expected)
