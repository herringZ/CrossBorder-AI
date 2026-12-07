"""P2.8-02 Shopee Client Factory 单元测试（Mock；真实联调 = NOT VERIFIED）。

覆盖：
- 模式解析：非生产默认 mock；生产默认 live；显式 mock 在生产被拒（禁止静默回退）；
  非法模式报错。
- 构造：mock -> MockShopeeClient；live -> HttpShopeeClient（默认沙箱）。
- Live 配置不完整（缺 partner_id/partner_key / 非法环境）-> ShopeeLiveConfigError。
- 请求失败**不回退 Mock**（live 客户端 transport 失败 -> TransientError，绝不变 Mock）。
- Client 绑定 org/store：BoundShopeeClient.log_context 无 Secret；for_store 正常。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.adapters.platforms.shopee.config import ShopeeApiConfig
from app.adapters.platforms.shopee.exceptions import TransientError
from app.adapters.platforms.shopee.factory import (
    ENV_SHOPEE_API_ENVIRONMENT,
    ENV_SHOPEE_CLIENT_MODE,
    ENV_SHOPEE_REGION,
    ENV_SHOPEE_TIMEOUT_SECONDS,
    BoundShopeeClient,
    ShopeeClientFactory,
    ShopeeClientMode,
    ShopeeClientModeError,
    ShopeeLiveConfigError,
    build_live_config,
    build_shopee_client,
    resolve_shopee_client_mode,
    validate_live_config,
)
from app.adapters.platforms.shopee.http_client import (
    HttpShopeeClient,
    NetworkTransportError,
)
from app.adapters.platforms.shopee.mock import MockShopeeClient

PARTNER_ID = "1234567890"
PARTNER_KEY = "MOCK_PARTNER_KEY_NOT_REAL"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        ENV_SHOPEE_CLIENT_MODE,
        ENV_SHOPEE_API_ENVIRONMENT,
        ENV_SHOPEE_REGION,
        ENV_SHOPEE_TIMEOUT_SECONDS,
    ):
        monkeypatch.delenv(name, raising=False)


def dev_settings(**over) -> SimpleNamespace:
    base = dict(
        app_env="development",
        shopee_partner_id=PARTNER_ID,
        shopee_partner_key=PARTNER_KEY,
    )
    base.update(over)
    return SimpleNamespace(**base)


def prod_settings(**over) -> SimpleNamespace:
    base = dict(
        app_env="production",
        shopee_partner_id=None,
        shopee_partner_key=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------------------
# 模式解析
# ---------------------------------------------------------------------------
def test_default_mode_is_mock_in_development() -> None:
    assert resolve_shopee_client_mode(dev_settings()) is ShopeeClientMode.MOCK


def test_default_mode_is_live_in_production() -> None:
    """生产未显式配置时默认 live（绝不静默 Mock）。"""
    assert resolve_shopee_client_mode(prod_settings()) is ShopeeClientMode.LIVE


def test_explicit_mock_in_production_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SHOPEE_CLIENT_MODE, "mock")
    with pytest.raises(ShopeeClientModeError):
        resolve_shopee_client_mode(prod_settings())


def test_invalid_mode_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SHOPEE_CLIENT_MODE, "staging")
    with pytest.raises(ShopeeClientModeError):
        resolve_shopee_client_mode(dev_settings())


def test_explicit_live_and_mock_accepted_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SHOPEE_CLIENT_MODE, "mock")
    assert resolve_shopee_client_mode(dev_settings()) is ShopeeClientMode.MOCK
    monkeypatch.setenv(ENV_SHOPEE_CLIENT_MODE, "live")
    assert resolve_shopee_client_mode(dev_settings()) is ShopeeClientMode.LIVE


# ---------------------------------------------------------------------------
# 构造
# ---------------------------------------------------------------------------
def test_build_mock_returns_mock_client() -> None:
    client = build_shopee_client(mode="mock", settings=dev_settings())
    assert isinstance(client, MockShopeeClient)


def test_build_default_dev_returns_mock() -> None:
    client = build_shopee_client(settings=dev_settings())
    assert isinstance(client, MockShopeeClient)


def test_build_live_returns_http_client_sandbox_default() -> None:
    client = build_shopee_client(mode="live", settings=dev_settings())
    assert isinstance(client, HttpShopeeClient)
    assert isinstance(client, HttpShopeeClient) and not isinstance(client, MockShopeeClient)
    assert client.config.environment == "sandbox"


def test_build_live_respects_config_override() -> None:
    cfg = ShopeeApiConfig(region="TW", environment="production", timeout_seconds=5.0)
    client = build_shopee_client(mode="live", settings=dev_settings(), config=cfg)
    assert client.config.environment == "production"
    assert client.config.region == "TW"


# ---------------------------------------------------------------------------
# Live 配置 fail-closed
# ---------------------------------------------------------------------------
def test_live_missing_partner_id_raises() -> None:
    with pytest.raises(ShopeeLiveConfigError):
        build_shopee_client(mode="live", settings=dev_settings(shopee_partner_id=None))


def test_live_missing_partner_key_raises() -> None:
    with pytest.raises(ShopeeLiveConfigError):
        build_shopee_client(mode="live", settings=dev_settings(shopee_partner_key=None))


def test_live_invalid_environment_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SHOPEE_API_ENVIRONMENT, "staging")
    with pytest.raises(ShopeeLiveConfigError):
        validate_live_config(dev_settings())


def test_live_invalid_timeout_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SHOPEE_TIMEOUT_SECONDS, "-3")
    with pytest.raises(ShopeeLiveConfigError):
        build_live_config(dev_settings())


def test_validate_live_config_returns_non_secret_summary() -> None:
    summary = validate_live_config(dev_settings())
    assert summary == {"environment": "sandbox", "region": "SG"}
    assert PARTNER_KEY not in str(summary)


def test_production_default_live_without_partner_raises() -> None:
    """生产未配置模式 + 无 partner 凭证 -> 构造 live 失败（绝不回退 Mock）。"""
    with pytest.raises(ShopeeLiveConfigError):
        build_shopee_client(settings=prod_settings())


# ---------------------------------------------------------------------------
# 不因请求失败自动切 Mock
# ---------------------------------------------------------------------------
class _FailingTransport:
    def request(self, method, url, headers, timeout):  # noqa: ANN001
        raise NetworkTransportError("connection refused")


def test_live_request_failure_does_not_fall_back_to_mock() -> None:
    client = build_shopee_client(
        mode="live", settings=dev_settings(), transport=_FailingTransport()
    )
    assert isinstance(client, HttpShopeeClient)
    assert not isinstance(client, MockShopeeClient)
    with pytest.raises(TransientError):
        client.call("/api/v2/shop/get_shop_info")
    # 仍是同一个 HttpShopeeClient（绝不替换为 Mock）
    assert isinstance(client, HttpShopeeClient)


# ---------------------------------------------------------------------------
# Client 绑定 org/store
# ---------------------------------------------------------------------------
def test_bound_client_log_context_no_secret() -> None:
    factory = ShopeeClientFactory(settings=dev_settings())
    bound = factory.for_store(101, 9001)
    assert isinstance(bound, BoundShopeeClient)
    assert isinstance(bound.client, MockShopeeClient)
    ctx = bound.log_context()
    assert ctx == {"organization_id": 101, "store_id": 9001, "mode": "mock"}
    assert PARTNER_KEY not in repr(bound)
    assert PARTNER_KEY not in str(ctx)


def test_factory_mode_override() -> None:
    factory = ShopeeClientFactory(settings=dev_settings(), mode=ShopeeClientMode.MOCK)
    assert factory.resolve_mode() is ShopeeClientMode.MOCK
    assert isinstance(factory.build(), MockShopeeClient)
