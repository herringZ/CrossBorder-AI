"""真实 Shopee Token Exchange Adapter + 工厂 单元测试（无网络，FakeTransport）。

覆盖（对应 TASK-01 测试要求）：
- 真实请求构造：endpoint/method/公共 query（partner_id/timestamp/sign）/body（code+shop_id|main_account_id）；
- 签名原文与算法：Public 类 ``partner_id + api_path + timestamp``，HMAC-SHA256 小写十六进制；
- exchange 成功：解析 access_token/refresh_token/expire_in，映射为 TokenPair；
- exchange 失败：error 包络 / HTTP 4xx / 非 JSON —— 抛错且**绝不回显 token**；
- refresh：access_token/get 构造与轮换字段；
- 账号定位：缺 shop_id/main_account_id（exchange）、缺 shop_id/merchant_id（refresh）→ fail-closed；
- 工厂：非生产默认 Mock、生产默认 live 且缺配置 fail-closed、生产禁 Mock、live 有配置返回真实 Adapter；
- 防泄漏：repr 不含 partner_key。

真实平台调用（真网络/真凭证）= **NOT VERIFIED**；本套件只验证按官方协议构造与解析、以及安全门禁。
"""
from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from crossborder_oauth.exchange import MockShopeeTokenExchanger, TokenPair
from crossborder_oauth.exchange_factory import (
    TokenExchangerConfigError,
    build_token_exchanger,
)
from crossborder_oauth.real_exchange import (
    SHOPEE_REFRESH_PATH,
    SHOPEE_TOKEN_GET_PATH,
    HttpResponse,
    RealShopeeTokenExchanger,
    ShopeeTokenExchangeConfigError,
    ShopeeTokenExchangeError,
)

PARTNER_ID = 123456
PARTNER_KEY = "MOCK_PARTNER_KEY_NOT_REAL"
BASE_URL = "https://api.test"


# ---------------------------------------------------------------------------
# Fake POST 传输层（支持请求体，无网络）
# ---------------------------------------------------------------------------
class FakePostTransport:
    def __init__(self, responses):
        self._responses = list(responses)
        self.requests: list[dict] = []

    def request(self, method, url, headers, body, timeout):  # noqa: ANN001
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers), "body": body, "timeout": timeout}
        )
        item = self._responses[min(len(self.requests) - 1, len(self._responses) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item


def json_response(payload, *, status=200):
    return HttpResponse(status_code=status, headers={}, body=json.dumps(payload).encode("utf-8"))


def make_exchanger(transport, *, partner_id=PARTNER_ID, partner_key=PARTNER_KEY):
    return RealShopeeTokenExchanger(
        partner_id=partner_id,
        partner_key=partner_key,
        api_base_url=BASE_URL,
        transport=transport,
        timeout_seconds=5.0,
    )


# ---------------------------------------------------------------------------
# 1) 真实请求构造 + 签名
# ---------------------------------------------------------------------------
def _query(url):
    return parse_qs(urlparse(url).query)


def test_exchange_constructs_post_request_with_public_sign():
    transport = FakePostTransport([json_response({
        "error": "", "message": "", "request_id": "RID",
        "access_token": "ACC", "refresh_token": "REF", "expire_in": 14400, "shop_id": 777,
    })])
    ex = make_exchanger(transport)
    ex.exchange_code("CODE-1", "https://app.example.com/cb", shop_id=777)

    req = transport.requests[0]
    assert req["method"] == "POST"
    parsed = urlparse(req["url"])
    assert parsed.path == SHOPEE_TOKEN_GET_PATH
    q = _query(req["url"])
    assert int(q["partner_id"][0]) == PARTNER_ID
    assert "timestamp" in q and "sign" in q
    assert req["headers"]["Content-Type"] == "application/json"

    body = json.loads(req["body"].decode("utf-8"))
    assert body == {"code": "CODE-1", "partner_id": PARTNER_ID, "shop_id": 777}


def test_exchange_signature_matches_documented_public_base_string():
    transport = FakePostTransport([json_response({
        "error": "", "access_token": "ACC", "refresh_token": "REF", "expire_in": 14400, "shop_id": 777,
    })])
    ex = make_exchanger(transport)
    ex.exchange_code("CODE-1", "https://app.example.com/cb", shop_id=777)

    q = _query(transport.requests[0]["url"])
    ts = int(q["timestamp"][0])
    pid = int(q["partner_id"][0])
    expected = hmac.new(
        PARTNER_KEY.encode("utf-8"),
        f"{pid}{SHOPEE_TOKEN_GET_PATH}{ts}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    # Public 类签名：仅 partner_id + api_path + timestamp（不含 access_token/shop_id）
    assert q["sign"][0] == expected


# ---------------------------------------------------------------------------
# 2) exchange 成功 / 失败
# ---------------------------------------------------------------------------
def test_exchange_success_parses_pair_and_expire_in():
    transport = FakePostTransport([json_response({
        "error": "", "request_id": "R1",
        "access_token": "ACC-1", "refresh_token": "REF-1", "expire_in": 7200, "shop_id": 555,
    })])
    pair = make_exchanger(transport).exchange_code("C", "https://app.example.com/cb", shop_id=555)
    assert isinstance(pair, TokenPair)
    assert pair.access_token == "ACC-1"
    assert pair.refresh_token == "REF-1"
    assert pair.access_expires_in == 7200  # 用官方 expire_in
    assert pair.refresh_expires_in == 2592000
    assert pair.external_account_id == "555"
    assert pair.shop_id == "555"


def test_exchange_main_account_id_body_and_merchant_list():
    transport = FakePostTransport([json_response({
        "error": "", "access_token": "ACC", "refresh_token": "REF", "expire_in": 14400,
        "merchant_id_list": [1001, 1002], "shop_id_list": [2001],
    })])
    pair = make_exchanger(transport).exchange_code("C", "https://app.example.com/cb", main_account_id=9000)
    body = json.loads(transport.requests[0]["body"].decode("utf-8"))
    assert body == {"code": "C", "partner_id": PARTNER_ID, "main_account_id": 9000}
    assert pair.external_account_id == "1001"  # 取 merchant_id_list 首个


def test_exchange_requires_account_locator():
    ex = make_exchanger(FakePostTransport([json_response({"error": ""})]))
    with pytest.raises(ShopeeTokenExchangeError):
        ex.exchange_code("C", "https://app.example.com/cb")  # 无 shop_id / main_account_id


def test_exchange_error_envelope_raises_without_token_leak():
    transport = FakePostTransport([json_response({
        "error": "error_param", "message": "bad code", "access_token": "SHOULD_NOT_LEAK",
    })])
    ex = make_exchanger(transport)
    with pytest.raises(ShopeeTokenExchangeError) as ei:
        ex.exchange_code("C", "https://app.example.com/cb", shop_id=1)
    assert "error_param" in str(ei.value)
    assert "SHOULD_NOT_LEAK" not in str(ei.value)  # 不回显响应体中的 token


def test_exchange_http_error_status_raises():
    transport = FakePostTransport([json_response({"error": "error_auth"}, status=401)])
    with pytest.raises(ShopeeTokenExchangeError) as ei:
        make_exchanger(transport).exchange_code("C", "https://app.example.com/cb", shop_id=1)
    assert "401" in str(ei.value)


def test_exchange_non_json_raises():
    transport = FakePostTransport([HttpResponse(status_code=200, headers={}, body=b"<html>")])
    with pytest.raises(ShopeeTokenExchangeError):
        make_exchanger(transport).exchange_code("C", "https://app.example.com/cb", shop_id=1)


def test_exchange_missing_access_token_in_response_raises():
    transport = FakePostTransport([json_response({"error": "", "refresh_token": "REF"})])
    with pytest.raises(ShopeeTokenExchangeError):
        make_exchanger(transport).exchange_code("C", "https://app.example.com/cb", shop_id=1)


# ---------------------------------------------------------------------------
# 3) refresh（access_token/get）构造与轮换
# ---------------------------------------------------------------------------
def test_refresh_constructs_access_token_get_and_returns_new_pair():
    transport = FakePostTransport([json_response({
        "error": "", "access_token": "ACC-NEW", "refresh_token": "REF-NEW", "expire_in": 14400,
        "shop_id": 777, "partner_id": PARTNER_ID,
    })])
    pair = make_exchanger(transport).refresh("REF-OLD", shop_id=777)
    req = transport.requests[0]
    assert urlparse(req["url"]).path == SHOPEE_REFRESH_PATH
    body = json.loads(req["body"].decode("utf-8"))
    assert body == {"refresh_token": "REF-OLD", "partner_id": PARTNER_ID, "shop_id": 777}
    assert pair.access_token == "ACC-NEW"
    assert pair.refresh_token == "REF-NEW"  # 轮换后的新 refresh_token


def test_refresh_requires_shop_or_merchant():
    ex = make_exchanger(FakePostTransport([json_response({"error": ""})]))
    with pytest.raises(ShopeeTokenExchangeError):
        ex.refresh("REF-OLD")


def test_refresh_with_merchant_id_body():
    transport = FakePostTransport([json_response({
        "error": "", "access_token": "A", "refresh_token": "R", "expire_in": 14400, "merchant_id": 45719,
    })])
    make_exchanger(transport).refresh("REF-OLD", merchant_id=45719)
    body = json.loads(transport.requests[0]["body"].decode("utf-8"))
    assert body == {"refresh_token": "REF-OLD", "partner_id": PARTNER_ID, "merchant_id": 45719}


# ---------------------------------------------------------------------------
# 4) 配置 fail-closed / 防泄漏
# ---------------------------------------------------------------------------
def test_real_exchanger_missing_partner_key_config_error():
    with pytest.raises(ShopeeTokenExchangeConfigError):
        RealShopeeTokenExchanger(partner_id=1, partner_key="", api_base_url=BASE_URL)


def test_real_exchanger_invalid_partner_id_config_error():
    with pytest.raises(ShopeeTokenExchangeConfigError):
        RealShopeeTokenExchanger(partner_id="not-int", partner_key="K", api_base_url=BASE_URL)


def test_real_exchanger_repr_hides_partner_key():
    ex = make_exchanger(FakePostTransport([json_response({"error": ""})]))
    r = repr(ex)
    assert PARTNER_KEY not in r
    assert str(PARTNER_ID) in r


# ---------------------------------------------------------------------------
# 5) 工厂：Mock/Live 严格隔离 + 生产 fail-closed
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # 清除可能干扰模式解析的全局环境变量
    monkeypatch.delenv("SHOPEE_CLIENT_MODE", raising=False)
    yield


def _settings(**kw):
    base = dict(
        app_env="development",
        shopee_partner_id=None,
        shopee_partner_key=None,
        shopee_client_mode=None,
        shopee_api_environment="sandbox",
        shopee_region="SG",
        shopee_timeout_seconds=5.0,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_build_default_mock_in_development():
    ex = build_token_exchanger(settings=_settings())
    assert isinstance(ex, MockShopeeTokenExchanger)
    assert ex.is_mock is True


def test_build_production_defaults_live_and_missing_config_fail_closed():
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(settings=_settings(app_env="production"))  # 无 partner 配置 -> fail-closed


def test_build_production_rejects_mock():
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(mode="mock", settings=_settings(app_env="production"))


def test_build_live_missing_partner_key_fail_closed():
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(
            mode="live",
            settings=_settings(shopee_partner_id="123456", shopee_partner_key=None),
        )


def test_build_invalid_mode_raises():
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(mode="staging", settings=_settings())


def test_build_live_with_config_returns_real_adapter():
    transport = FakePostTransport([json_response({"error": ""})])
    from app.adapters.platforms.shopee.config import ShopeeApiConfig

    ex = build_token_exchanger(
        mode="live",
        settings=_settings(
            app_env="production",
            shopee_partner_id="123456",
            shopee_partner_key=PARTNER_KEY,
        ),
        config=ShopeeApiConfig(base_url=BASE_URL),
        transport=transport,
    )
    assert isinstance(ex, RealShopeeTokenExchanger)
    assert ex.is_mock is False
