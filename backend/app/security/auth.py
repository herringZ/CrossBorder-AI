"""认证：Bearer Token -> TenantContext。

组织（organization_id）**只从服务端校验后的 token claims 读取**，
绝不接受客户端传入的 org_id 参数/请求头，避免越权。
"""
from __future__ import annotations

from app.core.config import get_settings
from app.security.errors import AuthenticationError
from app.security.jwt import JWTError, decode_hs256
from app.security.membership import TokenIdentity
from app.security.tenant import TenantContext

_ORG_CLAIM_KEYS = ("org", "organization_id", "org_id")


def _coerce_int(value, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise AuthenticationError(f"token 中 {field} 非法: {value!r}") from exc


def tenant_context_from_claims(claims: dict) -> TenantContext:
    """从 JWT claims 构造 TenantContext（organization_id 必备）。"""
    org_value = None
    for key in _ORG_CLAIM_KEYS:
        if claims.get(key) is not None:
            org_value = claims[key]
            break
    if org_value is None:
        raise AuthenticationError("token 缺少 organization 归属")

    user_id = None
    if claims.get("sub") is not None:
        user_id = _coerce_int(claims["sub"], "sub")
    role = claims.get("role")
    return TenantContext(
        organization_id=_coerce_int(org_value, "organization_id"),
        user_id=user_id,
        role=role if isinstance(role, str) else None,
    )


def authenticate_bearer_token(token: str) -> TenantContext:
    """校验 Bearer JWT 并返回租户上下文（fail-closed）。"""
    settings = get_settings()
    if not settings.auth_enabled:
        raise AuthenticationError("认证已关闭")
    if not settings.auth_jwt_secret:
        raise AuthenticationError("服务端未配置 AUTH_JWT_SECRET，拒绝认证")
    try:
        claims = decode_hs256(
            token,
            settings.auth_jwt_secret,
            algorithm=settings.auth_jwt_algorithm,
            leeway=settings.auth_leeway_seconds,
            issuer=settings.auth_jwt_issuer,
            audience=settings.auth_jwt_audience,
        )
    except JWTError as exc:
        raise AuthenticationError(str(exc)) from exc
    return tenant_context_from_claims(claims)


def extract_bearer_token(authorization: str | None) -> str | None:
    """从 Authorization 头提取 Bearer token；非 Bearer 返回 None。"""
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        token = parts[1].strip()
        return token or None
    return None


def decode_token_identity(token: str) -> TokenIdentity:
    """校验 Bearer JWT 并返回**身份**（仅 user_id 可信；org/role 为提示）。

    真正的 org/role 由 SEC-1 成员实时校验（app.security.membership）从 DB 解析。
    """
    settings = get_settings()
    if not settings.auth_enabled:
        raise AuthenticationError("认证已关闭")
    if not settings.auth_jwt_secret:
        raise AuthenticationError("服务端未配置 AUTH_JWT_SECRET，拒绝认证")
    try:
        claims = decode_hs256(
            token,
            settings.auth_jwt_secret,
            algorithm=settings.auth_jwt_algorithm,
            leeway=settings.auth_leeway_seconds,
            issuer=settings.auth_jwt_issuer,
            audience=settings.auth_jwt_audience,
        )
    except JWTError as exc:
        raise AuthenticationError(str(exc)) from exc

    if claims.get("sub") is None:
        raise AuthenticationError("token 缺少 user_id(sub)")
    user_id = _coerce_int(claims["sub"], "sub")

    org_value = None
    for key in _ORG_CLAIM_KEYS:
        if claims.get(key) is not None:
            org_value = claims[key]
            break
    org_id = _coerce_int(org_value, "organization_id") if org_value is not None else None
    role = claims.get("role")
    device_value = claims.get("dev")
    device_id = _coerce_int(device_value, "dev") if device_value is not None else None
    return TokenIdentity(
        user_id=user_id,
        org_id=org_id,
        role=role if isinstance(role, str) else None,
        device_id=device_id,
    )
