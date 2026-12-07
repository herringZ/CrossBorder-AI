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
from app.adapters.platforms.shopee.models import (
    ShopAuthorizationContext,
    ShopIdentity,
    ShopType as AdapterShopType,
)
from app.adapters.platforms.shopee.registry import CapabilityRegistry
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

#: 店铺授权权限快照来源：优先 ``PlatformCredential.scopes``（管理端在授权时写入），
#: 缺失时回退到平台级环境变量（Shopee Console 已获批的 App API 权限）。
#: 二者都为空 -> 空权限集 -> 所有读能力 fail-closed（安全默认）。
ENV_APP_PERMISSIONS = "SHOPEE_GRANTED_APP_PERMISSIONS"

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


def resolve_biz_access(
    session: Session,
    context: TenantContext,
    store_id: int,
    *,
    client: ShopeeClient,
    registry: CapabilityRegistry | None = None,
) -> StoreAccessContext:
    """把 (TenantContext, store_id) 解析为可执行的 StoreAccessContext。

    失败语义（fail-closed）：
    - 跨租户 store -> ``TenantAccessError``（由 API 层映射 403）
    - store 不存在 -> ``BizStoreNotFound``（404）
    - store 未授权/无账号/不可用 -> ``BizStoreNotAuthorized``（409）
    - 凭证缺失/失效 -> ``BizCredentialUnavailable``（401）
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

    # 5) 构造服务端 CredentialProvider 并校验 token 可用性（过期/撤销 -> fail-closed）。
    provider = ShopeeCredentialProvider(
        PlatformCredentialService(session, context),
        PlatformAppCredentialService(),
        platform_account_id=account.id,
    )
    token_ref = make_access_token_ref(credential.id)
    try:
        usable = provider.validate(token_ref)
    except Exception:  # noqa: BLE001 - 任何异常均视为凭证不可用（fail-closed）
        usable = False
    if not usable:
        raise BizCredentialUnavailable("店铺凭证已失效（过期或已撤销）")

    # 6) 授权权限快照 -> 能力解析（fail-closed）。
    app_permissions = parse_permissions(credential.scopes) or parse_permissions(
        os.environ.get(ENV_APP_PERMISSIONS)
    )
    adapter_shop_type = _to_adapter_shop_type(store.shop_type)
    region = store.region or "TW"
    resolved = registry.resolve(adapter_shop_type, region, app_permissions)
    granted_snapshot = frozenset(resolved.granted)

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
    adapter_cls = _ADAPTER_CLASSES.get(adapter_shop_type, BaseShopeeAdapter)
    adapter = adapter_cls(
        client=client,
        credential_provider=provider,
        registry=registry,
        region=region,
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
    "ENV_APP_PERMISSIONS",
]
