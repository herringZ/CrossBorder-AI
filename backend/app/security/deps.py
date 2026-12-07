"""FastAPI 认证/授权依赖（SEC-1：每请求实时成员校验）。"""
from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.security.context import set_current_tenant_context
from app.security.errors import AuthenticationError
from app.security.membership import TokenIdentity, resolve_tenant_context
from app.security.tenant import TenantAccessError, TenantContext


async def get_tenant_context(request: Request, db: Session = Depends(get_db)) -> TenantContext:
    """解析身份并**实时校验成员关系**，返回权威 TenantContext。

    - 缺失身份（未认证）→ 401
    - 成员不存在/禁用/退组/角色无效/组织非激活 → 403
    - 组织不存在 → 404（OrganizationNotFoundError 处理器）
    - 携带 ``dev`` 的 token（MCP 换发用户 JWT）→ 逐请求校验设备 active/未过期/未锁定（即时撤销）
    - org/role 以 DB 实时结果为准，忽略客户端 X-Organization-Id。
    """
    identity: TokenIdentity | None = getattr(request.state, "token_identity", None)
    if identity is None:
        raise AuthenticationError("缺少认证上下文")
    # P2.7-001：带 dev 的用户 JWT 需逐请求校验设备状态（撤销/过期即时生效）。
    if identity.device_id is not None:
        from app.services.identity_service import validate_device_for_token

        validate_device_for_token(db, identity.device_id, identity.user_id)
    context = resolve_tenant_context(db, identity)
    request.state.tenant_context = context
    set_current_tenant_context(context)
    return context


def require_role(*roles: str):
    """依赖工厂：要求当前角色属于给定集合，否则 403。"""

    def _dependency(
        ctx: TenantContext = Depends(get_tenant_context),
    ) -> TenantContext:
        if ctx.role not in roles:
            raise TenantAccessError(f"需要角色 {roles}，当前角色 {ctx.role}")
        return ctx

    return _dependency
