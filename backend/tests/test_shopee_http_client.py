"""TASK-03（P2.7-002）Shopee 真实 HTTP 客户端层单元测试（Mock；真实 = NOT VERIFIED）。

覆盖范围：
- 配置：域名解析（沙箱/生产）、API 版本、超时默认、无 Secret repr；
- URL 构造：使用已签名 ``_query``、不重复拼装下划线键；
- HTTP 状态码映射：401/403/404/400/429/5xx -> 语义异常（含 retry_after）；
- 传输错误（超时/网络）-> TransientError；
- 响应 Schema 校验：非 JSON、包络非对象、字段类型不符 -> SchemaValidationError；
- 包络 error 文本保留、ok 判定；
- 与 ``resilient_call`` 集成：429/500 退避重试（含 retry_after / 指数退避 / 抖动）；
- 结构化日志：含 request_id / api_name，绝不含 token/secret；
- Token 管理：401 -> TokenManager 刷新 -> 重新签名 -> 重试成功；
- 端到端：``BaseShopeeAdapter`` + ``HttpShopeeClient``（FakeTransport，无网络）验证 DTO 投影。

说明：真实 Shopee 沙箱/生产调用需要真实凭证与网络，本套件未运行 → **NOT VERIFIED**，
绝不将本 Mock/单测结果表述为真实联调成功。
"""
from __future__ import annotations

import json
import logging

import pytest

from app.adapters.platforms.shopee.adapters.base import BaseShopeeAdapter
from app.adapters.platforms.shopee.auth import StoreToken, ToolCredential
from app.adapters.platforms.shopee.client import RetryPolicy, resilient_call
from app.adapters.platforms.shopee.config import (
    API_VERSION,
    DEFAULT_TIMEOUT_SECONDS,
    ShopeeApiConfig,
    is_supported_api_version,
    resolve_base_url,
)
from app.adapters.platforms.shopee.dto.common import ProductListQuery
from app.adapters.platforms.shopee.exceptions import (
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    SchemaValidationError,
    TransientError,
    ValidationError,
)
from app.adapters.platforms.shopee.http_client import (
    HttpShopeeClient,
    NetworkTransportError,
    TransportResponse,
    UrllibTransport,
    build_http_client,
)
from app.adapters.platforms.shopee.models import (
    AccessTokenRef,
    Capability,
    ShopAuthorizationContext,
    ShopIdentity,
    ShopType,
)
from app.adapters.platforms.shopee import observability
from app.adapters.platforms.shopee.token_manager import TokenManager

PARTNER_ID = 123456
PARTNER_KEY = "MOCK_PARTNER_KEY_NOT_REAL"
ACCESS_TOKEN = "MOCK_ACCESS_TOKEN_NOT_REAL"
SECRET_VALUES = [PARTNER_KEY, ACCESS_TOKEN]

PATH_ITEM_LIST = "/api/v2/product/get_item_list"


# ---------------------------------------------------------------------------
# Fake 传输层（无网络）
# ---------------------------------------------------------------------------
class FakeTransport:
    """按脚本返回 TransportResponse 的假传输层；记录请求（含完整 URL，用于断言签名）。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests: list[dict] = []

    def request(self, method, url, headers, timeout):  # noqa: D401
        self.requests.append({"method": method, "url": url, "headers": dict(headers), "timeout": timeout})
        item = self._responses[min(len(self.requests) - 1, len(self._responses) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item


def json_response(payload, *, status=200, headers=None):
    body = json.dumps(payload).encode("utf-8")
    return TransportResponse(status_code=status, headers=dict(headers or {}), body=body)


def envelope(response=None, *, error="", message="", request_id="REQ-123", warning=None):
    body = {"error": error, "message": message, "response": response if response is not None else {}}
    if request_id is not None:
        body["request_id"] = request_id
    if warning is not None:
        body["warning"] = warning
    return body


# ---------------------------------------------------------------------------
# Fake 凭证 Provider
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
        return None  # 默认无真实刷新（NOT VERIFIED）

    def resolve_access_token(self, token_ref):
        if not self._valid or not self._access_token:
            from app.adapters.platforms.shopee.exceptions import CredentialMissingError

            raise CredentialMissingError("店铺 access_token 缺失")
        return StoreToken(access_token=self._access_token)

    def app_credentials(self):
        if not self._partner_key:
            from app.adapters.platforms.shopee.exceptions import CredentialMissingError

            raise CredentialMissingError("平台应用凭证未配置")
        return ToolCredential(partner_id=self._partner_id, partner_key=self._partner_key)


class RefreshableCredentialProvider(FakeCredentialProvider):
    """首次刷新后切换到新 token（用于验证 TokenManager 刷新后重新签名重试）。"""

    def __init__(self):
        super().__init__(access_token="OLD_TOKEN")
        self.refresh_calls = 0

    def refresh(self, token_ref):
        self.refresh_calls += 1
        self._access_token = "NEW_TOKEN"


def make_auth(*, granted=frozenset({Capability.PRODUCT_READ}), permissions=frozenset({"product"})):
    identity = ShopIdentity(shop_id=9001, merchant_id=None, region="TW", shop_type=ShopType.LOCAL)
    return ShopAuthorizationContext(
        organization_id=1,
        identity=identity,
        auth_type="seller",
        granted_app_permissions=permissions,
        granted_capabilities=granted,
        token_ref=AccessTokenRef(credential_id=777),
    )


# ---------------------------------------------------------------------------
# 1) 配置 / 域名 / 版本 / 超时
# ---------------------------------------------------------------------------
def test_config_default_is_safe_sandbox():
    cfg = ShopeeApiConfig()
    assert cfg.environment == "sandbox"
    assert cfg.timeout_seconds == DEFAULT_TIMEOUT_SECONDS
    assert cfg.api_version == API_VERSION == "v2"
    # 安全 repr 不含 Secret 字段
    assert "secret" not in repr(cfg).lower() and "token" not in repr(cfg).lower()


def test_resolve_base_url_sandbox_and_production():
    assert resolve_base_url("SG", "sandbox").startswith("https://openplatform.sandbox.test-stable.shopee.sg")
    assert resolve_base_url("SG", "production") == "https://partner.shopeemobile.com"
    assert resolve_base_url("CN", "production") == "https://openplatform.shopee.cn"
    # 未公布站点回落 SG（站点路由 UNVERIFIED）
    assert resolve_base_url("XX", "production") == "https://partner.shopeemobile.com"


def test_resolve_base_url_unknown_environment_raises():
    with pytest.raises(ValueError):
        resolve_base_url("SG", "staging")


def test_api_version_support():
    assert is_supported_api_version(PATH_ITEM_LIST) is True
    assert is_supported_api_version("/api/v1/product/get_item_list") is False


def test_config_base_url_override():
    cfg = ShopeeApiConfig(base_url="https://proxy.internal/")
    assert cfg.resolved_base_url() == "https://proxy.internal"


def test_build_http_client_factory_defaults_to_sandbox():
    client = build_http_client()
    client.config  # noqa: B018
    assert client.config.environment == "sandbox"
    assert isinstance(client.transport, UrllibTransport)


# ---------------------------------------------------------------------------
# 2) URL 构造
# ---------------------------------------------------------------------------
def test_build_url_uses_signed_query_and_ignores_underscore_keys():
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"))
    params = {"_query": "partner_id=1&sign=abc&access_token=TOK", "offset": 0}
    url = client.build_url(PATH_ITEM_LIST, params)
    assert url == f"https://api.test{PATH_ITEM_LIST}?partner_id=1&sign=abc&access_token=TOK"


def test_build_url_encodes_plain_params_without_query_key():
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"))
    url = client.build_url(PATH_ITEM_LIST, {"offset": 5, "page_size": 10})
    assert url.startswith(f"https://api.test{PATH_ITEM_LIST}?")
    assert "offset=5" in url and "page_size=10" in url


def test_client_headers_no_secret():
    client = HttpShopeeClient(config=ShopeeApiConfig())
    headers = client._headers()
    assert headers["Accept"] == "application/json"
    joined = json.dumps(headers)
    for secret in SECRET_VALUES:
        assert secret not in joined


# ---------------------------------------------------------------------------
# 3) HTTP 状态码映射（直接 client.call，不经过重试）
# ---------------------------------------------------------------------------
def _client_with(*responses):
    return HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=FakeTransport(responses))


def test_http_success_returns_rawresponse_with_request_id():
    client = _client_with(json_response(envelope({"item": []}, request_id="RID-1")))
    resp = client.call(PATH_ITEM_LIST, params={"_query": "sign=x"})
    assert resp.ok is True
    assert resp.request_id == "RID-1"
    assert resp.response == {"item": []}


def test_http_request_id_from_header_when_body_absent():
    client = _client_with(
        json_response({"error": "", "message": "", "response": {}}, headers={"X-Request-Id": "HDR-9"})
    )
    resp = client.call(PATH_ITEM_LIST)
    assert resp.request_id == "HDR-9"


def test_http_401_maps_authentication():
    client = _client_with(json_response({"error": "error_auth", "message": "bad token"}, status=401))
    with pytest.raises(AuthenticationError):
        client.call(PATH_ITEM_LIST)


def test_http_403_maps_permission_denied():
    client = _client_with(json_response({"error": "error_permission", "message": "no perm"}, status=403))
    with pytest.raises(PermissionDeniedError):
        client.call(PATH_ITEM_LIST)


def test_http_404_maps_not_found():
    client = _client_with(json_response({"error": "error_not_found"}, status=404))
    with pytest.raises(NotFoundError):
        client.call(PATH_ITEM_LIST)


def test_http_400_maps_validation():
    client = _client_with(json_response({"error": "error_param"}, status=400))
    with pytest.raises(ValidationError):
        client.call(PATH_ITEM_LIST)


def test_http_422_maps_validation():
    client = _client_with(json_response({"error": "invalid_parameter"}, status=422))
    with pytest.raises(ValidationError):
        client.call(PATH_ITEM_LIST)


def test_http_429_maps_rate_limit_with_retry_after():
    client = _client_with(
        json_response({"error": "error_rate_limit"}, status=429, headers={"Retry-After": "2.5"})
    )
    with pytest.raises(RateLimitError) as ei:
        client.call(PATH_ITEM_LIST)
    assert ei.value.retry_after == 2.5


def test_http_500_maps_transient():
    client = _client_with(json_response({"error": "error_server"}, status=500))
    with pytest.raises(TransientError):
        client.call(PATH_ITEM_LIST)


def test_http_unmapped_status_maps_upstream():
    from app.adapters.platforms.shopee.exceptions import UpstreamError

    client = _client_with(TransportResponse(status_code=418, headers={}, body=b"teapot"))
    with pytest.raises(UpstreamError):
        client.call(PATH_ITEM_LIST)


def test_network_error_maps_transient():
    client = _client_with(NetworkTransportError("connection refused"))
    with pytest.raises(TransientError):
        client.call(PATH_ITEM_LIST)


# ---------------------------------------------------------------------------
# 4) 响应 Schema 校验
# ---------------------------------------------------------------------------
def test_invalid_json_2xx_raises_schema_validation():
    client = _client_with(TransportResponse(status_code=200, headers={}, body=b"<html>not json</html>"))
    with pytest.raises(SchemaValidationError):
        client.call(PATH_ITEM_LIST)


def test_envelope_non_object_raises_schema_validation():
    client = _client_with(TransportResponse(status_code=200, headers={}, body=b"[1,2,3]"))
    with pytest.raises(SchemaValidationError):
        client.call(PATH_ITEM_LIST)


def test_response_field_type_mismatch_raises_schema_validation():
    # item 字段应为 list，返回 dict -> 结构异常
    client = _client_with(json_response({"error": "", "response": {"item": {"bad": 1}}}))
    with pytest.raises(SchemaValidationError):
        client.call(PATH_ITEM_LIST)


def test_envelope_error_preserved_ok_false():
    client = _client_with(json_response({"error": "error_server", "message": "busy", "response": {}}))
    resp = client.call(PATH_ITEM_LIST)  # 2xx + error 包络：本层不抛，交由 resilient_call 映射
    assert resp.ok is False
    assert resp.error == "error_server"
    assert resp.message == "busy"


# ---------------------------------------------------------------------------
# 5) 与 resilient_call 集成（重试 / 退避 / retry_after）
# ---------------------------------------------------------------------------
def test_resilient_call_retries_429_then_succeeds():
    transport = FakeTransport([
        json_response({"error": "error_rate_limit"}, status=429, headers={"Retry-After": "0"}),
        json_response(envelope({"item": [{"item_id": 1}]})),
    ])
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
    policy = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    resp = resilient_call(client, PATH_ITEM_LIST, api_name="t", retry=policy)
    assert resp.ok and len(transport.requests) == 2


def test_resilient_call_retries_500_then_raises_transient():
    transport = FakeTransport([json_response({"error": "error_server"}, status=500)])
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
    policy = RetryPolicy(max_attempts=3, sleep=lambda d: None)
    with pytest.raises(TransientError):
        resilient_call(client, PATH_ITEM_LIST, api_name="t", retry=policy)
    assert len(transport.requests) == 3  # 用尽 max_attempts


def test_retry_policy_exponential_backoff_and_cap():
    policy = RetryPolicy(max_attempts=5, base_delay=0.1, max_delay=0.5)
    assert policy.delay_for(0, TransientError("x")) == pytest.approx(0.1)
    assert policy.delay_for(1, TransientError("x")) == pytest.approx(0.2)
    assert policy.delay_for(2, TransientError("x")) == pytest.approx(0.4)
    assert policy.delay_for(3, TransientError("x")) == pytest.approx(0.5)  # 上限


def test_retry_policy_respects_retry_after():
    policy = RetryPolicy(max_attempts=3, base_delay=0.1, max_delay=10.0)
    exc = RateLimitError("rl", retry_after=2.0)
    assert policy.delay_for(0, exc) == pytest.approx(2.0)


def test_retry_policy_jitter_within_bounds():
    policy = RetryPolicy(max_attempts=3, base_delay=1.0, max_delay=1.0, jitter=0.5, rand=lambda: 0.5)
    # 抖动区间 [0.5, 1.0]，rand=0.5 -> 0.75
    assert policy.delay_for(0, TransientError("x")) == pytest.approx(0.75)


# ---------------------------------------------------------------------------
# 6) 结构化日志（含 request_id，绝不含 secret）
# ---------------------------------------------------------------------------
def test_structured_log_has_request_id_and_no_secret():
    records: list[str] = []

    class _H(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _H(level=logging.INFO)
    logger = observability.logger
    old_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        transport = FakeTransport([json_response(envelope({"item": []}, request_id="LOGGED-RID"))])
        client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
        client.call(PATH_ITEM_LIST, params={"_query": f"access_token={ACCESS_TOKEN}&partner_key={PARTNER_KEY}&sign=x"})
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)

    assert records, "应至少产生一条结构化日志"
    blob = "\n".join(records)
    assert "LOGGED-RID" in blob
    assert PATH_ITEM_LIST in blob
    for secret in SECRET_VALUES:
        assert secret not in blob
    # 日志为合法 JSON 行
    json.loads(records[0])


def test_redact_for_log_and_sanitize_url():
    out = observability.redact_for_log(
        {"access_token": "PLAINTEXT", "nested": {"partner_key": "PK"}, "offset": 3,
         "u": "x=1&access_token=PLAINTEXT"}
    )
    assert out["access_token"] == "***REDACTED***"
    assert out["nested"]["partner_key"] == "***REDACTED***"
    assert out["offset"] == 3
    assert "PLAINTEXT" not in out["u"]
    assert observability.sanitize_url("https://api.test/p?access_token=SECRET&sign=x") == "https://api.test/p"


# ---------------------------------------------------------------------------
# 7) Token 管理
# ---------------------------------------------------------------------------
def test_token_manager_ensure_usable_without_refresh():
    tm = TokenManager(FakeCredentialProvider(valid=True))
    tm.ensure_usable(AccessTokenRef(credential_id=1))  # 不抛


def test_token_manager_refresh_then_usable():
    prov = RefreshableCredentialProvider()
    tm = TokenManager(prov)
    assert tm.is_usable(AccessTokenRef(credential_id=1)) is True
    assert tm.try_refresh(AccessTokenRef(credential_id=1)) is True
    assert prov.refresh_calls == 1
    assert prov._access_token == "NEW_TOKEN"


def test_token_manager_ensure_usable_raises_when_unusable_and_no_refresh():
    tm = TokenManager(FakeCredentialProvider(valid=False))
    with pytest.raises(AuthenticationError):
        tm.ensure_usable(AccessTokenRef(credential_id=1))


def test_token_manager_try_refresh_false_when_provider_raises():
    class _NoRefresh(FakeCredentialProvider):
        def refresh(self, token_ref):
            raise AuthenticationError("真实刷新未接入（NOT VERIFIED）")

    tm = TokenManager(_NoRefresh(valid=False))
    assert tm.try_refresh(AccessTokenRef(credential_id=1)) is False


def test_adapter_token_refresh_on_401_resigns_and_retries():
    """401 -> TokenManager 刷新 -> 重新签名（新 token）-> 重试成功。"""
    prov = RefreshableCredentialProvider()
    transport = FakeTransport([
        json_response({"error": "error_auth", "message": "token expired"}, status=401),
        json_response(envelope({"item": [{"item_id": 7, "item_status": "NORMAL"}]})),
    ])
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
    adapter = BaseShopeeAdapter(
        client=client, credential_provider=prov, token_manager=TokenManager(prov),
    )
    page = adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))
    assert [i.item_id for i in page.items] == [7]
    assert prov.refresh_calls == 1
    assert len(transport.requests) == 2
    assert "OLD_TOKEN" in transport.requests[0]["url"]
    assert "NEW_TOKEN" in transport.requests[1]["url"]  # 重新签名使用新 token


# ---------------------------------------------------------------------------
# 8) 端到端（Adapter + 真实 HttpShopeeClient + FakeTransport，无网络）
# ---------------------------------------------------------------------------
def test_adapter_with_http_client_end_to_end_product_list():
    transport = FakeTransport([
        json_response(envelope({
            "item": [
                {"item_id": 1, "item_status": "NORMAL"},
                {"item_id": 2, "item_status": "BANNED"},
            ],
            "has_next_page": True,
            "next_offset": 2,
        }))
    ])
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
    adapter = BaseShopeeAdapter(client=client, credential_provider=FakeCredentialProvider())
    page = adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=2))
    assert [i.item_id for i in page.items] == [1, 2]
    assert page.more is True
    assert page.next_offset == 2
    # 请求实际带签名 query
    assert "sign=" in transport.requests[0]["url"]
    assert transport.requests[0]["headers"]["Accept"] == "application/json"


def test_adapter_with_http_client_order_pii_masked():
    transport = FakeTransport([
        json_response(envelope({
            "order_list": [{
                "order_sn": "SN1",
                "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei"},
            }]
        }))
    ])
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
    adapter = BaseShopeeAdapter(client=client, credential_provider=FakeCredentialProvider())
    auth = make_auth(granted=frozenset({Capability.ORDER_READ}), permissions=frozenset({"order"}))
    details = adapter.get_order(auth, ["SN1"])
    addr = details[0].recipient_address
    assert addr.masked is True
    assert "Alice" not in str(addr) and "0900000000" not in str(addr)


def test_adapter_http_404_maps_not_found_via_end_to_end():
    transport = FakeTransport([json_response({"error": "error_not_found"}, status=404)])
    client = HttpShopeeClient(config=ShopeeApiConfig(base_url="https://api.test"), transport=transport)
    adapter = BaseShopeeAdapter(client=client, credential_provider=FakeCredentialProvider())
    with pytest.raises(NotFoundError):
        adapter.list_products(make_auth(), ProductListQuery(offset=0, page_size=10))
