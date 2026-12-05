"""多租户服务端权限校验基类。

原则：所有租户数据访问必须经过此层的上下文校验，**绝不信任客户端传入的 org_id**。
- ``TenantContext`` 由认证中间件/服务端根据登录态构造。
- ``TenantScopedRepository`` 为业务 Repository 的基类，自动给查询加租户过滤，
  并在写入前校验归属租户，防止跨租户读写（IDOR/越权）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session


class TenantAccessError(PermissionError):
    """跨租户访问被拒绝。"""


@dataclass(frozen=True)
class TenantContext:
    """请求级租户与身份上下文（由服务端认证后构造）。"""

    organization_id: int
    user_id: int | None = None
    role: str | None = None


def assert_tenant_access(context: TenantContext, obj: Any) -> None:
    """断言对象属于当前租户，否则抛出异常。"""
    obj_org = getattr(obj, "organization_id", None)
    if obj_org is None:
        raise TenantAccessError("对象不属于任何租户，禁止按租户访问")
    if int(obj_org) != int(context.organization_id):
        raise TenantAccessError("跨租户访问被拒绝")


class TenantScopedRepository:
    """服务端强制租户隔离的 Repository 基类（基础设施，非业务逻辑）。

    子类只需声明 ``model``，即可获得默认按 organization_id 过滤的读写能力。
    """

    model: type

    def __init__(self, session: Session, context: TenantContext) -> None:
        if context.organization_id is None:
            raise TenantAccessError("缺少租户上下文")
        self.session = session
        self.context = context

    def _base_stmt(self):
        return select(self.model).where(
            self.model.organization_id == self.context.organization_id
        )

    def list(self) -> list[Any]:
        return list(self.session.execute(self._base_stmt()).scalars().all())

    def get(self, pk: Any) -> Any | None:
        """按主键取对象，并做租户归属校验。

        - 不存在 -> 返回 None（调用方转 404）
        - 存在但属于其它租户 -> 抛 TenantAccessError（映射 403，可与 404 区分）
        """
        obj = self.session.get(self.model, pk)
        if obj is not None:
            assert_tenant_access(self.context, obj)
        return obj

    def get_scoped(self, pk: Any) -> Any | None:
        """仅在本租户范围内按主键查询；跨租户/不存在都返回 None（用于 404 语义）。"""
        stmt = self._base_stmt().where(self.model.id == pk)
        return self.session.execute(stmt).scalar_one_or_none()

    def add(self, obj: Any) -> Any:
        if getattr(obj, "organization_id", None) is None:
            obj.organization_id = self.context.organization_id
        assert_tenant_access(self.context, obj)
        self.session.add(obj)
        return obj

    def require_role(self, *roles: str) -> None:
        if self.context.role not in roles:
            raise TenantAccessError(
                f"需要角色 {roles}，当前角色 {self.context.role}"
            )
