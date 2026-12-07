"""Shopee Adapter 领域模型 / 值对象 / 能力枚举（契约 §1、§2）。

设计要点（ADR-0004）：
- ``ShopIdentity`` 承载 shop_id/merchant_id/region/shop_type，来源 ``get_shop_info``。
- ``AccessTokenRef`` 为**不透明令牌引用**，**不携带 token 明文**。
- ``Capability`` 为能力矩阵的键；``CapabilitySet`` 提供服务层门控（fail-closed）。
- 分页统一 ``PageResult[T]``，保留原始 ``raw`` 不改变官方语义。
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

T = TypeVar("T")


# ---------------------------------------------------------------------------
# 枚举
# ---------------------------------------------------------------------------
class ShopType(str, enum.Enum):
    LOCAL = "local"
    CROSS_BORDER = "cross_border"
    UNKNOWN = "unknown"


class Capability(str, enum.Enum):
    """能力键（ASCII，对应契约 §2.3）。

    product/order/inventory/logistics 读能力已启用（Mock）；product/inventory
    写能力保持 **DISABLED**（本批不实现真实写入，契约 §2.1/§2.3）。
    """

    PRODUCT_READ = "product.read"
    ORDER_READ = "order.read"
    INVENTORY_READ = "inventory.read"
    LOGISTICS_READ = "logistics.read"
    PRODUCT_WRITE = "product.write"      # Disabled
    INVENTORY_WRITE = "inventory.write"  # Disabled


class VerificationStatus(str, enum.Enum):
    """能力验证状态。UNVERIFIED / DISABLED 一律 fail-closed。"""

    VERIFIED = "verified"          # 有官方文档 + 真实联调通过（本批不存在）
    DOCUMENTED = "documented"      # 官方文档核实；真实调用未联调（Mock 实现）
    UNVERIFIED = "unverified"      # 无官方依据 / 站点可用性未定
    DISABLED = "disabled"          # 本批显式禁用


# ---------------------------------------------------------------------------
# 值对象
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShopIdentity:
    """店铺身份；由 get_shop_info 判定，**不猜测填充**（契约 §2.5）。"""

    shop_id: int
    merchant_id: int | None
    region: str
    shop_type: ShopType


@dataclass(frozen=True)
class AccessTokenRef:
    """不透明令牌引用：**不携带 token 明文**。

    仅以 ``credential_id`` 指向服务端凭证；真实 token 由 CredentialProvider
    在服务端内部解引用，Adapter/Agent/MCP 均拿不到明文（Brief 约束 4）。
    """

    credential_id: int

    def __repr__(self) -> str:  # 防止明文泄漏到日志
        return f"AccessTokenRef(credential_id={self.credential_id})"


@dataclass(frozen=True)
class ShopAuthorizationContext:
    """一次调用的授权上下文（契约 §1.1 / §5）。"""

    organization_id: int
    identity: ShopIdentity
    auth_type: str
    granted_app_permissions: frozenset[str]
    granted_capabilities: frozenset[Capability]
    token_ref: AccessTokenRef

    def __repr__(self) -> str:  # token_ref 已是安全 repr；这里不展开 permissions 值
        return (
            "ShopAuthorizationContext("
            f"organization_id={self.organization_id}, "
            f"shop_id={self.identity.shop_id}, "
            f"shop_type={self.identity.shop_type.value}, "
            f"token_ref={self.token_ref!r})"
        )


# ---------------------------------------------------------------------------
# 分页包络
# ---------------------------------------------------------------------------
@dataclass
class PageResult(Generic[T]):
    """统一分页包络（契约 §6.2）。

    保留原始分页字段语义：``more`` / ``next_cursor`` / ``next_offset``；
    ``raw`` 保留平台原始响应片段（不臆造/不改语义）。
    """

    items: list[T]
    more: bool = False
    next_cursor: str | None = None
    next_offset: int | None = None
    total_count: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)
