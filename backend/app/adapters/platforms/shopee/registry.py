"""CapabilityRegistry：能力矩阵元数据 + 能力解析（契约 §2.3，ADR-0004）。

核心原则（fail-closed）：
- 每项能力的元数据：``capability / shop_type / region / required_scopes /
  required_credentials / verification_status / enabled / unsupported_reason``。
- **UNVERIFIED 或 DISABLED -> fail-closed**（不进入 granted 集）。
- **不得因 Local Shop 实现了某能力就推断 CB 支持**：每项能力按自身元数据
  （shop_type/region/verification_status/enabled）独立判定。
- Local / CB 差异由**配置元数据驱动**，不靠代码分支复制两套实现（契约 §2.5）。

能力解析 ``resolve_capabilities`` 为**纯函数**（不依赖 DB/网络），业务层只消费
``CapabilitySet``。能力元数据可扩展（附官方 URL），新增站点/能力仅改元数据。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .capabilities import CapabilitySet
from .models import Capability, ShopType, VerificationStatus

# 所有店铺类型（差异按元数据判定，不硬编码分支）。
_ALL_SHOP_TYPES = frozenset({ShopType.LOCAL, ShopType.CROSS_BORDER, ShopType.UNKNOWN})

# 需要的凭证种类（平台应用级 partner_key 用于签名；店铺级 access_token 用于 Shop API）。
CRED_PARTNER_KEY = "partner_key"
CRED_ACCESS_TOKEN = "access_token"


@dataclass(frozen=True)
class CapabilityMeta:
    """单项能力的元数据（配置即真值来源）。"""

    capability: Capability
    shop_types: frozenset[ShopType]
    regions: frozenset[str]  # 空集表示「不限站点（UNVERIFIED 站点可用性除外）」
    required_scopes: frozenset[str]
    required_credentials: frozenset[str]
    verification_status: VerificationStatus
    enabled: bool
    unsupported_reason: str | None = None
    requires_approval: bool = False  # 店铺类型支持但需额外审批（如订单 PII）
    official_url: str | None = None

    def supports_shop_type(self, shop_type: ShopType) -> bool:
        return shop_type in self.shop_types

    def supports_region(self, region: str) -> bool:
        return not self.regions or region in self.regions

    def is_fail_closed(self) -> bool:
        """UNVERIFIED / DISABLED / 未启用 -> 一律 fail-closed。"""
        return (
            not self.enabled
            or self.verification_status in (VerificationStatus.DISABLED, VerificationStatus.UNVERIFIED)
        )


def _default_matrix() -> dict[Capability, CapabilityMeta]:
    """默认能力矩阵。

    读能力（product/order/inventory/logistics.read）：文档核实 + Mock 实现，
    verification_status=DOCUMENTED（真实调用 UNVERIFIED），enabled=True。
    写能力（product/inventory.write）：本批 DISABLED（不实现真实写入）。
    订单 PII（ORDER_READ 中的买家地址字段）：默认脱敏；未获批仅返回脱敏数据。
    """
    return {
        Capability.PRODUCT_READ: CapabilityMeta(
            capability=Capability.PRODUCT_READ,
            shop_types=_ALL_SHOP_TYPES,
            regions=frozenset(),
            required_scopes=frozenset({"product"}),
            required_credentials=frozenset({CRED_PARTNER_KEY, CRED_ACCESS_TOKEN}),
            verification_status=VerificationStatus.DOCUMENTED,
            enabled=True,
            official_url="https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1",
        ),
        Capability.ORDER_READ: CapabilityMeta(
            capability=Capability.ORDER_READ,
            shop_types=_ALL_SHOP_TYPES,
            regions=frozenset(),
            required_scopes=frozenset({"order"}),
            required_credentials=frozenset({CRED_PARTNER_KEY, CRED_ACCESS_TOKEN}),
            verification_status=VerificationStatus.DOCUMENTED,
            enabled=True,
            requires_approval=True,  # 买家 PII 需敏感数据审批；未获批仅脱敏
            official_url="https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1",
        ),
        Capability.INVENTORY_READ: CapabilityMeta(
            capability=Capability.INVENTORY_READ,
            shop_types=_ALL_SHOP_TYPES,
            regions=frozenset(),
            required_scopes=frozenset({"product"}),
            required_credentials=frozenset({CRED_PARTNER_KEY, CRED_ACCESS_TOKEN}),
            verification_status=VerificationStatus.DOCUMENTED,
            enabled=True,
            official_url="https://open.shopee.com/documents/v2/v2.product.get_model_list?module=89&type=1",
        ),
        Capability.LOGISTICS_READ: CapabilityMeta(
            capability=Capability.LOGISTICS_READ,
            shop_types=_ALL_SHOP_TYPES,
            regions=frozenset(),
            required_scopes=frozenset({"logistics"}),
            required_credentials=frozenset({CRED_PARTNER_KEY, CRED_ACCESS_TOKEN}),
            verification_status=VerificationStatus.DOCUMENTED,
            enabled=True,
            official_url="https://open.shopee.com/documents/v2/v2.logistics.get_tracking_info?module=95&type=1",
        ),
        Capability.PRODUCT_WRITE: CapabilityMeta(
            capability=Capability.PRODUCT_WRITE,
            shop_types=_ALL_SHOP_TYPES,
            regions=frozenset(),
            required_scopes=frozenset({"product"}),
            required_credentials=frozenset({CRED_PARTNER_KEY, CRED_ACCESS_TOKEN}),
            verification_status=VerificationStatus.DISABLED,
            enabled=False,
            unsupported_reason="本批不实现真实商品写入（契约 §2.1/§2.3）",
            official_url="https://open.shopee.com/documents/v2/v2.product.update_item?module=89&type=1",
        ),
        Capability.INVENTORY_WRITE: CapabilityMeta(
            capability=Capability.INVENTORY_WRITE,
            shop_types=_ALL_SHOP_TYPES,
            regions=frozenset(),
            required_scopes=frozenset({"product"}),
            required_credentials=frozenset({CRED_PARTNER_KEY, CRED_ACCESS_TOKEN}),
            verification_status=VerificationStatus.DISABLED,
            enabled=False,
            unsupported_reason="本批不实现真实库存写入（契约 §2.1/§2.3）",
            official_url="https://open.shopee.com/documents/v2/v2.product.update_stock?module=89&type=1",
        ),
    }


@dataclass
class CapabilityRegistry:
    """能力注册表：元数据驱动、可配置、fail-closed。"""

    matrix: dict[Capability, CapabilityMeta] = field(default_factory=_default_matrix)

    def get(self, cap: Capability) -> CapabilityMeta | None:
        return self.matrix.get(cap)

    def all_metadata(self) -> list[dict]:
        """供审计/文档/巡检的结构化元数据快照。"""
        return [
            {
                "capability": m.capability.value,
                "shop_types": sorted(t.value for t in m.shop_types),
                "regions": sorted(m.regions),
                "required_scopes": sorted(m.required_scopes),
                "required_credentials": sorted(m.required_credentials),
                "verification_status": m.verification_status.value,
                "enabled": m.enabled,
                "requires_approval": m.requires_approval,
                "unsupported_reason": m.unsupported_reason,
                "official_url": m.official_url,
            }
            for m in self.matrix.values()
        ]

    def resolve(
        self,
        shop_type: ShopType,
        region: str,
        granted_app_permissions: frozenset[str],
        *,
        approvals_granted: frozenset[Capability] = frozenset(),
    ) -> CapabilitySet:
        """解析给定店铺/站点/权限下的可执行能力（纯函数）。

        - fail-closed：UNVERIFIED / DISABLED / enabled=False 一律不授予。
        - 每项能力按自身元数据判定，不因 Local 支持就推断 CB 支持。
        - ``required_scopes`` 未包含在 ``granted_app_permissions`` -> 不授予。

        关于 ``requires_approval``（如订单 PII）：
        基础能力（如 order.read 脱敏读）**照常授予**；``requires_approval`` 的语义是
        "该能力下访问**未脱敏敏感数据**需额外审批"，由 ``CapabilitySet.pii_approved``
        承载并在需要明文 PII 的调用路径上单独做 fail-closed 门控——**不会阻断默认脱敏读**。
        """
        granted: set[Capability] = set()
        requires_approval: set[Capability] = set()
        reasons: dict[Capability, str] = {}

        for cap, meta in self.matrix.items():
            # 1) 店铺类型
            if not meta.supports_shop_type(shop_type):
                reasons[cap] = f"shop_type_not_supported:{shop_type.value}"
                continue
            # 2) 站点
            if not meta.supports_region(region):
                reasons[cap] = f"region_not_supported:{region}"
                continue
            # 3) fail-closed（DISABLED / UNVERIFIED / 未启用）
            if meta.is_fail_closed():
                reasons[cap] = meta.unsupported_reason or meta.verification_status.value
                continue
            # 4) App 权限（scope）是否获批
            if not meta.required_scopes.issubset(granted_app_permissions):
                missing = sorted(meta.required_scopes - granted_app_permissions)
                reasons[cap] = f"scope_not_granted:{','.join(missing)}"
                continue
            # 授予基础能力；若需敏感数据审批，记录 approval 状态供 PII 门控使用
            granted.add(cap)
            if meta.requires_approval and cap in approvals_granted:
                requires_approval.add(cap)  # 已获批：允许未脱敏 PII

        return CapabilitySet(
            granted=frozenset(granted),
            approvals=frozenset(requires_approval),
            unsupported_reasons=reasons,
        )
