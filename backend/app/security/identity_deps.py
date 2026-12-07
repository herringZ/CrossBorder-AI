"""P2.7-001 身份端点认证依赖：解析「用户 JWT」或「设备凭证」主体。

- ``Authorization: Bearer <user JWT>`` → 由认证中间件解析并写入 ``request.state.token_identity``；
  本依赖从中取 user_id（org 提示仅作参考，非权威）。
- ``Authorization: Device <device_credential>`` → 本依赖用设备凭证解析设备（constant-time 哈希匹配 +
  状态/过期/锁定校验）。
- 两者都不满足 → 401（fail-closed）。
"""
from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.security.errors import AuthenticationError
from app.services.identity_service import (
    IdentitySubject,
    resolve_device_by_credential,
)


def _split_authorization(header: str | None) -> tuple[str | None, str | None]:
    if not header:
        return None, None
    parts = header.split(None, 1)
    if len(parts) != 2:
        return parts[0].lower() if parts else None, None
    return parts[0].lower(), parts[1].strip() or None


def resolve_identity_subject(
    request: Request, db: Session = Depends(get_db)
) -> IdentitySubject:
    scheme, token = _split_authorization(request.headers.get("authorization"))

    if scheme == "device":
        if not token:
            raise AuthenticationError("缺少设备凭证")
        device = resolve_device_by_credential(db, token)
        return IdentitySubject(
            user_id=int(device.user_id), auth_mode="device", device=device
        )

    # 默认按用户 JWT（Bearer）处理；中间件已验证签名/期限。
    identity = getattr(request.state, "token_identity", None)
    if identity is None or not token:
        raise AuthenticationError("缺少认证上下文")
    user = db.get(User, int(identity.user_id))
    if user is None or not user.is_active:
        raise AuthenticationError("用户无效或已停用")
    # 会话撤销（epoch）：密码修改/登出全部会话后，旧访问令牌即时失效。
    epoch = getattr(identity, "epoch", None)
    if epoch is not None and int(epoch) != int(getattr(user, "auth_epoch", 0) or 0):
        raise AuthenticationError("token 已失效（会话已撤销）")
    return IdentitySubject(
        user_id=int(identity.user_id),
        auth_mode="user",
        device=None,
        org_id=identity.org_id,
    )


def require_user_subject(
    request: Request, db: Session = Depends(get_db)
) -> IdentitySubject:
    """要求「用户 JWT」（E1/E4/E6/E7/E8 不接受设备凭证）。"""
    subject = resolve_identity_subject(request, db)
    if subject.auth_mode != "user":
        raise AuthenticationError("该端点需要用户 JWT")
    return subject


def require_identity_subject(
    request: Request, db: Session = Depends(get_db)
) -> IdentitySubject:
    """接受「用户 JWT」或「设备凭证」（E5/E9）。"""
    return resolve_identity_subject(request, db)


def require_device_subject(request: Request, db: Session = Depends(get_db)):
    """仅接受「设备凭证」（E3 `/identity/mcp/token`）。返回解析后的 Device 实体。"""
    scheme, token = _split_authorization(request.headers.get("authorization"))
    if scheme != "device" or not token:
        raise AuthenticationError("需要设备凭证（Authorization: Device <credential>）")
    return resolve_device_by_credential(db, token)
