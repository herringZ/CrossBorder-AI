"""P2.7-003 安全整改 QA 回归（L1/L2/L3 独立交叉校验）。

与 `backend/tests` 的功能测试互补：本文件以**纯函数/静态断言**防止安全整改回退，
运行快、无外部依赖。真实 MySQL8 / Redis / InnoDB 并发 = NOT VERIFIED（本机无实例）。

覆盖：
- L1：能力解析**不得**回退全局 env；能力=平台支持∩店铺快照∩组织授权∩系统启用（四集合求交，fail-closed）。
- L2：店铺序列化默认不返回内部 organization_id / 凭证 id（MCP 复用之，最小暴露）。
- L3：订单 package_list 白名单投影，面单/追踪/买家/收件等敏感字段不得透传。
"""
from __future__ import annotations

import inspect

from app.adapters.platforms.shopee.dto.order import OrderDetail, OrderItem
from app.adapters.platforms.shopee.models import Capability
from app.adapters.platforms.shopee.models import ShopType as AdapterShopType
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.services import shopee_biz_access
from app.services.catalog_query_service import serialize_order_detail
from app.services.shopee_biz_access import compute_effective_capabilities, parse_permissions


# ---------------------------------------------------------------------------
# L1
# ---------------------------------------------------------------------------
def test_l1_no_env_fallback_in_source() -> None:
    """L1 静态回归：能力解析不得再回退 SHOPEE_GRANTED_APP_PERMISSIONS 全局 env。"""
    src = inspect.getsource(shopee_biz_access)
    flat = " ".join(src.split())
    # 旧的危险回退写法「parse_permissions(credential.scopes) or parse_permissions(os.environ.get(...))」不得存在
    assert "or parse_permissions(os.environ" not in flat
    assert "compute_effective_capabilities" in src
    # ENV_APP_PERMISSIONS 仅保留兼容导入，不再参与判定
    assert "ENV_APP_PERMISSIONS" in src


def test_l1_parse_permissions_empty_is_empty() -> None:
    assert parse_permissions("") == frozenset()
    assert parse_permissions(None) == frozenset()


def test_l1_four_set_intersection() -> None:
    reg = CapabilityRegistry()
    full = frozenset({"product", "order", "logistics"})
    eff = compute_effective_capabilities(reg, AdapterShopType.LOCAL, "TW", full)
    assert {Capability.PRODUCT_READ, Capability.ORDER_READ, Capability.INVENTORY_READ} <= eff
    assert Capability.PRODUCT_WRITE not in eff  # 系统启用（DISABLED）维度
    # 店铺快照缺 order
    assert Capability.ORDER_READ not in compute_effective_capabilities(
        reg, AdapterShopType.LOCAL, "TW", frozenset({"product"})
    )
    # 组织未授权
    assert (
        compute_effective_capabilities(
            reg, AdapterShopType.LOCAL, "TW", full, store_authorized=False
        )
        == frozenset()
    )
    # 系统停用
    assert (
        compute_effective_capabilities(
            reg, AdapterShopType.LOCAL, "TW", full, system_enabled=False
        )
        == frozenset()
    )
    # scopes 空 -> fail-closed（绝不回退 env）
    assert (
        compute_effective_capabilities(reg, AdapterShopType.LOCAL, "TW", frozenset()) == frozenset()
    )


# ---------------------------------------------------------------------------
# L2
# ---------------------------------------------------------------------------
def test_l2_store_serializer_omits_organization_id() -> None:
    from app.api.stores import _serialize
    from app.models.store import Store

    store = Store(
        id=1,
        organization_id=99,
        platform="shopee",
        name="S",
        external_store_id="ext",
        region="TW",
        status="active",
    )
    data = _serialize(store)
    assert "organization_id" not in data
    assert "credential_id" not in data
    assert data["id"] == 1


# ---------------------------------------------------------------------------
# L3
# ---------------------------------------------------------------------------
def test_l3_package_list_projection_redacts_sensitive() -> None:
    od = OrderDetail(
        order_sn="SN1",
        order_status="READY_TO_SHIP",
        package_list=[
            {
                "package_number": "PKG-1",
                "logistics_status": "LOGISTICS_PICKUP_DONE",
                "shipping_carrier": "SPX",
                "tracking_number": "TRK-SECRET",
                "shipping_label_url": "https://secret/label.pdf",
                "buyer_phone": "0900000000",
                "recipient_address": {"name": "Alice"},
                "item_list": [
                    {"item_id": 1, "model_id": 2, "quantity": 3,
                     "item_name": "T", "buyer_note": "secret"}
                ],
            }
        ],
        item_list=[OrderItem(item_id=1, quantity_purchased=3)],
    )
    out = serialize_order_detail(od)
    pkg = out["package_list"][0]
    assert pkg["package_number"] == "PKG-1"
    assert pkg["logistics_status"] == "LOGISTICS_PICKUP_DONE"
    for forbidden in ("tracking_number", "shipping_label_url", "buyer_phone", "recipient_address"):
        assert forbidden not in pkg
    assert "buyer_note" not in pkg["item_list"][0]
    blob = str(out)
    for secret in ("TRK-SECRET", "secret/label.pdf", "0900000000", "Alice"):
        assert secret not in blob
