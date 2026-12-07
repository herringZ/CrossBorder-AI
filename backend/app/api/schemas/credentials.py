"""凭证管理 API 请求/响应模型（P2.8-02）。

安全：`access_token` / `refresh_token` 为**只写**字段 —— 接收后加密落库，
**绝不在任何响应 / 日志中回读明文**。模型 `repr=False` 防止意外打印泄漏。
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

#: 一年（秒）作为有效期上限，避免非法超大值。
_MAX_TTL_SECONDS = 366 * 24 * 3600


class CredentialUpsertIn(BaseModel):
    """创建/更新店铺凭证（只写）。

    - ``access_token`` 必填；``refresh_token`` 可选。
    - 后端加密保存；响应仅返回掩码安全视图，**不回读明文**。
    """

    model_config = ConfigDict(extra="forbid")

    access_token: str = Field(
        ..., min_length=1, max_length=4096, repr=False, description="店铺 access_token（只写）"
    )
    refresh_token: str | None = Field(
        default=None, min_length=1, max_length=4096, repr=False, description="refresh_token（只写，可选）"
    )
    access_expires_in: int = Field(
        default=14400, ge=1, le=_MAX_TTL_SECONDS, description="access_token 有效期（秒）"
    )
    refresh_expires_in: int = Field(
        default=2592000, ge=1, le=_MAX_TTL_SECONDS, description="refresh_token 有效期（秒）"
    )
    scopes: str | None = Field(
        default=None, max_length=500, description="授权 scope 快照（逗号分隔，如 product,order）"
    )


__all__ = ["CredentialUpsertIn"]
