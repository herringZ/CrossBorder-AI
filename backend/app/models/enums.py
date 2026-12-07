"""领域枚举定义（与数据库 VARCHAR 列映射，未使用 MySQL 原生 ENUM）。"""
from __future__ import annotations

import enum

from sqlalchemy import Enum as SAEnum


def sa_enum(enum_cls: type[enum.Enum], length: int = 32) -> SAEnum:
    """构造保存“值”而非“名”的非原生枚举列类型。

    native_enum=False -> VARCHAR；create_constraint=False -> 不生成 CHECK，
    便于后续扩展取值而不必改表（业务层仍受枚举约束）。
    """
    return SAEnum(
        enum_cls,
        native_enum=False,
        length=length,
        create_constraint=False,
        values_callable=lambda e: [m.value for m in e],
    )


class OrganizationStatus(str, enum.Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class MemberRole(str, enum.Enum):
    OWNER = "owner"
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class MemberStatus(str, enum.Enum):
    INVITED = "invited"
    ACTIVE = "active"
    DISABLED = "disabled"


class Platform(str, enum.Enum):
    SHOPEE = "shopee"


class StoreStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    UNAUTHORIZED = "unauthorized"
    # P2.6-002-03 店铺授权状态机
    AUTHORIZING = "authorizing"
    AUTHORIZED = "authorized"
    EXPIRED = "expired"
    REVOKED = "revoked"


class AccountType(str, enum.Enum):
    SHOP = "shop"
    MERCHANT = "merchant"
    PARTNER = "partner"


class AccountStatus(str, enum.Enum):
    CONNECTED = "connected"
    EXPIRED = "expired"
    INVALID = "invalid"
    REVOKED = "revoked"


class CredentialType(str, enum.Enum):
    ACCESS_TOKEN = "access_token"
    REFRESH_TOKEN = "refresh_token"


class OAuthStateStatus(str, enum.Enum):
    PENDING = "pending"
    CONSUMED = "consumed"
    EXPIRED = "expired"


class LicenseStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


class ActivationStatus(str, enum.Enum):
    ACTIVE = "active"
    REVOKED = "revoked"


class SyncResource(str, enum.Enum):
    SHOP = "shop"
    PRODUCTS = "products"
    ORDERS = "orders"
    INVENTORY = "inventory"


class SyncJobType(str, enum.Enum):
    FULL = "full"
    INCREMENTAL = "incremental"


class SyncJobStatus(str, enum.Enum):
    """同步任务状态（P2.8-03）。

    - PENDING：已创建、等待执行（服务端创建，租户绑定 org/store/platform/sync_type）。
    - RUNNING：执行中。
    - SUCCESS：全部资源同步成功。
    - PARTIAL_SUCCESS：部分成功（如某一资源失败、或触达范围/分页上限被截断）。
    - FAILED：失败（凭证/店铺归属校验失败、上游不可用、超时等）。
    - CANCELLED：被用户取消（终态）。
    """

    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentTaskStatus(str, enum.Enum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class AuditResult(str, enum.Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class DsrAction(str, enum.Enum):
    """P2.6-003 PII 数据主体请求动作。"""

    EXPORT = "export"
    DELETE = "delete"


class DsrStatus(str, enum.Enum):
    """P2.6-003 PII DSR 请求状态机（终态不可变）。

    pending -> approved -> executing -> completed / failed
    pending/approved -> cancelled；pending/approved -> expired（超时）
    """

    PENDING = "pending"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class PIIStatus(str, enum.Enum):
    ACTIVE = "active"
    DEIDENTIFIED = "deidentified"
    PURGED = "purged"


class ShopType(str, enum.Enum):
    """店铺经营形态（P2.6-002）。"""

    LOCAL = "local"
    CROSS_BORDER = "cross_border"
    UNKNOWN = "unknown"  # 默认/未知；现有数据迁移一律回填 unknown，禁止猜测


# --- P2.7-001 多租户身份：设备配对 ---


class DeviceStatus(str, enum.Enum):
    """设备凭证状态。"""

    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"


class DevicePlatform(str, enum.Enum):
    """设备平台类型（对 Agent 只暴露枚举，不含内部标识）。"""

    DSH = "dsh"
    CLI = "cli"
    WEB = "web"
    OTHER = "other"


class PairingCodeStatus(str, enum.Enum):
    """设备配对码状态机（一次性、短时）。"""

    PENDING = "pending"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    REVOKED = "revoked"


# --- P2.8-01 Web 身份生产化：组织成员邀请 ---


class MembershipInviteStatus(str, enum.Enum):
    """组织成员邀请令牌状态机（一次性、短时、仅存 Hash）。"""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"
