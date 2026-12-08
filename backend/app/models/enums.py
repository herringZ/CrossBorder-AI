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
    API_KEY = "api_key"


class OAuthStateStatus(str, enum.Enum):
    PENDING = "pending"
    CONSUMED = "consumed"
    EXPIRED = "expired"


class AppCredentialMode(str, enum.Enum):
    """平台应用凭证模式（P2.13 凭证产品化）。"""
    PLATFORM_MANAGED = "platform_managed"
    ORGANIZATION_MANAGED = "organization_managed"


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


# --- P2.10-06 Agent Runtime：会话 / 消息 / 执行记录 ---


class AgentMessageRole(str, enum.Enum):
    """会话消息角色（user 提问 / assistant 回答 / system / tool 结果引用）。"""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"


class AgentExecutionStatus(str, enum.Enum):
    """一次 NL 查询执行的结果状态。

    - SUCCESS：工具执行成功且 LLM 组织成功（或无需 LLM）。
    - DEGRADED：工具成功但 LLM 不可用，仅返回后端数据（真实模型联调 = NOT VERIFIED）。
    - REJECTED：参数越权/非法（如跨 org 店铺）被服务端拒绝，无数据返回。
    - FAILED：工具执行失败（错误以安全 code 记录）。
    """

    SUCCESS = "success"
    DEGRADED = "degraded"
    REJECTED = "rejected"
    FAILED = "failed"


# --- P2.10-07 运营建议 / 待办 ---


class OperationSuggestionStatus(str, enum.Enum):
    """运营建议状态机（**只记录决策，绝不执行任何业务写操作**）。

    PENDING -> ACCEPTED / DISMISSED
    ACCEPTED -> COMPLETED / DISMISSED
    DISMISSED / COMPLETED 为终态；允许 reopen 回到 PENDING（人工纠错）。
    """

    PENDING = "pending"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"
    COMPLETED = "completed"


class SuggestionPriority(str, enum.Enum):
    """建议优先级（映射分析结论严重度）。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


# --- P2.10-08 定时日报 / 周报 ---


class ReportType(str, enum.Enum):
    DAILY = "daily"
    WEEKLY = "weekly"


class ReportStatus(str, enum.Enum):
    """报告状态。

    - PENDING：已登记待生成。
    - GENERATING：生成中。
    - READY：生成完成（含数据与结论）。
    - FAILED：生成失败（error_code 记录，可重试）。
    - STALE：**无成功同步/数据过期，报告标记过期，绝不伪造数据**。
    """

    PENDING = "pending"
    GENERATING = "generating"
    READY = "ready"
    FAILED = "failed"
    STALE = "stale"


class ReportTrigger(str, enum.Enum):
    """报告触发来源。"""

    SCHEDULED = "scheduled"
    MANUAL = "manual"
    REGENERATE = "regenerate"
