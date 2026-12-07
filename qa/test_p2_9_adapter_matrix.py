"""P2.9 TASK-11 · QA 矩阵 —— Shopee Adapter 独立矩阵（QA-OWNED，独立断言）。

覆盖（任务书「Shopee adapter」逐项）：
  签名（base string / HMAC-SHA256 独立重算 / 缺 token·shopid）+ Token（失效/缺失 fail-closed）+
  分页（多页 more/next_offset/total_count / page_size 上界）+ 错误码语义映射 +
  限流·超时·重试（精确次数 / retry_after 退避）+ schema（字段投影、未知字段忽略、raw 保留）+
  Local / CB（同接口同结构 + 元数据驱动、无 shop_type 分支）+ 写能力禁用（未进 Phase 3）+
  Secret 不泄露 + Mock 标注（REAL_PLATFORM_STATUS=NOT_VERIFIED）。

真实 Shopee = NOT VERIFIED（无 Partner Key / 未联网，全部内存 Mock）。
"""
from __future__ import annotations

import hashlib
import hmac
import inspect

import pytest

from app.adapters.platforms.shopee import MOCK_MARKER, REAL_PLATFORM_STATUS, signer
from app.adapters.platforms.shopee.adapters import CrossBorderShopAdapter, LocalShopAdapter
from app.adapters.platforms.shopee.auth import StoreToken, ToolCredential
from app.adapters.platforms.shopee.capabilities import CapabilitySet
from app.adapters.platforms.shopee.client import RawResponse, RetryPolicy, map_error, resilient_call
from app.adapters.platforms.shopee.dto.common import MAX_ORDER_TIME_RANGE_SECONDS, OrderListQuery, ProductListQuery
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

PARTNER_ID = 123456
PARTNER_KEY = "QA_MATRIX_PARTNER_KEY_NOT_REAL_9f8e7d"
ACCESS_TOKEN = "QA_MATRIX_ACCESS_TOKEN_NOT_REAL_abc123"
SECRETS = [PARTNER_KEY, ACCESS_TOKEN]

PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"


# ---------------------------------------------------------------------------
# 独立夹具
# ---------------------------------------------------------------------------
class FakeCredProvider:
    def __init__(self, *, partner_id=PARTNER_ID, partner_key=PARTNER_KEY,
                 access_token=ACCESS_TOKEN, valid=True):
        self._pid, self._pkey, self._tok, self._valid = partner_id, partner_key, access_token, valid

    def validate(self, ref):
        return self._valid

    def invalidate(self, ref):
        self._valid = False

    def refresh(self, ref):
        return None

    def resolve_access_token(self, ref):
        if not self._valid or not self._tok:
            raise CredentialMissingError("店铺 access_token 缺失")
        return StoreToken(access_token=self._tok)

    def app_credentials(self):
        if not self._pkey:
            raise CredentialMissingError("平台应用凭证未配置")
        return ToolCredential(partner_id=self._pid, partner_key=self._pkey)


def make_auth(shop_type=ShopType.LOCAL, region="TW"):
    identity = ShopIdentity(shop_id=9001, merchant_id=None, region=region, shop_type=shop_type)
    return ShopAuthorizationContext(
        organization_id=1,
        identity=identity,
        auth_type="seller",
        granted_app_permissions=frozenset({"product", "order", "logistics"}),
        granted_capabilities=frozenset(
            {Capability.PRODUCT_READ, Capability.ORDER_READ, Capability.INVENTORY_READ}
        ),
        token_ref=AccessTokenRef(credential_id=777),
    )


def make_adapter(cls=LocalShopAdapter, *, client=None, cred=None, retry=None, region="TW"):
    return cls(client=client or MockShopeeClient(), credential_provider=cred or FakeCredProvider(),
               retry=retry, region=region)


NOOP = lambda _s: None  # noqa: E731


# ---------------------------------------------------------------------------
# 1) 签名
# ---------------------------------------------------------------------------
def test_sign_base_strings():
    assert signer.build_base_string(signer.SHOP, PARTNER_ID, "/api/v2/shop/get_shop_info",
                                    timestamp=1655714431, access_token="TOK", shop_id=42) \
        == f"{PARTNER_ID}/api/v2/shop/get_shop_info1655714431TOK42"
    assert signer.build_base_string(signer.PUBLIC, PARTNER_ID, "/p", 100) == f"{PARTNER_ID}/p100"
    assert signer.build_base_string(signer.MERCHANT, PARTNER_ID, "/m", 100,
                                    access_token="T", merchant_id=9) == f"{PARTNER_ID}/m100T9"


def test_sign_requires_token_and_shopid_fail_closed():
    with pytest.raises(ValueError):
        signer.build_base_string(signer.SHOP, 1, "/p", 1, access_token=None, shop_id=2)
    with pytest.raises(ValueError):
        signer.build_base_string(signer.MERCHANT, 1, "/m", 1, access_token="T", merchant_id=None)
    with pytest.raises(ValueError):
        signer.build_base_string("unknown", 1, "/x", 1)


def test_sign_hmac_sha256_independent_vector():
    base = f"{PARTNER_ID}/api/v2/shop/get_shop_info1655714431TOK42"
    expected = hmac.new(PARTNER_KEY.encode(), base.encode(), hashlib.sha256).hexdigest()
    assert signer.sign(PARTNER_KEY, base) == expected
    assert len(expected) == 64 and expected == expected.lower()


def test_signed_query_has_partner_timestamp_sign_extra():
    q = signer.build_signed_query(signer.SHOP, partner_id=PARTNER_ID, partner_key=PARTNER_KEY,
                                  path="/p", access_token="TOK", shop_id=42,
                                  timestamp=111, extra={"offset": 0, "page_size": 5})
    for frag in ("partner_id=123456", "timestamp=111", "sign=", "offset=0", "page_size=5"):
        assert frag in q


def test_adapter_records_signed_query_and_params():
    client = MockShopeeClient()
    make_adapter(client=client).list_products(make_auth(), ProductListQuery(offset=3, page_size=7))
    call = client.calls[0]
    assert call["api_path"] == PATH_ITEM_LIST
    assert call["params"]["offset"] == 3 and call["params"]["page_size"] == 7
    assert "sign=" in call["params"]["_query"]
    assert "access_token=***REDACTED***" in call["params"]["_query"], "Mock calls 不保留明文 token"


# ---------------------------------------------------------------------------
# 2) Token / 凭证 fail-closed
# ---------------------------------------------------------------------------
def test_token_invalid_fail_closed():
    with pytest.raises(CredentialMissingError):
        make_adapter(cred=FakeCredProvider(valid=False)).list_products(
            make_auth(), ProductListQuery(offset=0, page_size=5))


def test_access_token_missing_fail_closed():
    for tok in (None, ""):
        with pytest.raises(CredentialMissingError):
            make_adapter(cred=FakeCredProvider(access_token=tok)).list_products(
                make_auth(), ProductListQuery(offset=0, page_size=5))


def test_partner_key_missing_fail_closed():
    with pytest.raises(CredentialMissingError):
        make_adapter(cred=FakeCredProvider(partner_key=None)).list_products(
            make_auth(), ProductListQuery(offset=0, page_size=5))


# ---------------------------------------------------------------------------
# 3) 分页 + page_size 上界
# ---------------------------------------------------------------------------
def test_pagination_three_pages():
    client = MockShopeeClient(pages={PATH_ITEM_LIST: [
        [{"item_id": 1}, {"item_id": 2}],
        [{"item_id": 3}, {"item_id": 4}],
        [{"item_id": 5}],
    ]})
    adapter = make_adapter(client=client)
    p1 = adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=2))
    assert [i.item_id for i in p1.items] == [1, 2] and p1.more is True and p1.next_offset == 2
    assert p1.total_count == 5
    p2 = adapter.list_products(make_auth(), ProductListQuery(offset=2, page_size=2))
    assert [i.item_id for i in p2.items] == [3, 4] and p2.more is True
    p3 = adapter.list_products(make_auth(), ProductListQuery(offset=4, page_size=2))
    assert [i.item_id for i in p3.items] == [5] and p3.more is False


def test_page_size_bounds():
    for bad in (0, 101, -1):
        with pytest.raises(ValidationError):
            ProductListQuery(offset=0, page_size=bad)
    ProductListQuery(offset=0, page_size=100)  # 边界允许


def test_order_time_range_15_day_boundary():
    OrderListQuery(time_range_field="create_time", time_from=0, time_to=MAX_ORDER_TIME_RANGE_SECONDS)
    with pytest.raises(ValidationError):
        OrderListQuery(time_range_field="create_time", time_from=0,
                       time_to=MAX_ORDER_TIME_RANGE_SECONDS + 1)
    with pytest.raises(ValidationError):
        OrderListQuery(time_range_field="bad", time_from=0, time_to=1)


# ---------------------------------------------------------------------------
# 4) 错误码语义映射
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
def test_error_semantic_mapping(error_code, exc):
    with pytest.raises(exc):
        map_error(RawResponse(error=error_code, message="x", request_id="rid"), api_name="demo")


def test_error_ok_noop():
    assert map_error(RawResponse(error="", response={"ok": 1}), api_name="demo") is None


# ---------------------------------------------------------------------------
# 5) 限流 / 超时 / 重试 / retry_after
# ---------------------------------------------------------------------------
def test_rate_limit_retried_then_success():
    client = MockShopeeClient()
    client.fail_script[PATH_ITEM_LIST] = [rate_limit()]
    sleeps = []
    retry = RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0, sleep=sleeps.append)
    make_adapter(client=client, retry=retry).list_products(make_auth(), ProductListQuery(offset=0, page_size=5))
    assert len(client.calls) == 2 and len(sleeps) == 1


def test_rate_limit_exhausted_raises():
    client = MockShopeeClient()
    client.fail_script[PATH_ITEM_LIST] = [rate_limit(), rate_limit(), rate_limit()]
    retry = RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0, sleep=NOOP)
    with pytest.raises(RateLimitError):
        make_adapter(client=client, retry=retry).list_products(make_auth(), ProductListQuery(offset=0, page_size=5))
    assert len(client.calls) == 3


def test_timeout_transient_exhausted_raises():
    client = MockShopeeClient()
    client.fail_script[PATH_ITEM_LIST] = [transient(), transient(), transient()]
    retry = RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0, sleep=NOOP)
    with pytest.raises(TransientError):
        make_adapter(client=client, retry=retry).list_products(make_auth(), ProductListQuery(offset=0, page_size=5))


def test_retry_after_backoff_honored():
    rp = RetryPolicy(max_attempts=5, base_delay=0.1, max_delay=0.15)
    # 指数退避被 max_delay 截断
    assert rp.delay_for(0, TransientError()) == pytest.approx(0.1)
    assert rp.delay_for(3, TransientError()) == pytest.approx(0.15)
    # RateLimit 使用 retry_after（若提供）
    assert rp.delay_for(0, rate_limit(retry_after=0.05)) == pytest.approx(0.05)


def test_nontransient_error_not_retried():
    class _ErrClient:
        def __init__(self):
            self.n = 0

        def call(self, *a, **k):
            self.n += 1
            return RawResponse(error="error_item_not_found")

    c = _ErrClient()
    with pytest.raises(NotFoundError):
        resilient_call(c, "/x", api_name="demo", retry=RetryPolicy(sleep=NOOP))
    assert c.n == 1, "非瞬态错误不重试（fail-closed）"


# ---------------------------------------------------------------------------
# 6) schema：字段投影 / 未知字段忽略 / raw 保留 + 库存映射
# ---------------------------------------------------------------------------
def test_schema_projection_ignores_unknown_keeps_raw():
    client = MockShopeeClient(static={PATH_ITEM_BASE: {"item_list": [
        {"item_id": 1, "item_name": "T-Shirt", "item_status": "NORMAL", "unknown_field": 123}]}})
    detail = make_adapter(client=client).get_product(make_auth(), [1])[0]
    assert detail.item_id == 1 and detail.item_name == "T-Shirt"
    assert "unknown_field" in detail.raw, "raw 保留原始全量"
    assert "unknown_field" not in detail.__dataclass_fields__, "未知字段被忽略（不臆造字段）"


def test_inventory_reads_stock_info_v2():
    client = MockShopeeClient(static={PATH_ITEM_BASE: {"item_list": [
        {"item_id": 321, "item_status": "NORMAL",
         "stock_info_v2": {"summary_info": {"total_available_stock": 7, "total_reserved_stock": 2}}}]}})
    inv = make_adapter(client=client).get_inventory(make_auth(), 321)
    assert inv.item_id == 321 and inv.available == 7 and inv.reserved == 2


def test_list_inventory_maps_item_level():
    client = MockShopeeClient(static={PATH_ITEM_BASE: {"item_list": [
        {"item_id": 1, "stock_info_v2": {"summary_info": {"total_available_stock": 5}}},
        {"item_id": 2, "stock_info_v2": {"summary_info": {"total_available_stock": 0}}},
    ]}})
    rows = make_adapter(client=client).list_inventory(make_auth(), [1, 2])
    got = {r.item_id: r.available for r in rows}
    assert got == {1: 5, 2: 0}


def test_get_stock_by_sku_found_and_missing():
    client = MockShopeeClient(static={PATH_MODEL_LIST: {"model": [
        {"item_id": 1, "model_id": 9, "model_sku": "SKU-A", "model_status": "NORMAL",
         "stock_info_v2": {"summary_info": {"total_available_stock": 4, "total_reserved_stock": 1}}}]}})
    adapter = make_adapter(client=client)
    stock = adapter.get_stock_by_sku(make_auth(), "SKU-A")
    assert stock.model_id == 9 and stock.available == 4
    with pytest.raises(NotFoundError):
        adapter.get_stock_by_sku(make_auth(), "SKU-MISSING")


# ---------------------------------------------------------------------------
# 7) Local / CB：同接口同结构 + 元数据驱动（不推断）
# ---------------------------------------------------------------------------
def test_local_cb_same_interface_same_structure():
    lp = make_adapter(cls=LocalShopAdapter).list_products(make_auth(ShopType.LOCAL), ProductListQuery(offset=0, page_size=5))
    cp = make_adapter(cls=CrossBorderShopAdapter).list_products(make_auth(ShopType.CROSS_BORDER), ProductListQuery(offset=0, page_size=5))
    assert type(lp).__name__ == type(cp).__name__ == "PageResult"


def test_local_support_does_not_imply_cb():
    reg = CapabilityRegistry()
    meta = reg.get(Capability.PRODUCT_READ)
    reg.matrix[Capability.PRODUCT_READ] = CapabilityMeta(
        capability=meta.capability, shop_types=frozenset({ShopType.LOCAL}), regions=meta.regions,
        required_scopes=meta.required_scopes, required_credentials=meta.required_credentials,
        verification_status=meta.verification_status, enabled=True)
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
# 8) 写能力禁用（未进 Phase 3）+ scope 未授予 fail-closed
# ---------------------------------------------------------------------------
def test_write_capabilities_disabled_and_absent():
    adapter = make_adapter()
    cs = adapter.capabilities(make_auth())
    for cap in (Capability.PRODUCT_WRITE, Capability.INVENTORY_WRITE):
        assert not cs.supports(cap)
        with pytest.raises(CapabilityNotSupportedError):
            cs.require(cap)
    for m in ("update_stock", "update_price", "update_item", "publish_product"):
        assert not hasattr(adapter, m), f"未进入 Phase 3：不应实现写方法 {m}"


def test_scope_not_granted_fail_closed():
    auth = make_auth()
    auth2 = ShopAuthorizationContext(
        organization_id=1, identity=auth.identity, auth_type="seller",
        granted_app_permissions=frozenset(),  # 无 app scope
        granted_capabilities=frozenset({Capability.PRODUCT_READ}),
        token_ref=auth.token_ref)
    with pytest.raises(CapabilityNotSupportedError):
        make_adapter().capabilities(auth2).require(Capability.PRODUCT_READ)


# ---------------------------------------------------------------------------
# 9) 订单 PII 默认脱敏 + 需审批 fail-closed
# ---------------------------------------------------------------------------
def test_order_pii_masked_by_default():
    client = MockShopeeClient(static={PATH_ORDER_DETAIL: {"order_list": [{
        "order_sn": "SN1",
        "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"}}]}})
    detail = make_adapter(client=client).get_order(make_auth(), ["SN1"])[0]
    addr = detail.recipient_address
    assert addr is not None and addr.masked is True
    assert addr.name == "***MASKED***" and addr.phone == "***MASKED***"
    assert "Alice" not in str(addr) and "0900000000" not in str(addr)


def test_order_pii_requires_approval_fail_closed():
    client = MockShopeeClient(static={PATH_ORDER_DETAIL: {"order_list": [{
        "order_sn": "SN1",
        "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"}}]}})
    adapter = make_adapter(client=client)
    with pytest.raises(CapabilityRequiresApprovalError):
        adapter.get_order(make_auth(), ["SN1"], include_pii=True, pii_approved=False)
    full = adapter.get_order(make_auth(), ["SN1"], include_pii=True, pii_approved=True)[0]
    assert full.recipient_address.masked is False and full.recipient_address.name == "Alice"


# ---------------------------------------------------------------------------
# 10) Secret 不泄露 + Mock 标注
# ---------------------------------------------------------------------------
def test_no_secret_leak_in_reprs_and_exceptions():
    adapter = make_adapter(client=MockShopeeClient())
    auth = make_auth()
    page = adapter.list_products(auth, ProductListQuery(offset=0, page_size=1))
    blob = " ".join([
        repr(page), repr(page.items), repr(auth), repr(auth.token_ref),
        repr(ToolCredential(partner_id=PARTNER_ID, partner_key=PARTNER_KEY)),
        repr(StoreToken(access_token=ACCESS_TOKEN)),
    ])
    for secret in SECRETS:
        assert secret not in blob
    # 异常也不泄露
    bad = make_adapter(cred=FakeCredProvider(access_token=None))
    try:
        bad.list_products(auth, ProductListQuery(offset=0, page_size=1))
    except CredentialMissingError as exc:
        text = str(exc) + repr(exc.to_dict())
        for secret in SECRETS:
            assert secret not in text


def test_mock_status_and_marker():
    assert REAL_PLATFORM_STATUS == "NOT_VERIFIED"
    assert MOCK_MARKER == "MOCK"
    page = make_adapter(client=MockShopeeClient()).list_products(make_auth(), ProductListQuery(offset=0, page_size=5))
    assert page.raw.get("mock") is True, "Mock 响应须标记（Mock≠真实联调）"
