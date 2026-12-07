"""P2.6-004 QA · 能力驱动 Shopee Adapter 商品/订单/库存 Mock 全场景测试（QA-OWNED）。

独立复核 CTO P2.6-004 任务书 + `docs/P2_6_003_004_CONTRACT.md` §2 + ADR-0004，
对 Platform 交付的能力驱动 Adapter（`backend/app/adapters/platforms/shopee/**`）做**独立**回归，
不复用 backend 单测的断言组织（自建 QA 夹具/边界）。全部以内存 Mock 客户端执行，**无网络**。

覆盖（契约 §2.6 必需场景，逐项真实断言）：
- 签名：base string（Shop/Merchant/Public）/ HMAC-SHA256 独立向量 / 缺 token 报错 / 签名字段；
- 请求参数：offset/page_size/item_status/订单时间窗字段真实进入请求；
- 分页：多页 more/next_offset/total_count；page_size 超限拒绝；
- 业务错误：error_auth / not_found / param / permission / busy / 未知 → 语义异常映射；
- Token 失效：validate=False / 空 token → fail-closed（CredentialMissingError/AuthenticationError）；
- 限流：RateLimitError 重试后成功 / 重试耗尽抛 RateLimitError；
- 超时：TransientError 重试耗尽抛 TransientError；
- 重试：重试次数与退避 sleep 精确断言；
- 不支持能力：PRODUCT_WRITE/INVENTORY_WRITE DISABLED fail-closed；UNVERIFIED fail-closed；scope 未授予拒绝；写方法不存在（未进 Phase 3）；
- Local/CB 差异：同接口/同结构；能力元数据驱动（Local 不推断 CB）；源码无 `if shop_type` 分支；
- 凭证缺失：access_token 缺失 / partner_key 缺失；
- Secret 泄露检测：DTO/repr/异常/AccessTokenRef/ToolCredential/StoreToken 无明文；买家 PII 默认脱敏无明文；
- Mock 标注：REAL_PLATFORM_STATUS=NOT_VERIFIED、MOCK_MARKER、响应 raw['mock']=True（Mock≠真实联调）。

真实 Shopee = NOT VERIFIED（无 Partner Key / 未联调）；真实 MySQL8/Redis/Celery = NOT VERIFIED。
"""
from __future__ import annotations

import hashlib
import hmac
import inspect

import pytest

from app.adapters.platforms.shopee import MOCK_MARKER, REAL_PLATFORM_STATUS, signer
from app.adapters.platforms.shopee.adapters import (
    CrossBorderShopAdapter,
    LocalShopAdapter,
)
from app.adapters.platforms.shopee.auth import ToolCredential, StoreToken
from app.adapters.platforms.shopee.capabilities import CapabilitySet
from app.adapters.platforms.shopee.client import (
    RawResponse,
    RetryPolicy,
    map_error,
    resilient_call,
)
from app.adapters.platforms.shopee.dto.common import (
    MAX_ORDER_TIME_RANGE_SECONDS,
    OrderListQuery,
    ProductListQuery,
)
from app.adapters.platforms.shopee.exceptions import (
    AuthenticationError,
    CapabilityNotSupportedError,
    CapabilityRequiresApprovalError,
    CredentialMissingError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    TransientError,
    UpstreamError,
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
from app.adapters.platforms.shopee.registry import CapabilityMeta, CapabilityRegistry

# 明显为测试值的假凭证（真实平台 NOT VERIFIED）
PARTNER_ID = 123456
PARTNER_KEY = "QA_MOCK_PARTNER_KEY_NOT_REAL_9f8e7d"
ACCESS_TOKEN = "QA_MOCK_ACCESS_TOKEN_NOT_REAL_abc123"
SECRET_VALUES = [PARTNER_KEY, ACCESS_TOKEN]


# ---------------------------------------------------------------------------
# QA 夹具（独立于 backend 单测）
# ---------------------------------------------------------------------------
class FakeCredentialProvider:
    """内存凭证 Provider（不触库）；可模拟缺失/失效。"""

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
        if not self._valid or not self._access_token:
            raise CredentialMissingError("店铺 access_token 缺失")
        return StoreToken(access_token=self._access_token)

    def app_credentials(self):
        if not self._partner_key:
            raise CredentialMissingError("平台应用凭证未配置")
        return ToolCredential(partner_id=self._partner_id, partner_key=self._partner_key)


def make_auth(shop_type=ShopType.LOCAL, region="TW",
              permissions=frozenset({"product", "order", "logistics"}),
              granted=frozenset({Capability.PRODUCT_READ, Capability.ORDER_READ,
                                 Capability.INVENTORY_READ})):
    identity = ShopIdentity(shop_id=9001, merchant_id=None, region=region, shop_type=shop_type)
    return ShopAuthorizationContext(
        organization_id=1,
        identity=identity,
        auth_type="seller",
        granted_app_permissions=permissions,
        granted_capabilities=granted,
        token_ref=AccessTokenRef(credential_id=777),
    )


def make_adapter(cls=LocalShopAdapter, client=None, cred=None,
                 retry=None, region="TW"):
    return cls(
        client=client or MockShopeeClient(),
        credential_provider=cred or FakeCredentialProvider(),
        retry=retry,
        region=region,
    )


PRODUCT_ITEM_PAGE = "/api/v2/product/get_item_list"
ORDER_LIST_PATH = "/api/v2/order/get_order_list"


# ---------------------------------------------------------------------------
# 1) 签名（base string / HMAC 独立向量 / 缺 token / 签名字段）
# ---------------------------------------------------------------------------
def test_signature_shop_base_string():
    assert signer.build_base_string(signer.SHOP, PARTNER_ID, "/api/v2/shop/get_shop_info",
                                    timestamp=1655714431, access_token="TOK", shop_id=42) \
        == f"{PARTNER_ID}/api/v2/shop/get_shop_info1655714431TOK42"


def test_signature_merchant_and_public_base_string():
    assert signer.build_base_string(signer.PUBLIC, PARTNER_ID, "/p", 100) == f"{PARTNER_ID}/p100"
    assert signer.build_base_string(signer.MERCHANT, PARTNER_ID, "/m", 100,
                                    access_token="T", merchant_id=9) == f"{PARTNER_ID}/m100T9"


def test_signature_requires_token_and_shopid():
    with pytest.raises(ValueError):
        signer.build_base_string(signer.SHOP, 1, "/p", 1, access_token=None, shop_id=2)
    with pytest.raises(ValueError):
        signer.build_base_string(signer.MERCHANT, 1, "/m", 1, access_token="T", merchant_id=None)
    with pytest.raises(ValueError):
        signer.build_base_string("unknown", 1, "/x", 1)


def test_signature_hmac_sha256_independent_vector():
    base = f"{PARTNER_ID}/api/v2/shop/get_shop_info1655714431TOK42"
    expected = hmac.new(PARTNER_KEY.encode(), base.encode(), hashlib.sha256).hexdigest()
    assert signer.sign(PARTNER_KEY, base) == expected
    # 十六进制小写 64 位
    assert len(expected) == 64 and expected == expected.lower()


def test_signed_query_contains_partner_timestamp_sign_and_extra():
    q = signer.build_signed_query(signer.SHOP, partner_id=PARTNER_ID, partner_key=PARTNER_KEY,
                                  path="/p", access_token="TOK", shop_id=42,
                                  timestamp=111, extra={"offset": 0, "page_size": 5})
    assert "partner_id=123456" in q and "timestamp=111" in q
    assert "sign=" in q and "offset=0" in q and "page_size=5" in q


def test_adapter_request_records_signed_query_and_params():
    client = MockShopeeClient()
    make_adapter(client=client).list_products(make_auth(), ProductListQuery(offset=3, page_size=7))
    call = client.calls[0]
    assert call["api_path"] == PRODUCT_ITEM_PAGE
    assert call["params"]["offset"] == 3 and call["params"]["page_size"] == 7
    assert "sign=" in call["params"]["_query"]


# ---------------------------------------------------------------------------
# 2) 请求参数（订单时间窗字段 / item_status）
# ---------------------------------------------------------------------------
def test_request_params_passed_through():
    client = MockShopeeClient()
    make_adapter(client=client).list_products(
        make_auth(), ProductListQuery(offset=0, page_size=10, item_status=["NORMAL", "BANNED"])
    )
    assert client.calls[0]["params"]["item_status"] == "NORMAL,BANNED"

    client2 = MockShopeeClient()
    make_adapter(client=client2).list_orders(
        make_auth(granted=frozenset({Capability.ORDER_READ})),
        OrderListQuery(time_range_field="update_time", time_from=10, time_to=20, page_size=5),
    )
    p = client2.calls[0]["params"]
    assert p["time_range_field"] == "update_time" and p["time_from"] == 10 and p["time_to"] == 20


# ---------------------------------------------------------------------------
# 3) 分页
# ---------------------------------------------------------------------------
def test_pagination_three_pages():
    client = MockShopeeClient(pages={PRODUCT_ITEM_PAGE: [
        [{"item_id": 1}, {"item_id": 2}],
        [{"item_id": 3}, {"item_id": 4}],
        [{"item_id": 5}],
    ]})
    adapter = make_adapter(client=client)
    auth = make_auth()
    p1 = adapter.list_products(auth, ProductListQuery(offset=0, page_size=2))
    assert [i.item_id for i in p1.items] == [1, 2] and p1.more is True and p1.next_offset == 2
    assert p1.total_count == 5
    p2 = adapter.list_products(auth, ProductListQuery(offset=2, page_size=2))
    assert [i.item_id for i in p2.items] == [3, 4] and p2.more is True
    p3 = adapter.list_products(auth, ProductListQuery(offset=4, page_size=2))
    assert [i.item_id for i in p3.items] == [5] and p3.more is False


def test_product_page_size_bounds():
    for bad in (0, 101, -1):
        with pytest.raises(ValidationError):
            ProductListQuery(offset=0, page_size=bad)
    ProductListQuery(offset=0, page_size=100)  # 边界允许


def test_order_time_range_15_day_boundary():
    # 恰好 15 天允许；超过 1 秒拒绝
    OrderListQuery(time_range_field="create_time", time_from=0, time_to=MAX_ORDER_TIME_RANGE_SECONDS)
    with pytest.raises(ValidationError):
        OrderListQuery(time_range_field="create_time", time_from=0,
                       time_to=MAX_ORDER_TIME_RANGE_SECONDS + 1)
    with pytest.raises(ValidationError):
        OrderListQuery(time_range_field="bad", time_from=0, time_to=1)
    with pytest.raises(ValidationError):
        OrderListQuery(time_range_field="create_time", time_from=100, time_to=1)


# ---------------------------------------------------------------------------
# 4) 业务错误映射（语义异常）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("error_code,exc", [
    ("error_auth", AuthenticationError),
    ("token_expired", AuthenticationError),
    ("error_permission", PermissionDeniedError),
    ("error_item_not_found", NotFoundError),
    ("order_not_found", NotFoundError),
    ("error_param", ValidationError),
    ("error_rate_limit", RateLimitError),
    ("too_many_requests", RateLimitError),
    ("system_busy", TransientError),
    ("error_timeout", TransientError),
    ("error_server", TransientError),
    ("some_unknown_error", UpstreamError),
])
def test_map_error_semantics(error_code, exc):
    with pytest.raises(exc):
        map_error(RawResponse(error=error_code, message="x", request_id="rid"), api_name="demo")


def test_map_error_ok_is_noop():
    assert map_error(RawResponse(error="", response={"ok": 1}), api_name="demo") is None


# ---------------------------------------------------------------------------
# 5) Token 失效 / 凭证缺失
# ---------------------------------------------------------------------------
def test_token_invalid_fail_closed():
    with pytest.raises(CredentialMissingError):
        make_adapter(cred=FakeCredentialProvider(valid=False)) \
            .list_products(make_auth(), ProductListQuery(offset=0, page_size=5))


def test_access_token_missing_fail_closed():
    with pytest.raises(CredentialMissingError):
        make_adapter(cred=FakeCredentialProvider(access_token=None)) \
            .list_products(make_auth(), ProductListQuery(offset=0, page_size=5))
    with pytest.raises(CredentialMissingError):
        make_adapter(cred=FakeCredentialProvider(access_token="")) \
            .list_products(make_auth(), ProductListQuery(offset=0, page_size=5))


def test_partner_key_missing_fail_closed():
    with pytest.raises(CredentialMissingError):
        make_adapter(cred=FakeCredentialProvider(partner_key=None)) \
            .list_products(make_auth(), ProductListQuery(offset=0, page_size=5))


# ---------------------------------------------------------------------------
# 6) 限流 / 超时 / 重试（精确次数与退避）
# ---------------------------------------------------------------------------
def test_rate_limit_retried_then_success():
    client = MockShopeeClient()
    client.fail_script[PRODUCT_ITEM_PAGE] = [rate_limit()]
    sleeps: list[float] = []
    retry = RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0, sleep=sleeps.append)
    page = make_adapter(client=client, retry=retry).list_products(
        make_auth(), ProductListQuery(offset=0, page_size=5))
    assert len(client.calls) == 2  # 一次重试
    assert len(sleeps) == 1
    assert page.items == []


def test_rate_limit_exhausted_raises():
    client = MockShopeeClient()
    client.fail_script[PRODUCT_ITEM_PAGE] = [rate_limit(), rate_limit(), rate_limit()]
    retry = RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0, sleep=lambda _s: None)
    with pytest.raises(RateLimitError):
        make_adapter(client=client, retry=retry).list_products(
            make_auth(), ProductListQuery(offset=0, page_size=5))
    assert len(client.calls) == 3  # 用尽全部尝试


def test_timeout_transient_exhausted_raises():
    client = MockShopeeClient()
    client.fail_script[PRODUCT_ITEM_PAGE] = [transient(), transient(), transient()]
    retry = RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0, sleep=lambda _s: None)
    with pytest.raises(TransientError):
        make_adapter(client=client, retry=retry).list_products(
            make_auth(), ProductListQuery(offset=0, page_size=5))


def test_retry_backoff_delay_for_capped():
    rp = RetryPolicy(max_attempts=5, base_delay=0.1, max_delay=0.15)
    # 指数退避被 max_delay 截断
    assert rp.delay_for(0, TransientError()) == pytest.approx(0.1)
    assert rp.delay_for(3, TransientError()) == pytest.approx(0.15)
    # RateLimit 使用 retry_after（若提供）
    assert rp.delay_for(0, rate_limit(retry_after=0.05)) == pytest.approx(0.05)


def test_resilient_call_nontransient_error_not_retried():
    class _ErrClient:
        def __init__(self):
            self.n = 0
        def call(self, *a, **k):
            self.n += 1
            return RawResponse(error="error_item_not_found")
    c = _ErrClient()
    with pytest.raises(NotFoundError):
        resilient_call(c, "/x", api_name="demo", retry=RetryPolicy(sleep=lambda _s: None))
    assert c.n == 1  # 非瞬态错误不重试（fail-closed）


# ---------------------------------------------------------------------------
# 7) 不支持能力 / DISABLED / UNVERIFIED / scope（fail-closed）
# ---------------------------------------------------------------------------
def test_write_capabilities_disabled_fail_closed():
    cs = make_adapter().capabilities(make_auth())
    for cap in (Capability.PRODUCT_WRITE, Capability.INVENTORY_WRITE):
        assert not cs.supports(cap)
        with pytest.raises(CapabilityNotSupportedError):
            cs.require(cap)


def test_write_methods_absent_phase3_not_entered():
    adapter = make_adapter()
    for m in ("update_stock", "update_price", "update_item", "publish_product"):
        assert not hasattr(adapter, m), f"未进入 Phase 3：不应实现写方法 {m}"


def test_registry_unverified_fail_closed():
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


def test_registry_scope_not_granted_fail_closed():
    cs = CapabilityRegistry().resolve(ShopType.LOCAL, "TW", frozenset())  # 无 App scope
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_READ)


def test_registry_region_restriction_metadata_driven():
    reg = CapabilityRegistry()
    meta = reg.get(Capability.PRODUCT_READ)
    reg.matrix[Capability.PRODUCT_READ] = CapabilityMeta(
        capability=meta.capability, shop_types=meta.shop_types, regions=frozenset({"SG"}),
        required_scopes=meta.required_scopes, required_credentials=meta.required_credentials,
        verification_status=meta.verification_status, enabled=True,
    )
    with pytest.raises(CapabilityNotSupportedError):
        reg.resolve(ShopType.LOCAL, "TW", frozenset({"product"})).require(Capability.PRODUCT_READ)
    # SG 站点授予
    reg.resolve(ShopType.LOCAL, "SG", frozenset({"product"})).require(Capability.PRODUCT_READ)


def test_registry_all_metadata_fields_and_official_url():
    for m in CapabilityRegistry().all_metadata():
        for key in ("capability", "shop_types", "regions", "required_scopes",
                    "required_credentials", "verification_status", "enabled",
                    "requires_approval", "unsupported_reason", "official_url"):
            assert key in m


# ---------------------------------------------------------------------------
# 8) 订单 PII 默认脱敏 + 需审批（fail-closed）
# ---------------------------------------------------------------------------
def test_order_pii_masked_by_default():
    client = MockShopeeClient(static={
        "/api/v2/order/get_order_detail": {"order_list": [{
            "order_sn": "SN1",
            "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"},
            "item_list": [{"item_id": 1, "item_name": "Shirt"}],
        }]}
    })
    details = make_adapter(client=client).get_order(
        make_auth(granted=frozenset({Capability.ORDER_READ})), ["SN1"])
    addr = details[0].recipient_address
    assert addr is not None and addr.masked is True
    assert addr.name == "***MASKED***" and addr.phone == "***MASKED***"
    assert "Alice" not in str(addr) and "0900000000" not in str(addr)


def test_order_pii_requires_approval_fail_closed():
    client = MockShopeeClient(static={
        "/api/v2/order/get_order_detail": {"order_list": [{
            "order_sn": "SN1",
            "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"},
        }]}
    })
    adapter = make_adapter(client=client)
    auth = make_auth(granted=frozenset({Capability.ORDER_READ}))
    # 请求明文但未获批 -> fail-closed
    with pytest.raises(CapabilityRequiresApprovalError):
        adapter.get_order(auth, ["SN1"], include_pii=True, pii_approved=False)
    # 获批后允许明文
    full = adapter.get_order(auth, ["SN1"], include_pii=True, pii_approved=True)
    assert full[0].recipient_address.masked is False and full[0].recipient_address.name == "Alice"


def test_capability_set_require_pii_gate():
    cs = CapabilitySet(granted=frozenset({Capability.ORDER_READ}))
    assert cs.pii_approved(Capability.ORDER_READ) is False
    with pytest.raises(CapabilityRequiresApprovalError):
        cs.require_pii(Capability.ORDER_READ)
    cs2 = CapabilitySet(granted=frozenset({Capability.ORDER_READ}),
                        approvals=frozenset({Capability.ORDER_READ}))
    cs2.require_pii(Capability.ORDER_READ)  # 不抛


# ---------------------------------------------------------------------------
# 9) 商品 / 库存 接口
# ---------------------------------------------------------------------------
def test_get_product_details_and_variations():
    client = MockShopeeClient(static={
        "/api/v2/product/get_item_base_info": {"item_list": [
            {"item_id": 1, "item_name": "T-Shirt", "item_status": "NORMAL"}]},
        "/api/v2/product/get_model_list": {
            "tier_variation": [{"name": "Color"}],
            "model": [{"model_id": 11, "model_sku": "SKU-1", "model_status": "NORMAL"}]},
    })
    adapter = make_adapter(client=client)
    details = adapter.get_product(make_auth(), [1])
    assert details[0].item_id == 1 and details[0].item_name == "T-Shirt"
    pm = adapter.list_product_variations(make_auth(), 1)
    assert pm.model[0].model_id == 11 and pm.tier_variation[0]["name"] == "Color"


def test_inventory_preserves_raw_ids_status():
    client = MockShopeeClient(static={
        "/api/v2/product/get_item_base_info": {
            "item_id": 321, "item_status": "NORMAL",
            "stock_info_v2": {"summary_info": {"total_available_stock": 7, "total_reserved_stock": 2}}}
    })
    inv = make_adapter(client=client).get_inventory(make_auth(), 321)
    assert inv.item_id == 321 and inv.item_status == "NORMAL"
    assert inv.available == 7 and inv.reserved == 2


def test_get_stock_by_sku_and_missing():
    client = MockShopeeClient(static={
        "/api/v2/product/get_model_list": {"model": [
            {"item_id": 1, "model_id": 9, "model_sku": "SKU-A", "model_status": "NORMAL",
             "stock_info_v2": {"summary_info": {"total_available_stock": 4, "total_reserved_stock": 1}}}]}
    })
    adapter = make_adapter(client=client)
    stock = adapter.get_stock_by_sku(make_auth(), "SKU-A")
    assert stock.model_id == 9 and stock.available == 4
    with pytest.raises(NotFoundError):
        adapter.get_stock_by_sku(make_auth(), "SKU-MISSING")


# ---------------------------------------------------------------------------
# 10) Local / CB 差异（同接口 + 元数据驱动）
# ---------------------------------------------------------------------------
def test_local_and_cb_same_interface_same_structure():
    local = make_adapter(cls=LocalShopAdapter, client=MockShopeeClient())
    cb = make_adapter(cls=CrossBorderShopAdapter, client=MockShopeeClient())
    lp = local.list_products(make_auth(ShopType.LOCAL), ProductListQuery(offset=0, page_size=5))
    cp = cb.list_products(make_auth(ShopType.CROSS_BORDER), ProductListQuery(offset=0, page_size=5))
    assert type(lp).__name__ == type(cp).__name__ == "PageResult"


def test_local_support_does_not_imply_cb():
    """Local 支持某能力不得推断 CB 支持：把 product.read 限制为仅 LOCAL，CB 必须被拒。"""
    reg = CapabilityRegistry()
    meta = reg.get(Capability.PRODUCT_READ)
    reg.matrix[Capability.PRODUCT_READ] = CapabilityMeta(
        capability=meta.capability, shop_types=frozenset({ShopType.LOCAL}), regions=meta.regions,
        required_scopes=meta.required_scopes, required_credentials=meta.required_credentials,
        verification_status=meta.verification_status, enabled=True,
    )
    assert reg.resolve(ShopType.LOCAL, "TW", frozenset({"product"})).supports(Capability.PRODUCT_READ)
    assert not reg.resolve(ShopType.CROSS_BORDER, "TW", frozenset({"product"})).supports(Capability.PRODUCT_READ)


def test_no_shop_type_branch_in_source():
    from app.adapters.platforms.shopee.adapters import base as base_mod, local_shop, cross_border_shop
    from app.adapters.platforms.shopee.services import product as pmod, order as omod, inventory as imod
    for mod in (base_mod, local_shop, cross_border_shop, pmod, omod, imod):
        src = inspect.getsource(mod)
        assert "if shop_type" not in src
        assert "shop_type ==" not in src


# ---------------------------------------------------------------------------
# 11) Secret 泄露检测（DTO / repr / 异常 / 令牌引用）
# ---------------------------------------------------------------------------
def test_no_secret_leak_in_results_auth_and_reprs():
    client = MockShopeeClient()
    adapter = make_adapter(client=client)
    auth = make_auth()
    page = adapter.list_products(auth, ProductListQuery(offset=0, page_size=1))
    blob = " ".join([
        repr(page), repr(page.items), repr(auth), repr(auth.token_ref),
        repr(ToolCredential(partner_id=PARTNER_ID, partner_key=PARTNER_KEY)),
        repr(StoreToken(access_token=ACCESS_TOKEN)),
    ])
    for secret in SECRET_VALUES:
        assert secret not in blob
    # 不透明令牌引用不含明文
    assert "credential_id" in repr(auth.token_ref)


def test_exception_no_secret_leak():
    adapter = make_adapter(cred=FakeCredentialProvider(access_token=None))
    try:
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=1))
    except CredentialMissingError as exc:
        text = str(exc) + repr(exc.to_dict())
        for secret in SECRET_VALUES:
            assert secret not in text


def test_shop_authorization_context_repr_safe():
    auth = make_auth()
    assert ACCESS_TOKEN not in repr(auth)
    assert "shop_type=local" in repr(auth)


# ---------------------------------------------------------------------------
# 12) Mock 标注 / 真实平台状态（Mock ≠ 真实联调）
# ---------------------------------------------------------------------------
def test_real_platform_status_not_verified_and_mock_marker():
    assert REAL_PLATFORM_STATUS == "NOT_VERIFIED"
    assert MOCK_MARKER == "MOCK"


def test_responses_marked_mock():
    page = make_adapter(client=MockShopeeClient()).list_products(
        make_auth(), ProductListQuery(offset=0, page_size=5))
    assert page.raw.get("mock") is True


# ---------------------------------------------------------------------------
# 13) TASK-03 (L2)：Mock calls 记录无明文 access_token / Secret（参数可验证性不受影响）
# ---------------------------------------------------------------------------
def test_qa_l2_mock_calls_no_plaintext_credentials():
    client = MockShopeeClient()
    make_adapter(client=client).list_products(make_auth(), ProductListQuery(offset=3, page_size=7))
    call = client.calls[0]
    assert call["params"]["offset"] == 3 and call["params"]["page_size"] == 7
    assert "sign=" in call["params"]["_query"]
    assert ACCESS_TOKEN not in str(client.calls)
    assert "access_token=***REDACTED***" in call["params"]["_query"]


# ---------------------------------------------------------------------------
# 14) TASK-04 (L1)：官方错误包络中的可重试错误进入统一重试；不可重试不重试
# ---------------------------------------------------------------------------
class _EnvScriptClient:
    def __init__(self, script):
        self._script = list(script)
        self.n = 0

    def call(self, api_path, method="GET", params=None):
        self.n += 1
        item = self._script[min(self.n - 1, len(self._script) - 1)]
        return item if isinstance(item, RawResponse) else RawResponse(error=item)


def test_qa_l1_envelope_rate_limit_retried_then_raises():
    c = _EnvScriptClient(["error_rate_limit"])
    pol = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    with pytest.raises(RateLimitError):
        resilient_call(c, "/p", api_name="t", retry=pol)
    assert c.n == 3


def test_qa_l1_envelope_non_retryable_single_call():
    c = _EnvScriptClient(["error_not_found"])
    pol = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    with pytest.raises(NotFoundError):
        resilient_call(c, "/p", api_name="t", retry=pol)
    assert c.n == 1


# ---------------------------------------------------------------------------
# 15) TASK-05 (L3)：granted_capabilities 参与授权（fail-closed）+ Local/CB 元数据差异
# ---------------------------------------------------------------------------
def test_qa_l3_granted_capabilities_participate_fail_closed():
    auth = make_auth(permissions=frozenset({"product"}),
                     granted=frozenset({Capability.ORDER_READ}))
    cs = make_adapter().capabilities(auth)
    assert not cs.supports(Capability.PRODUCT_READ)
    with pytest.raises(CapabilityNotSupportedError):
        cs.require(Capability.PRODUCT_READ)


def test_qa_l3_local_cb_difference_metadata_driven():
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
    assert reg.resolve(ShopType.LOCAL, "TW", frozenset({"product"})).supports(Capability.INVENTORY_READ)
    assert not reg.resolve(ShopType.CROSS_BORDER, "TW", frozenset({"product"})).supports(Capability.INVENTORY_READ)
