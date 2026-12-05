"""安全相关异常类型。"""
from __future__ import annotations


class AuthenticationError(Exception):
    """认证失败（缺少/无效凭证）→ 统一映射为 HTTP 401。"""


class AuthorizationError(PermissionError):
    """授权失败（角色/权限不足）→ 统一映射为 HTTP 403。"""
