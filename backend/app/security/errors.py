"""安全相关异常类型。"""
from __future__ import annotations


class AuthenticationError(Exception):
    """认证失败（缺少/无效凭证）→ 统一映射为 HTTP 401。"""


class AuthorizationError(PermissionError):
    """授权失败（角色/权限不足）→ 统一映射为 HTTP 403。"""


class AuditFailedError(RuntimeError):
    """审计写入失败（fail-closed）→ 统一映射为 HTTP 503 audit_failed。

    敏感操作（PII 导出/删除）必须在审计成功后执行；审计失败时拒绝执行 PII 操作。
    """
