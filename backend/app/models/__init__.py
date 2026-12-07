"""领域模型包。

导入所有模型，确保其注册到 ``Base.metadata``（Alembic autogenerate 依赖）。
"""
from __future__ import annotations

from app.models.agent_task import AgentTask
from app.models.approval import ApprovalRequest
from app.models.audit import AuditLog
from app.models.auth_credentials import (
    AuthRefreshToken,
    MembershipInvite,
    PasswordResetToken,
)
from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.device import Device, DevicePairingCode
from app.models.inventory_threshold import InventoryThreshold
from app.models.enums import (
    AccountStatus,
    AccountType,
    ActivationStatus,
    AgentTaskStatus,
    ApprovalStatus,
    AuditResult,
    CredentialType,
    DevicePlatform,
    DeviceStatus,
    DsrAction,
    DsrStatus,
    LicenseStatus,
    MemberRole,
    MemberStatus,
    MembershipInviteStatus,
    OAuthStateStatus,
    OrganizationStatus,
    PIIStatus,
    PairingCodeStatus,
    Platform,
    ShopType,
    StoreStatus,
    SyncJobStatus,
    SyncJobType,
    SyncResource,
)
from app.models.license import License, LicenseActivation
from app.models.oauth import OAuthState
from app.models.organization import Organization, OrganizationMember
from app.models.pii import OrderBuyerPII
from app.models.pii_dsr import PiiDsrRequest
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.sync import SyncCursor, SyncJob
from app.models.sync_config import SyncConfig
from app.models.user import User

__all__ = [
    "User",
    "Organization",
    "OrganizationMember",
    "License",
    "LicenseActivation",
    "Store",
    "PlatformAccount",
    "PlatformCredential",
    "OAuthState",
    "SyncJob",
    "SyncCursor",
    "SyncConfig",
    "CatalogProduct",
    "CatalogProductSku",
    "CatalogOrder",
    "CatalogOrderItem",
    "CatalogInventory",
    "InventoryThreshold",
    "AgentTask",
    "AuditLog",
    "ApprovalRequest",
    "OrderBuyerPII",
    "PiiDsrRequest",
    "Device",
    "DevicePairingCode",
    "MembershipInvite",
    "AuthRefreshToken",
    "PasswordResetToken",
    # enums
    "DeviceStatus",
    "DevicePlatform",
    "PairingCodeStatus",
    "MembershipInviteStatus",
    "OrganizationStatus",
    "MemberRole",
    "MemberStatus",
    "Platform",
    "StoreStatus",
    "AccountType",
    "AccountStatus",
    "CredentialType",
    "OAuthStateStatus",
    "LicenseStatus",
    "ActivationStatus",
    "SyncResource",
    "SyncJobType",
    "SyncJobStatus",
    "AgentTaskStatus",
    "ApprovalStatus",
    "AuditResult",
    "PIIStatus",
    "ShopType",
    "DsrAction",
    "DsrStatus",
]
