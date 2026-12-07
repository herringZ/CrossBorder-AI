"""P2.6-004 Shopee Adapter 单元测试（Mock 可运行；真实 Shopee = NOT VERIFIED）。

覆盖（契约 §2.6）：
- 签名（base string / HMAC）
- 请求参数与分页
- Capability Registry fail-closed（UNVERIFIED/DISABLED 拒绝；Local 不推断 CB）
- 商品 / 订单 / 库存接口
- 订单时间窗 ≤15 天、买家 PII 默认脱敏
- 错误映射 / 限流 / 重试
- Token 失效 / 凭证缺失
- Local / CB 差异（能力元数据驱动，无 shop_type 分支）
- Secret 泄露检测（DTO / 异常 / repr 无明文）
"""
from __future__ import annotations

import pytest

from app.adapters.platforms.shopee.adapters import (
    CrossBorderShopAdapter,
    LocalShopAdapter,
)
from app.adapters.platforms.shopee.auth import (
    ShopeeCredentialProvider,
    ToolCredential,
)
from app.adapters.platforms.shopee.capabilities import CapabilitySet
from app.adapters.platforms.shopee.dto.common import OrderListQuery, ProductListQuery
from app.adapters.platforms.shopee.exceptions import (
    CapabilityNotSupportedError,
    CapabilityRequiresApprovalError,
    CredentialMissingError,
    NotFoundError,
    RateLimitError,
    ValidationError,
)
from app.adapters.platforms.shopee.mock import MockShopeeClient, rate_limit, transient
from app.adapters.platforms.shopee.models import (
    AccessTokenRef,
    Capability,
    ShopAuthorizationContext,
    ShopIdentity,
    ShopType,
    VerificationStatus,
)
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.adapters.platforms.shopee import signer

# 假凭证值（明显为测试值；真实平台 NOT VERIFIED）
PARTNER_ID = 123456
PARTNER_KEY = "MOCK_PARTNER_KEY_NOT_REAL"
ACCESS_TOKEN = "MOCK_ACCESS_TOKEN_NOT_REAL"
SECRET_VALUES = [PARTNER_KEY, ACCESS_TOKEN]


# ---------------------------------------------------------------------------
# 测试替身：内存 CredentialProvider（不触库）
# ---------------------------------------------------------------------------
class FakeCredentialProvider:
    def __init__(self, *, partner_id=PARTNER_ID, partner_key=PARTNER_KEY,
                 access_token=ACCESS_TOKEN, valid=True):
        self._partner_id = partner_id
        self._partner_key = partner_key
        self._access_token = access_token
        self._valid = valid

    def validate(self, token_ref):
        return self._valid

    def invalidate(self, token_ref):
        self._valid = False

    def refresh(self, token_ref):
        return None

    def resolve_access_token(self, token_ref):
        from app.adapters.platforms.shopee.auth import StoreToken

        if not self._valid or not self._access_token:
            raise CredentialMissingError("店铺 access_token 缺失")
        return StoreToken(access_token=self._access_token)

    def app_credentials(self):
        if not self._partner_key:
            raise CredentialMissingError("平台应用凭证未配置")
        return ToolCredential(partner_id=self._partner_id, partner_key=self._partner_key)


def make_auth(shop_type=ShopType.LOCAL, region="TW", permissions=frozenset({"product", "order", "logistics"}),
              granted=frozenset({Capability.PRODUCT_READ, Capability.ORDER_READ, Capability.INVENTORY_READ})):
    identity = ShopIdentity(shop_id=9001, merchant_id=None, region=region, shop_type=shop_type)
    return ShopAuthorizationContext(
        organization_id=1,
        identity=identity,
        auth_type="seller",
        granted_app_permissions=permissions,
        granted_capabilities=granted,
        token_ref=AccessTokenRef(credential_id=777),
    )


def make_adapter(cls=LocalShopAdapter, client=None, cred=None, **kw):
    return cls(client=client or MockShopeeClient(), credential_provider=cred or FakeCredentialProvider(), **kw)


# ---------------------------------------------------------------------------
# 1) 签名
# ---------------------------------------------------------------------------
def test_signer_base_string_shop():
    base = signer.build_base_string(signer.SHOP, PARTNER_ID, "/api/v2/shop/get_shop_info",
                                    timestamp=1655714431, access_token="TOK", shop_id=42)
    assert base == f"{PARTNER_ID}/api/v2/shop/get_shop_info1655714431TOK42"


def test_signer_public_and_merchant():
    pub = signer.build_base_string(signer.PUBLIC, PARTNER_ID, "/p", 100)
    assert pub == f"{PARTNER_ID}/p100"
    mer = signer.build_base_string(signer.MERCHANT, PARTNER_ID, "/m", 100, access_token="T", merchant_id=9)
    assert mer == f"{PARTNER_ID}/m100T9"


def test_signer_requires_token():
    with pytest.raises(ValueError):
        signer.build_base_string(signer.SHOP, 1, "/p", 1, access_token=None, shop_id=2)


def test_signed_query_contains_sign_and_no_leak_in_params_recorded():
    client = MockShopeeClient()
    adapter = make_adapter(client=client)
    adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))
    call = client.calls[0]
    assert call["api_path"] == "/api/v2/product/get_item_list"
    assert call["params"]["offset"] == 0 and call["params"]["page_size"] == 10
    assert "sign=" in call["params"]["_query"]


# ---------------------------------------------------------------------------
# 2) Capability Registry fail-closed
# ---------------------------------------------------------------------------
def test_registry_reads_granted_when_scope_and_approval():
    reg = CapabilityRegistry()
    cs = reg.resolve(ShopType.LOCAL, "TW", frozenset({"product", "order"}),
                     approvals_granted=frozenset({Capability.ORDER_READ}))
    assert cs.supports(Capability.PRODUCT_READ)
    assert cs.supports(Capability.ORDER_READ)
    assert cs.supports(Capability.INVENTORY_READ)


def test_registry_write_disabled_fail_closed():
    reg = CapabilityRegistry()
    cs = reg.resolve(ShopType.LOCAL, "TW", frozenset({"product", "order"}))
    assert not cs.supports(Capability.PRODUCT_WRITE)
    assert not cs.supports(Capability.INVENTORY_WRITE)
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_WRITE)


def test_registry_order_read_granted_but_pii_requires_approval():
    """基础订单读（默认脱敏）授予；未脱敏 PII 需审批（fail-closed）。"""
    reg = CapabilityRegistry()
    cs = reg.resolve(ShopType.LOCAL, "TW", frozenset({"order"}))  # 未传 approvals_granted
    assert cs.supports(Capability.ORDER_READ)          # 脱敏读允许
    assert cs.pii_approved(Capability.ORDER_READ) is False
    with pytest.raises(CapabilityRequiresApprovalError):
        cs.require_pii(Capability.ORDER_READ)          # 未脱敏 PII 拒绝
    # 已获批则允许
    cs2 = reg.resolve(ShopType.LOCAL, "TW", frozenset({"order"}),
                      approvals_granted=frozenset({Capability.ORDER_READ}))
    cs2.require_pii(Capability.ORDER_READ)             # 不抛异常


def test_registry_scope_not_granted_fail_closed():
    reg = CapabilityRegistry()
    cs = reg.resolve(ShopType.LOCAL, "TW", frozenset())  # 无任何 App scope
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_READ)


def test_registry_local_does_not_imply_cb_support():
    """Local 实现了某能力，不得推断 CB 支持：每项能力按元数据独立判定。

    构造一个 CB 专属限制的元数据（模拟未来站点/店铺类型差异），验证解析按元数据
    而非 shop_type 分支。当前默认矩阵 CB 也应可用（同为 Shop API），但解析路径
    走元数据；若把某能力 shop_types 限制为仅 LOCAL，CB 解析必须拒绝。
    """
    reg = CapabilityRegistry()
    # 默认：CB 也支持 product.read（官方 Shop API 能力集一致）
    cb_cs = reg.resolve(ShopType.CROSS_BORDER, "TW", frozenset({"product"}))
    assert cb_cs.supports(Capability.PRODUCT_READ)

    # 把 product.read 限制为仅 LOCAL —— CB 必须 fail-closed（证明非靠 shop_type 分支推断）
    from app.adapters.platforms.shopee.registry import CapabilityMeta

    meta = reg.get(Capability.PRODUCT_READ)
    reg.matrix[Capability.PRODUCT_READ] = CapabilityMeta(
        capability=meta.capability, shop_types=frozenset({ShopType.LOCAL}),
        regions=meta.regions, required_scopes=meta.required_scopes,
        required_credentials=meta.required_credentials,
        verification_status=meta.verification_status, enabled=True,
    )
    cb_cs2 = reg.resolve(ShopType.CROSS_BORDER, "TW", frozenset({"product"}))
    assert not cb_cs2.supports(Capability.PRODUCT_READ)


def test_registry_unverified_fail_closed():
    from app.adapters.platforms.shopee.registry import CapabilityMeta

    reg = CapabilityRegistry()
    meta = reg.get(Capability.INVENTORY_READ)
    reg.matrix[Capability.INVENTORY_READ] = CapabilityMeta(
        capability=meta.capability, shop_types=meta.shop_types, regions=meta.regions,
        required_scopes=meta.required_scopes, required_credentials=meta.required_credentials,
        verification_status=VerificationStatus.UNVERIFIED, enabled=True,
    )
    cs = reg.resolve(ShopType.LOCAL, "TW", frozenset({"product"}))
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.INVENTORY_READ)


def test_all_metadata_fields_present():
    reg = CapabilityRegistry()
    for m in reg.all_metadata():
        for key in ("capability", "shop_types", "regions", "required_scopes",
                    "required_credentials", "verification_status", "enabled", "unsupported_reason"):
            assert key in m


# ---------------------------------------------------------------------------
# 3) 商品接口 / 分页
# ---------------------------------------------------------------------------
def test_list_products_pagination():
    client = MockShopeeClient(pages={
        "/api/v2/product/get_item_list": [
            [{"item_id": 1, "item_status": "NORMAL"}, {"item_id": 2, "item_status": "NORMAL"}],
            [{"item_id": 3, "item_status": "NORMAL"}],
        ]
    })
    adapter = make_adapter(client=client)
    auth = make_auth()
    p1 = adapter.list_products(auth, ProductListQuery(offset=0, page_size=2))
    assert [i.item_id for i in p1.items] == [1, 2]
    assert p1.more is True
    assert p1.next_offset == 2
    p2 = adapter.list_products(auth, ProductListQuery(offset=2, page_size=2))
    assert [i.item_id for i in p2.items] == [3]
    assert p2.more is False


def test_list_products_page_size_validation():
    with pytest.raises(ValidationError):
        ProductListQuery(offset=0, page_size=101)


def test_get_product_returns_details():
    client = MockShopeeClient(static={
        "/api/v2/product/get_item_base_info": {
            "item_list": [{"item_id": 1, "item_name": "T-Shirt", "item_status": "NORMAL", "stock_info_v2": {"summary_info": {"total_available_stock": 5}}}]
        }
    })
    adapter = make_adapter(client=client)
    details = adapter.get_product(make_auth(), [1])
    assert details[0].item_id == 1 and details[0].item_name == "T-Shirt"


def test_list_product_variations():
    client = MockShopeeClient(static={
        "/api/v2/product/get_model_list": {
            "tier_variation": [{"name": "Color"}],
            "model": [{"model_id": 11, "model_sku": "SKU-1", "model_status": "NORMAL"}],
        }
    })
    adapter = make_adapter(client=client)
    pm = adapter.list_product_variations(make_auth(), 1)
    assert pm.model[0].model_id == 11 and pm.tier_variation[0]["name"] == "Color"


# ---------------------------------------------------------------------------
# 4) 订单接口 / 时间窗 / PII 脱敏
# ---------------------------------------------------------------------------
def test_order_time_range_over_15_days_rejected():
    with pytest.raises(ValidationError):
        OrderListQuery(time_range_field="create_time", time_from=0, time_to=16 * 24 * 3600)


def test_order_time_range_within_15_days_ok():
    q = OrderListQuery(time_range_field="create_time", time_from=0, time_to=15 * 24 * 3600 - 1)
    assert q.time_to - q.time_from < 15 * 24 * 3600


def test_list_orders_and_status():
    client = MockShopeeClient(static={
        "/api/v2/order/get_order_list": {
            "order_list": [{"order_sn": "SN1", "order_status": "READY_TO_SHIP"}],
            "more": False,
        }
    })
    adapter = make_adapter(client=client)
    auth = make_auth(granted=frozenset({Capability.ORDER_READ}))
    page = adapter.list_orders(auth, OrderListQuery(time_range_field="create_time", time_from=0, time_to=3600))
    assert page.items[0].order_sn == "SN1"
    assert page.items[0].order_status == "READY_TO_SHIP"


def test_order_detail_pii_masked_by_default():
    client = MockShopeeClient(static={
        "/api/v2/order/get_order_detail": {
            "order_list": [{
                "order_sn": "SN1",
                "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"},
                "item_list": [{"item_id": 1, "item_name": "Shirt"}],
            }]
        }
    })
    adapter = make_adapter(client=client)
    auth = make_auth(granted=frozenset({Capability.ORDER_READ}))
    details = adapter.get_order(auth, ["SN1"])
    addr = details[0].recipient_address
    assert addr is not None and addr.masked is True
    assert addr.name == "***MASKED***" and addr.phone == "***MASKED***"
    assert "Alice" not in str(addr) and "0900000000" not in str(addr)


def test_list_order_items_no_pii():
    client = MockShopeeClient(static={
        "/api/v2/order/get_order_detail": {
            "order_list": [{"order_sn": "SN1", "item_list": [{"item_id": 5, "item_name": "Cap"}]}]
        }
    })
    adapter = make_adapter(client=client)
    items = adapter.list_order_items(make_auth(granted=frozenset({Capability.ORDER_READ})), "SN1")
    assert items[0]["item_id"] == 5


# ---------------------------------------------------------------------------
# 5) 库存接口（保留原始 id/status）
# ---------------------------------------------------------------------------
def test_get_inventory_preserves_raw_ids_and_status():
    client = MockShopeeClient(static={
        "/api/v2/product/get_item_base_info": {
            "item_id": 321, "item_status": "NORMAL",
            "stock_info_v2": {"summary_info": {"total_available_stock": 7, "total_reserved_stock": 2}},
        }
    })
    adapter = make_adapter(client=client)
    inv = adapter.get_inventory(make_auth(), 321)
    assert inv.item_id == 321
    assert inv.item_status == "NORMAL"
    assert inv.available == 7 and inv.reserved == 2


def test_list_inventory():
    client = MockShopeeClient(static={
        "/api/v2/product/get_item_base_info": {
            "item_list": [
                {"item_id": 1, "item_status": "NORMAL", "stock_info_v2": {"summary_info": {"total_available_stock": 3}}},
                {"item_id": 2, "item_status": "BANNED", "stock_info_v2": {"summary_info": {"total_available_stock": 0}}},
            ]
        }
    })
    adapter = make_adapter(client=client)
    invs = adapter.list_inventory(make_auth(), [1, 2])
    assert [i.item_id for i in invs] == [1, 2]
    assert invs[1].item_status == "BANNED"


def test_get_stock_by_sku_and_not_found():
    client = MockShopeeClient(static={
        "/api/v2/product/get_model_list": {
            "model": [{"item_id": 1, "model_id": 9, "model_sku": "SKU-A", "model_status": "NORMAL",
                       "stock_info_v2": {"summary_info": {"total_available_stock": 4, "total_reserved_stock": 1}}}]
        }
    })
    adapter = make_adapter(client=client)
    stock = adapter.get_stock_by_sku(make_auth(), "SKU-A")
    assert stock.model_id == 9 and stock.available == 4
    with pytest.raises(NotFoundError):
        adapter.get_stock_by_sku(make_auth(), "SKU-MISSING")


# ---------------------------------------------------------------------------
# 6) 错误映射 / 限流 / 重试
# ---------------------------------------------------------------------------
def test_error_mapping_auth():
    from app.adapters.platforms.shopee.client import RawResponse, map_error
    from app.adapters.platforms.shopee.exceptions import AuthenticationError

    with pytest.raises(AuthenticationError):
        map_error(RawResponse(error="error_auth", message="invalid token"), api_name="x")


def test_error_mapping_not_found_and_validation():
    from app.adapters.platforms.shopee.client import RawResponse, map_error

    with pytest.raises(NotFoundError):
        map_error(RawResponse(error="error_item_not_found"), api_name="x")
    with pytest.raises(ValidationError):
        map_error(RawResponse(error="error_param"), api_name="x")


def test_rate_limit_retries_then_succeeds():
    client = MockShopeeClient()
    # 第一次限流，第二次成功
    client.fail_script["/api/v2/product/get_item_list"] = [rate_limit()]
    adapter = make_adapter(client=client)
    page = adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))
    assert page.items == []  # 默认空成功
    assert len(client.calls) == 2  # 重试了一次


def test_transient_retries_exhausted_raises():
    client = MockShopeeClient()
    client.fail_script["/api/v2/product/get_item_list"] = [transient(), transient(), transient(), transient()]
    adapter = make_adapter(client=client)
    from app.adapters.platforms.shopee.exceptions import TransientError

    with pytest.raises(TransientError):
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))


def test_rate_limit_exhausted_raises_rate_limit():
    client = MockShopeeClient()
    client.fail_script["/api/v2/product/get_item_list"] = [rate_limit(), rate_limit(), rate_limit(), rate_limit()]
    adapter = make_adapter(client=client)
    with pytest.raises(RateLimitError):
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))


# ---------------------------------------------------------------------------
# 7) 凭证缺失 / Token 失效
# ---------------------------------------------------------------------------
def test_credential_missing_fail_closed():
    adapter = make_adapter(cred=FakeCredentialProvider(access_token=None))
    with pytest.raises(CredentialMissingError):
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))


def test_token_invalid_fail_closed():
    adapter = make_adapter(cred=FakeCredentialProvider(valid=False))
    with pytest.raises(CredentialMissingError):
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))


def test_app_credential_missing():
    adapter = make_adapter(cred=FakeCredentialProvider(partner_key=None))
    with pytest.raises(CredentialMissingError):
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))


# ---------------------------------------------------------------------------
# 8) 不支持能力 / Disabled 能力
# ---------------------------------------------------------------------------
def test_product_write_disabled_fails_closed():
    adapter = make_adapter()
    cs = adapter.capabilities(make_auth())
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_WRITE)


def test_adapter_order_read_masked_ok_but_pii_gated():
    client = MockShopeeClient(static={
        "/api/v2/order/get_order_detail": {
            "order_list": [{
                "order_sn": "SN1",
                "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"},
            }]
        }
    })
    adapter = make_adapter(client=client)
    auth = make_auth(granted=frozenset({Capability.ORDER_READ}))
    # 基础脱敏读：允许
    masked = adapter.get_order(auth, ["SN1"])
    assert masked[0].recipient_address.masked is True
    # 请求未脱敏 PII 但未获批：fail-closed
    with pytest.raises(CapabilityRequiresApprovalError):
        adapter.get_order(auth, ["SN1"], include_pii=True, pii_approved=False)
    # 获批后可见明文
    full = adapter.get_order(auth, ["SN1"], include_pii=True, pii_approved=True)
    assert full[0].recipient_address.masked is False
    assert full[0].recipient_address.name == "Alice"


# ---------------------------------------------------------------------------
# 9) Local / CB 差异（同一接口 + 能力配置）
# ---------------------------------------------------------------------------
def test_local_and_cb_same_interface():
    client = MockShopeeClient()
    local = make_adapter(cls=LocalShopAdapter, client=client)
    cb = make_adapter(cls=CrossBorderShopAdapter, client=MockShopeeClient())
    local_page = local.list_products(make_auth(ShopType.LOCAL), ProductListQuery(offset=0, page_size=10))
    cb_page = cb.list_products(make_auth(ShopType.CROSS_BORDER), ProductListQuery(offset=0, page_size=10))
    # 同一接口返回同一结构；无 shop_type 分支
    assert type(local_page).__name__ == type(cb_page).__name__ == "PageResult"


def test_capability_driven_no_shop_type_branch_in_source():
    """静态断言：Adapter/服务层源码不含 `if shop_type` 分支（能力驱动要求）。"""
    import inspect
    from app.adapters.platforms.shopee.adapters import base as base_mod
    from app.adapters.platforms.shopee.services import product as pmod
    from app.adapters.platforms.shopee.services import order as omod
    from app.adapters.platforms.shopee.services import inventory as imod

    for mod in (base_mod, pmod, omod, imod):
        src = inspect.getsource(mod)
        assert "if shop_type" not in src
        assert "shop_type ==" not in src


# ---------------------------------------------------------------------------
# 10) Secret 泄露检测（DTO / 异常 / repr 无明文）
# ---------------------------------------------------------------------------
def test_no_secret_leak_in_dtos_and_reprs():
    client = MockShopeeClient()
    adapter = make_adapter(client=client)
    auth = make_auth()
    page = adapter.list_products(auth, ProductListQuery(offset=0, page_size=1))
    # 检查对象 repr / 结果字符串不含明文 secret
    blob = repr(page) + repr(auth) + repr(auth.token_ref)
    for secret in SECRET_VALUES:
        assert secret not in blob

    # AccessTokenRef repr 不含 token
    assert "MOCK_ACCESS_TOKEN" not in repr(auth.token_ref)
    assert "credential_id" in repr(auth.token_ref)


def test_exception_does_not_leak_secret():
    adapter = make_adapter(cred=FakeCredentialProvider(access_token=None))
    try:
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=1))
    except CredentialMissingError as exc:
        text = str(exc) + repr(exc.to_dict())
        for secret in SECRET_VALUES:
            assert secret not in text


def test_shop_authorization_context_repr_no_token():
    auth = make_auth()
    assert "MOCK_ACCESS_TOKEN" not in repr(auth)
    assert "shop_type=local" in repr(auth)


# ---------------------------------------------------------------------------
# 11) Mock 标记 / 真实平台状态
# ---------------------------------------------------------------------------
def test_mock_marker_and_real_status():
    from app.adapters.platforms.shopee import REAL_PLATFORM_STATUS, MOCK_MARKER

    assert REAL_PLATFORM_STATUS == "NOT_VERIFIED"
    assert MOCK_MARKER == "MOCK"


def test_responses_are_marked_mock():
    client = MockShopeeClient()
    adapter = make_adapter(client=client)
    page = adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))
    assert page.raw.get("mock") is True


# ===========================================================================
# TASK-03 (L2)：Mock calls 记录不得保留明文 access_token / Authorization / Secret
# ===========================================================================
def test_mock_calls_redact_access_token_no_plaintext():
    client = MockShopeeClient()
    adapter = make_adapter(client=client)
    adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))
    call = client.calls[0]
    # 请求参数验证能力不受影响：offset/page_size/sign 仍可读
    assert call["params"]["offset"] == 0 and call["params"]["page_size"] == 10
    assert "sign=" in call["params"]["_query"]
    # 敏感值已脱敏：明文 access_token 不进 calls
    assert ACCESS_TOKEN not in call["params"]["_query"]
    assert "access_token=***REDACTED***" in call["params"]["_query"]
    import json as _json
    blob = _json.dumps(client.calls, ensure_ascii=False, default=str)
    assert ACCESS_TOKEN not in blob
    assert PARTNER_KEY not in blob


def test_mock_redact_handles_nested_and_top_level_sensitive_keys():
    from app.adapters.platforms.shopee.mock.client import redact

    src = {
        "authorization": "Bearer PLAINTEXT-TOKEN",
        "nested": {"access_token": "PLAINTEXT-XYZ", "partner_key": "PK-RAW", "offset": 3},
        "query": "foo=1&access_token=PLAINTEXT-XYZ&sign=abc",
    }
    out = redact(src)
    assert out["authorization"] == "***REDACTED***"
    assert out["nested"]["access_token"] == "***REDACTED***"
    assert out["nested"]["partner_key"] == "***REDACTED***"
    assert out["nested"]["offset"] == 3  # 非敏感保留
    assert "PLAINTEXT-XYZ" not in out["query"]
    assert "sign=abc" in out["query"]  # 非敏感保留
    # 不改变原对象
    assert src["nested"]["access_token"] == "PLAINTEXT-XYZ"


# ===========================================================================
# TASK-04 (L1)：可重试错误（含官方错误包络）进入统一重试；不可重试不重试
# ===========================================================================
class _EnvelopeClient:
    """按脚本返回「官方错误包络」的假客户端（不抛异常，靠 error 字段）。"""

    def __init__(self, script):
        self._script = list(script)
        self.n = 0

    def call(self, api_path, method="GET", params=None):
        from app.adapters.platforms.shopee.client import RawResponse

        self.n += 1
        item = self._script[min(self.n - 1, len(self._script) - 1)]
        if isinstance(item, RawResponse):
            return item
        return RawResponse(error=item)


def test_resilient_call_envelope_rate_limit_retried_then_raises():
    from app.adapters.platforms.shopee.client import RetryPolicy, resilient_call

    client = _EnvelopeClient(["error_rate_limit"])
    pol = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    with pytest.raises(RateLimitError):
        resilient_call(client, "/p", api_name="t", retry=pol)
    assert client.n == 3  # 错误包络限流也进入重试，用尽 max_attempts


def test_resilient_call_envelope_transient_retried_then_success():
    from app.adapters.platforms.shopee.client import RawResponse, RetryPolicy, resilient_call

    client = _EnvelopeClient(["error_server", RawResponse(error="", response={"ok": True})])
    pol = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    resp = resilient_call(client, "/p", api_name="t", retry=pol)
    assert resp.ok and client.n == 2


def test_resilient_call_envelope_non_retryable_no_retry():
    from app.adapters.platforms.shopee.client import RetryPolicy, resilient_call

    client = _EnvelopeClient(["error_not_found"])
    pol = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    with pytest.raises(NotFoundError):
        resilient_call(client, "/p", api_name="t", retry=pol)
    assert client.n == 1  # 不可重试错误不重试（fail-closed）


# ===========================================================================
# TASK-05 (L3)：granted_capabilities 参与授权（fail-closed）+ Local/CB 元数据差异
# ===========================================================================
def test_granted_capabilities_participates_fail_closed():
    # scope 含 product，但店铺授权快照未含 PRODUCT_READ -> 仍拒绝（快照参与授权）
    auth = make_auth(permissions=frozenset({"product"}),
                     granted=frozenset({Capability.ORDER_READ}))
    cs = make_adapter().capabilities(auth)
    assert not cs.supports(Capability.PRODUCT_READ)
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_READ)


def test_granted_capabilities_cannot_escalate():
    # 快照含 PRODUCT_READ/PRODUCT_WRITE，但 scope 为空 -> 均拒绝（不越 scope / DISABLED）
    auth = make_auth(permissions=frozenset(),
                     granted=frozenset({Capability.PRODUCT_READ, Capability.PRODUCT_WRITE}))
    cs = make_adapter().capabilities(auth)
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_READ)   # scope 未授予
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_WRITE)  # DISABLED


def test_unauthorized_capability_call_rejected_fail_closed():
    # 空授权快照 -> 任何调用 fail-closed
    auth = make_auth(permissions=frozenset({"product"}), granted=frozenset())
    with pytest.raises(CapabilityNotSupportedError):
        make_adapter().list_products(auth, ProductListQuery(offset=0, page_size=5))


def test_local_cb_capability_difference_metadata_driven():
    # 同一权限下，差异由元数据（shop_type）驱动，而非代码分支；Local 支持不推断 CB
    from app.adapters.platforms.shopee.registry import CapabilityMeta

    reg = CapabilityRegistry()
    meta = reg.get(Capability.INVENTORY_READ)
    reg.matrix[Capability.INVENTORY_READ] = CapabilityMeta(
        capability=meta.capability,
        shop_types=frozenset({ShopType.LOCAL}),
        regions=frozenset(),
        required_scopes=meta.required_scopes,
        required_credentials=meta.required_credentials,
        verification_status=meta.verification_status,
        enabled=True,
    )
    local = reg.resolve(ShopType.LOCAL, "TW", frozenset({"product"}))
    cb = reg.resolve(ShopType.CROSS_BORDER, "TW", frozenset({"product"}))
    assert local.supports(Capability.INVENTORY_READ)
    assert not cb.supports(Capability.INVENTORY_READ)
