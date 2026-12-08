"""P2.6-BIZ：店铺业务访问上下文解析（服务端 org→store→account→credential→Adapter）。

本模块是只读业务层的**唯一入口**，把服务端解析出的权威 ``TenantContext`` 与
路径中的 ``store_id`` 转换为 ``ShopAuthorizationContext`` + 对应 ``ShopeeShopAdapter``。

安全不变量（fail-closed）：
- **org 仅服务端解析**：``TenantContext`` 由 SEC-1 实时成员校验产生，**不接受任何客户端 org**。
- **store 必须属于当前 org**：经 ``StoreRepository``（``TenantScopedRepository``）取店；
  跨租户 → ``TenantAccessError``（403）；不存在 → ``BizStoreNotFound``（404）。
- **防 URL store_id 越权**：所有商品/订单/库存查询均绑定到该 store 的授权上下文
  （``ShopAuthorizationContext.identity.shop_id``），平台调用天然限定在该店铺内，
  商品/订单/SKU ID 无法跨店铺访问。
- **凭证隔离**：Adapter 只拿 ``AccessTokenRef``（不透明引用）；明文 token 仅由
  ``ShopeeCredentialProvider`` 在服务端内部解引用用于签名，**不进 DTO/日志/响应**。
- **能力门控**：``granted_app_permissions``（App/管理端授权快照）经
  ``CapabilityRegistry.resolve`` 得到 ``granted_capabilities`` 快照；Adapter 入口再
  ``require(capability)`` fail-closed（未授权/未验证/禁用一律拒绝）。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.adapters import (
    BaseShopeeAdapter,
    CrossBorderShopAdapter,
    LocalShopAdapter,
    ShopeeShopAdapter,
)
from app.adapters.platforms.shopee.auth import ShopeeCredentialProvider, make_access_token_ref
from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.exceptions import AuthenticationError
from app.adapters.platforms.shopee.models import (
    Capability,
    ShopAuthorizationContext,
    ShopIdentity,
    ShopType as AdapterShopType,
    VerificationStatus,
)
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.adapters.platforms.shopee.token_manager import RefreshOutcome, TokenManager
from app.models.enums import (
    AccountStatus,
    CredentialType,
    Platform,
    StoreStatus,
)
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext
from app.services.platform_app_credentials import PlatformAppCredentialService
from app.services.platform_credential_service import PlatformCredentialService

#: 店铺授权权限快照来源：**唯一**来自 ``PlatformCredential.scopes``（授权时写入的可信快照）。
#: L1（P2.7-003）：**禁止**在 scopes 为空时回退全局 env 权限——该回退会把「未授权/无 scope 的店铺」
#: 放大成「全平台权限」。scopes 为空 => 空权限集 => 所有能力 fail-closed（安全默认）。
#:
#: 保留 ENV_APP_PERMISSIONS 常量仅为兼容旧导入/文档引用；**其值不再参与任何能力判定**。
ENV_APP_PERMISSIONS = "SHOPEE_GRANTED_APP_PERMISSIONS"  # deprecated：仅兼容导入，不参与判定

#: 系统级能力总开关（"系统启用"维度）。默认启用；显式设为 0/false/no/off 时全部能力 fail-closed。
ENV_SYSTEM_CAPABILITIES_ENABLED = "SHOPEE_CAPABILITIES_ENABLED"

#: 允许业务读取的店铺授权状态（其余状态一律拒绝，fail-closed）。
_READABLE_STORE_STATUSES = frozenset(
    {StoreStatus.AUTHORIZED.value, StoreStatus.ACTIVE.value}
)

#: shop_type -> Adapter 实现（元数据映射，不写 if/else 分支）。
_ADAPTER_CLASSES: dict[AdapterShopType, type[BaseShopeeAdapter]] = {
    AdapterShopType.LOCAL: LocalShopAdapter,
    AdapterShopType.CROSS_BORDER: CrossBorderShopAdapter,
    AdapterShopType.UNKNOWN: BaseShopeeAdapter,
}

_PERMISSION_SPLIT = re.compile(r"[,\s]+")


# ---------------------------------------------------------------------------
# 领域错误（由 api 层统一映射为 HTTP 状态码；不含敏感细节）
# ---------------------------------------------------------------------------
class BizStoreAccessError(Exception):
    """业务访问上下文解析错误基类。"""


class BizStoreNotFound(BizStoreAccessError):
    """店铺不存在（404）。"""


class BizStoreNotAuthorized(BizStoreAccessError):
    """店铺未授权/无平台账号/外部 ID 非法（409 store_not_authorized）。"""


class BizCredentialUnavailable(BizStoreAccessError):
    """店铺凭证缺失/过期/已撤销（401 credential_unavailable）。"""


class BizResourceNotFound(BizStoreAccessError):
    """平台侧资源（商品/订单/SKU）不存在（404）。"""


# ---------------------------------------------------------------------------
# 上下文解析
# ---------------------------------------------------------------------------
@dataclass
class StoreAccessContext:
    """一次只读业务调用所需的完整上下文。"""

    store: Store
    account: PlatformAccount
    credential: PlatformCredential
    auth: ShopAuthorizationContext
    adapter: ShopeeShopAdapter


def parse_permissions(raw: str | None) -> frozenset[str]:
    """解析空格/逗号分隔的权限字符串为小写权限集合（空则空集，fail-closed）。"""
    if not raw:
        return frozenset()
    return frozenset(p.lower() for p in _PERMISSION_SPLIT.split(raw.strip()) if p)


def _to_adapter_shop_type(value) -> AdapterShopType:
    text = value.value if hasattr(value, "value") else str(value)
    try:
        return AdapterShopType(text)
    except ValueError:
        return AdapterShopType.UNKNOWN


def _enum_value(value) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _system_capabilities_enabled() -> bool:
    """系统级能力总开关（"系统启用"维度）：未设置=启用；显式 false/0/no/off=停用（fail-closed）。"""
    raw = os.environ.get(ENV_SYSTEM_CAPABILITIES_ENABLED)
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def compute_effective_capabilities(
    registry: CapabilityRegistry,
    shop_type: AdapterShopType,
    region: str,
    shop_snapshot: frozenset[str],
    *,
    store_authorized: bool = True,
    system_enabled: bool = True,
) -> frozenset[Capability]:
    """L1/P2.7-003：能力 = 平台支持 ∩ 店铺快照 ∩ 组织授权 ∩ 系统启用（四集合求交，纯函数）。

    任一维度缺失/不可验证 -> 该能力不在结果集（fail-closed）：
    - **平台支持**：能力元数据支持该 shop_type/region，且 verification 非 UNVERIFIED/DISABLED；
    - **店铺快照**：``required_scopes ⊆ shop_snapshot``；shop_snapshot 仅来自 credential.scopes，
      为空 => 空集，**绝不回退 env**；
    - **组织授权**：店铺在当前组织下已授权（store_authorized；由 resolve_biz_access 店铺授权状态保证）；
    - **系统启用**：能力元数据 ``enabled=True`` 且未被系统总开关停用。
    """
    platform_supported = {
        cap
        for cap, meta in registry.matrix.items()
        if meta.supports_shop_type(shop_type)
        and meta.supports_region(region)
        and meta.verification_status
        not in (VerificationStatus.DISABLED, VerificationStatus.UNVERIFIED)
    }
    shop_granted = {
        cap
        for cap, meta in registry.matrix.items()
        if meta.required_scopes.issubset(shop_snapshot)
    }
    org_authorized = platform_supported if store_authorized else frozenset()
    system_set = (
        {cap for cap, meta in registry.matrix.items() if meta.enabled}
        if system_enabled
        else frozenset()
    )
    return frozenset(platform_supported & shop_granted & org_authorized & system_set)


class ServiceTokenRefresher:
    """把 ``TokenManager`` 的刷新请求委托给 ``TokenRefreshService``（统一刷新编排）。

    统一刷新语义全部落在 ``TokenRefreshService``：Redis 分布式锁（同 Shop 多 worker）、
    锁过期可恢复、等待重读、``rotated_at`` CAS 原子保存不覆盖新版本、失败退避、
    ``invalid_grant`` fail-closed 标记授权失效（凭证 + 店铺 EXPIRED，需重授权）。
    真实 OAuth 刷新由注入的 ``Refresher`` 决定（D-06）；缺省 ``UnconfiguredRefresher``
    fail-closed（真实刷新 NOT VERIFIED，不伪造成功）。
    """

    def __init__(self, service, *, wait_seconds: float | None = 2.0) -> None:  # noqa: ANN001
        self._service = service
        self._wait_seconds = wait_seconds

    def refresh(self, token_ref) -> RefreshOutcome:  # noqa: ANN001
        result = self._service.refresh_credential(
            token_ref.credential_id, wait_seconds=self._wait_seconds
        )
        status = result.get("status")
        if status in ("success", "refreshed_by_other"):
            return RefreshOutcome(ok=True, refreshed_by_other=(status == "refreshed_by_other"))
        return RefreshOutcome(
            ok=False,
            error_type=result.get("reason") or status,
            needs_reauth=bool(result.get("needs_reauth")),
        )


def _build_token_manager(
    session: Session,
    provider: ShopeeCredentialProvider,
    *,
    refresh_service=None,  # noqa: ANN001 - TokenRefreshService | None（测试可注入）
    skew_seconds: int | None = None,
) -> TokenManager:
    """构造统一 ``TokenManager``：按配置注入 ``ServiceTokenRefresher``。

    - 显式注入 ``refresh_service``（测试/定制）优先；
    - 否则若 ``settings.token_refresh_enabled`` 为真：用 ``build_default_service``
      （Redis 锁 + Redis 状态 + 默认 fail-closed Refresher）；
    - 否则不禁用统一协调器，只是刷新回退到 ``provider.refresh`` 前置检查（向后兼容，
      fail-closed：真实刷新未接入时不伪造成功）。
    """
    from app.core.config import get_settings

    settings = get_settings()
    skew = int(settings.token_refresh_skew_seconds if skew_seconds is None else skew_seconds)
    refresher = None
    if refresh_service is not None:
        refresher = ServiceTokenRefresher(refresh_service)
    elif bool(getattr(settings, "token_refresh_enabled", False)):
        from app.services.token_refresh_service import build_default_service

        refresher = ServiceTokenRefresher(build_default_service(session))
    return TokenManager(provider, refresher=refresher, skew_seconds=skew)


def resolve_biz_access(
    session: Session,
    context: TenantContext,
    store_id: int,
    *,
    client: ShopeeClient,
    registry: CapabilityRegistry | None = None,
    token_manager: TokenManager | None = None,
    refresh_service=None,  # noqa: ANN001 - TokenRefreshService | None（测试/定制注入）
    refresh_skew_seconds: int | None = None,
) -> StoreAccessContext:
    """把 (TenantContext, store_id) 解析为可执行的 StoreAccessContext。

    失败语义（fail-closed）：
    - 跨租户 store -> ``TenantAccessError``（由 API 层映射 403）
    - store 不存在 -> ``BizStoreNotFound``（404）
    - store 未授权/无账号/不可用 -> ``BizStoreNotAuthorized``（409）
    - 凭证缺失/失效 -> ``BizCredentialUnavailable``（401）

    P2.12.1 D-08 统一 Token 管理：默认注入统一 ``TokenManager`` —— 全部只读业务/同步入口
    （商品/订单/库存/同步全量·增量·断点/MCP 经后端 API）共用同一协调器：
    - **临近过期主动刷新**（``ensure_usable`` -> ``provider.needs_refresh``）；
    - **401 触发刷新**（Adapter ``_call`` 捕获 ``AuthenticationError`` 后 ``try_refresh`` 重签重试一次）；
    - **刷新编排统一**（``ServiceTokenRefresher`` -> ``TokenRefreshService``：Redis 分布式锁、
      锁过期可恢复、等待重读、``rotated_at`` CAS 原子保存不覆盖新版本、失败退避、
      ``invalid_grant`` fail-closed 标记授权失效需重授权）；
    - 真实 OAuth 刷新未接入（D-06）时 ``refresher`` 为 ``UnconfiguredRefresher``，
      ``try_refresh`` 返回 False，行为等同 fail-closed（**不伪造刷新成功**）。
    """
    registry = registry or CapabilityRegistry()

    # 1) 店铺归属：TenantScopedRepository —— 跨租户抛 TenantAccessError，不存在返回 None。
    store = StoreRepository(session, context).get(store_id)
    if store is None:
        raise BizStoreNotFound("店铺不存在")
    if _enum_value(store.platform) != Platform.SHOPEE.value:
        raise BizStoreNotAuthorized("仅支持 Shopee 平台店铺")

    # 2) 该店铺在当前 org 下的平台账号。
    account = (
        session.execute(
            select(PlatformAccount)
            .where(
                PlatformAccount.organization_id == context.organization_id,
                PlatformAccount.store_id == store.id,
                PlatformAccount.platform == Platform.SHOPEE,
            )
            .order_by(PlatformAccount.id)
        )
        .scalars()
        .first()
    )
    if account is None:
        raise BizStoreNotAuthorized("店铺未绑定平台账号（未授权）")

    # 3) 店铺授权状态可用性（已授权/历史 active 可读；其余拒绝）。
    status_val = _enum_value(store.status)
    if status_val not in _READABLE_STORE_STATUSES:
        raise BizStoreNotAuthorized(f"店铺授权状态不可用: {status_val}")

    # 4) 店铺级 access_token 凭证（加密存储）。
    credential = (
        session.execute(
            select(PlatformCredential).where(
                PlatformCredential.organization_id == context.organization_id,
                PlatformCredential.platform_account_id == account.id,
                PlatformCredential.credential_type == CredentialType.ACCESS_TOKEN,
            )
        )
        .scalars()
        .first()
    )
    if credential is None:
        raise BizCredentialUnavailable("店铺凭证缺失（未授权或已解绑）")

    # 5) 构造服务端 CredentialProvider + 统一 TokenManager，确保令牌可用
    #    （临近过期主动刷新；不可用则刷新；刷新失败 fail-closed）。
    provider = ShopeeCredentialProvider(
        PlatformCredentialService(session, context),
        PlatformAppCredentialService(),
        platform_account_id=account.id,
    )
    token_ref = make_access_token_ref(credential.id)
    tm = token_manager if token_manager is not None else _build_token_manager(
        session, provider, refresh_service=refresh_service, skew_seconds=refresh_skew_seconds,
    )
    try:
        tm.ensure_usable(token_ref)
    except AuthenticationError as exc:
        # 凭证不可用（过期/撤销/刷新失败）-> fail-closed（401 credential_unavailable）。
        # 若刷新判定授权失效，TokenRefreshService 已标记凭证/店铺 EXPIRED（需重授权）。
        raise BizCredentialUnavailable("店铺凭证已失效（过期或已撤销）") from exc

    # 6) 授权权限快照 -> 能力解析（fail-closed；四集合求交，L1）。
    #    店铺快照**只**来自 credential.scopes（不读 env 回退）；scopes 为空 => 空能力集。
    adapter_shop_type = _to_adapter_shop_type(store.shop_type)
    region = store.region or "TW"
    shop_snapshot = parse_permissions(credential.scopes)
    granted_snapshot = compute_effective_capabilities(
        registry,
        adapter_shop_type,
        region,
        shop_snapshot,
        store_authorized=True,  # 步骤 3 已校验店铺授权状态（AUTHORIZED/ACTIVE），否则已抛错
        system_enabled=_system_capabilities_enabled(),
    )
    app_permissions = shop_snapshot

    # 7) 平台店铺身份（shop_id / merchant_id 来自 store，不猜测）。
    try:
        shop_id = int(str(store.external_store_id))
    except (TypeError, ValueError) as exc:
        raise BizStoreNotAuthorized("店铺外部 ID 非法（无法定位平台店铺）") from exc
    merchant_id: int | None = None
    if store.merchant_id:
        try:
            merchant_id = int(str(store.merchant_id))
        except (TypeError, ValueError):
            merchant_id = None

    identity = ShopIdentity(
        shop_id=shop_id,
        merchant_id=merchant_id,
        region=region,
        shop_type=adapter_shop_type,
    )
    auth = ShopAuthorizationContext(
        organization_id=context.organization_id,
        identity=identity,
        auth_type="seller",
        granted_app_permissions=app_permissions,
        granted_capabilities=granted_snapshot,
        token_ref=token_ref,
    )

    # 8) 构造 Adapter（Local/CB 由 shop_type 元数据映射；单一实现，差异由能力矩阵驱动）。
    #    P2.12.1 D-08：注入**同一个**统一 TokenManager（临近过期主动刷新 + 401→刷新→重签→
    #    幂等重试一次）；支持注入定制（测试）。
    adapter_cls = _ADAPTER_CLASSES.get(adapter_shop_type, BaseShopeeAdapter)
    adapter = adapter_cls(
        client=client,
        credential_provider=provider,
        registry=registry,
        region=region,
        token_manager=tm,
    )
    return StoreAccessContext(
        store=store,
        account=account,
        credential=credential,
        auth=auth,
        adapter=adapter,
    )


__all__ = [
    "BizStoreAccessError",
    "BizStoreNotFound",
    "BizStoreNotAuthorized",
    "BizCredentialUnavailable",
    "BizResourceNotFound",
    "StoreAccessContext",
    "resolve_biz_access",
    "parse_permissions",
    "compute_effective_capabilities",
    "ServiceTokenRefresher",
    "ENV_APP_PERMISSIONS",
    "ENV_SYSTEM_CAPABILITIES_ENABLED",
]
