"""JWT(HS256) 编解码（仅用标准库，避免引入外部依赖）。

阶段 1 采用 HS256 对称签名（共享密钥来自环境变量 AUTH_JWT_SECRET）。
如需 RS256/ES256 或完整 JWT 规范支持，应引入 PyJWT/python-jose —— 属新增依赖，
由环境维护任务处理，不在本任务擅自改动 requirements。

安全要点：
- 拒绝 alg=none / 非预期算法；
- 签名使用 hmac.compare_digest 常量时间比较；
- 校验 exp / nbf / iat 与可选 iss / aud。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Iterable
from typing import Any

from app.security.errors import AuthenticationError

SUPPORTED_ALGORITHM = "HS256"


class JWTError(AuthenticationError):
    """JWT 解析/校验失败。"""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding)
    except Exception as exc:  # noqa: BLE001
        raise JWTError("非法的 base64url 编码") from exc


def _sign(signing_input: bytes, secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()


def encode_hs256(
    payload: dict[str, Any],
    secret: str,
    *,
    algorithm: str = SUPPORTED_ALGORITHM,
) -> str:
    """生成 HS256 JWT（供测试/内部签发使用）。"""
    if algorithm != SUPPORTED_ALGORITHM:
        raise JWTError(f"仅支持 {SUPPORTED_ALGORITHM}，收到 {algorithm}")
    header = {"alg": SUPPORTED_ALGORITHM, "typ": "JWT"}
    segments = [
        _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8")),
        _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")),
    ]
    signing_input = ".".join(segments).encode("ascii")
    signature = _b64url_encode(_sign(signing_input, secret))
    return f"{segments[0]}.{segments[1]}.{signature}"


def decode_hs256(
    token: str,
    secret: str,
    *,
    algorithm: str = SUPPORTED_ALGORITHM,
    leeway: int = 30,
    issuer: str | None = None,
    audience: "str | Iterable[str] | None" = None,
    now: float | None = None,
) -> dict[str, Any]:
    """校验并解码 HS256 JWT，返回 claims。失败抛 JWTError。"""
    if algorithm != SUPPORTED_ALGORITHM:
        raise JWTError(f"服务端配置算法 {algorithm} 暂无标准库实现，需引入 PyJWT")
    if not token or token.count(".") != 2:
        raise JWTError("非法的 JWT 结构")

    header_seg, payload_seg, signature_seg = token.split(".")
    try:
        header = json.loads(_b64url_decode(header_seg))
    except JWTError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise JWTError("非法的 JWT header") from exc
    if header.get("alg") != SUPPORTED_ALGORITHM:
        raise JWTError(f"不接受的算法: {header.get('alg')!r}")

    signing_input = f"{header_seg}.{payload_seg}".encode("ascii")
    expected_sig = _sign(signing_input, secret)
    actual_sig = _b64url_decode(signature_seg)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise JWTError("签名校验失败")

    try:
        claims = json.loads(_b64url_decode(payload_seg))
    except JWTError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise JWTError("非法的 JWT payload") from exc

    current = time.time() if now is None else now
    exp = claims.get("exp")
    if exp is not None and current > float(exp) + leeway:
        raise JWTError("JWT 已过期")
    nbf = claims.get("nbf")
    if nbf is not None and current + leeway < float(nbf):
        raise JWTError("JWT 尚未生效")
    iat = claims.get("iat")
    if iat is not None and current + leeway < float(iat):
        raise JWTError("JWT 签发时间异常")

    if issuer is not None and claims.get("iss") != issuer:
        raise JWTError("JWT issuer 不匹配")
    if audience is not None:
        # audience 支持单值或允许列表（逗号分隔的 AUTH_JWT_AUDIENCE 解析而来）。
        accepted = [audience] if isinstance(audience, str) else list(audience)
        accepted = [a for a in accepted if a]
        if accepted:
            aud = claims.get("aud")
            aud_list = aud if isinstance(aud, list) else [aud]
            if not any(a in aud_list for a in accepted):
                raise JWTError("JWT audience 不匹配")

    return claims
