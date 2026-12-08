"""P2.10-01 QA 测试矩阵：统一 LLM Provider 抽象层。

覆盖（关键断言均真实执行）：
- Provider Factory：openai_compatible / deepseek / custom / mock 按配置构建；生产 fail-closed；
- 配置化：无硬编码 endpoint/model（缺 base_url/model 拒绝；默认 mock 不写死）；
- API Key 安全：加密落库无明文、可解密、对外仅掩码、不进 repr/日志/payload/Prompt；
- 连接：Mock 真实探测、FakeTransport 真实探测、认证错误安全（不回显供应商原文）；
- LLM 超时 / 错误：超时映射 + 重试到上限；5xx/429 重试；401/4xx 不重试；供应商 body 不暴露；
- 结构化输出：JSON 模式成功解析；非法 JSON -> LLMInvalidResponseError；
- token 上限：max_tokens 透传到请求 payload；
- 成本：CostEstimator / BudgetGuard / LLMClient 预检 fail-fast（provider 未被调用）；
- 用量记录：按组织聚合（成功/失败均记录）；provider 禁用 -> 不可用；
- 管理 API：掩码视图 / 测试连接 / 启停 / 按组织用量。

真实模型/网络 = NOT VERIFIED（全部 MockProvider + 注入式 FakeTransport，无外网）。
"""
from __future__ import annotations

import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.client import LLMClient
from app.ai.config import (
    LLMProviderConfig,
    config_from_settings,
    configs_from_settings,
    decrypt_api_key,
    encrypt_api_key,
    mask_secret,
)
from app.ai.cost import BudgetGuard, CostEstimator
from app.ai.errors import (
    LLMAuthenticationError,
    LLMBudgetExceededError,
    LLMConfigError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
    LLMUpstreamError,
)
from app.ai.providers.factory import LLMProviderFactory
from app.ai.providers.mock import MockProvider
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.ai.registry import ProviderRegistry
from app.ai.store import InMemoryProviderConfigStore
from app.ai.transport import HttpTransportResponse, TransportConnectionError, TransportTimeout
from app.ai.types import ChatCompletionRequest, ChatMessage, ChatRole, LLMUsage, ResponseFormat
from app.ai.usage import UsageLedger

API_KEY = "sk-QA-SUPERSECRET-do-not-leak-9876"


class FakeTransport:
    """实现 HttpTransport 协议：按序列返回响应或抛异常（记录调用）。"""

    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    def post_json(self, url, headers, payload, timeout):  # noqa: ANN001
        idx = min(len(self.calls), len(self._responses) - 1) if self._responses else 0
        self.calls.append({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        item = self._responses[idx] if self._responses else HttpTransportResponse(500, {}, "{}")
        if isinstance(item, Exception):
            raise item
        return item


def _body(content: str = "hello", usage: dict | None = None, model: str = "m") -> HttpTransportResponse:
    payload = {
        "id": "chatcmpl-abc",
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": usage or {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }
    return HttpTransportResponse(200, {"content-type": "application/json"}, json.dumps(payload))


def _req(content: str = "hi", **kwargs) -> ChatCompletionRequest:
    return ChatCompletionRequest(messages=[ChatMessage(role=ChatRole.USER, content=content)], **kwargs)


def _openai_cfg(**overrides) -> LLMProviderConfig:
    base = dict(
        name="oa", provider_type="openai_compatible", base_url="https://example.invalid/v1",
        model="test-model", api_key=SecretStr(API_KEY), max_retries=2,
        retry_backoff_seconds=0.0, timeout_seconds=5.0,
    )
    base.update(overrides)
    return LLMProviderConfig(**base)


# ---------------------------------------------------------------------------
# 1. Provider Factory / 配置化 / 生产 fail-closed
# ---------------------------------------------------------------------------
def test_factory_builds_all_supported_types():
    factory = LLMProviderFactory(transport=FakeTransport([_body()]))
    assert isinstance(factory.create(_openai_cfg(provider_type="openai_compatible")), OpenAICompatibleProvider)
    assert factory.create(_openai_cfg(provider_type="deepseek")).provider_type == "deepseek"
    assert factory.create(_openai_cfg(provider_type="custom")).provider_type == "custom"
    assert isinstance(factory.create(LLMProviderConfig(name="m", provider_type="mock")), MockProvider)


def test_config_requires_endpoint_and_model_no_hardcode():
    with pytest.raises(Exception):
        LLMProviderConfig(name="x", provider_type="openai_compatible", model="m")  # 缺 base_url
    with pytest.raises(Exception):
        LLMProviderConfig(name="x", provider_type="custom", base_url="https://e/v1")  # 缺 model
    cfg = config_from_settings()
    assert cfg.provider_type == "mock" and cfg.base_url is None and cfg.model is None


def test_configs_from_settings_parses_json_env(monkeypatch):
    monkeypatch.setenv("QA_LLM_KEY", "sk-from-env")
    raw = json.dumps([{
        "name": "prov1", "provider_type": "deepseek", "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat", "api_key_env": "QA_LLM_KEY",
    }])

    class _S:
        llm_providers = raw

    configs = configs_from_settings(_S())
    assert len(configs) == 1 and configs[0].provider_type == "deepseek"
    assert configs[0].api_key_value == "sk-from-env"


def test_factory_production_fail_closed():
    factory = LLMProviderFactory(transport=FakeTransport([_body()]))
    with pytest.raises(LLMConfigError):
        factory.create(LLMProviderConfig(name="m", provider_type="mock"), production=True)
    cfg = LLMProviderConfig(
        name="oa", provider_type="openai_compatible", base_url="https://e/v1", model="m", api_key=None
    )
    with pytest.raises(LLMConfigError) as exc:
        factory.create(cfg, production=True)
    assert "API Key" in str(exc.value)


# ---------------------------------------------------------------------------
# 2. API Key 安全（加密/掩码/不入 repr/log/payload）
# ---------------------------------------------------------------------------
def test_mask_secret():
    assert mask_secret(None) == "***"
    assert mask_secret("ab") == "***"
    assert mask_secret("sk-123456") == "***3456"


def test_api_key_encrypted_at_rest_and_masked(monkeypatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p210-qa-encryption-key")
    from app.core.config import get_settings

    get_settings.cache_clear()
    store = InMemoryProviderConfigStore()
    store.upsert(_openai_cfg())
    raw = store.raw_row("oa")
    assert raw is not None and "api_key" not in raw
    ciphertext = raw["api_key_encrypted"]
    assert ciphertext and API_KEY not in ciphertext
    assert API_KEY not in json.dumps({k: str(v) for k, v in raw.items()})
    assert decrypt_api_key(ciphertext) == API_KEY
    assert store.get_config("oa").api_key_value == API_KEY
    safe = store.safe_view("oa")
    assert safe["has_api_key"] is True and safe["api_key_masked"] == "***" + API_KEY[-4:]
    assert API_KEY not in json.dumps(safe)
    get_settings.cache_clear()


def test_encrypt_decrypt_roundtrip(monkeypatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p210-qa-roundtrip")
    from app.core.config import get_settings

    get_settings.cache_clear()
    token = encrypt_api_key(API_KEY)
    assert token != API_KEY and decrypt_api_key(token) == API_KEY
    get_settings.cache_clear()


def test_api_key_not_in_repr_safe_dict_payload_or_logs(caplog):
    cfg = _openai_cfg()
    assert API_KEY not in repr(cfg)
    assert API_KEY not in json.dumps(cfg.to_safe_dict())
    transport = FakeTransport([_body()])
    provider = OpenAICompatibleProvider(cfg, transport=transport)
    with caplog.at_level(logging.DEBUG):
        provider.chat(_req("hello world"))
    sent = transport.calls[0]
    assert sent["headers"]["Authorization"] == f"Bearer {API_KEY}"  # 仅用于鉴权头
    assert API_KEY not in json.dumps(sent["payload"])
    assert API_KEY not in caplog.text
    assert API_KEY not in _req("hello").model_dump_json()


def test_llm_api_key_registered_for_log_redaction():
    from app.core.config import Settings
    from app.core.redaction import known_secret_values

    assert "sk-redact-me" in known_secret_values(Settings(llm_api_key="sk-redact-me"))


# ---------------------------------------------------------------------------
# 3. 连接测试
# ---------------------------------------------------------------------------
def test_mock_test_connection_ok():
    result = MockProvider(LLMProviderConfig(name="m", provider_type="mock")).test_connection()
    assert result["ok"] is True and result["mock"] is True


def test_real_test_connection_ok_with_fake_transport():
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=FakeTransport([_body()]))
    result = provider.test_connection()
    assert result["ok"] is True and result["mock"] is False


def test_test_connection_auth_error_is_safe():
    vendor = json.dumps({"error": {"message": "invalid key provided by vendor XYZ"}})
    provider = OpenAICompatibleProvider(
        _openai_cfg(max_retries=0), transport=FakeTransport([HttpTransportResponse(401, {}, vendor)])
    )
    result = provider.test_connection()
    assert result["ok"] is False and result["error_code"] == "authentication_error"
    assert "vendor XYZ" not in json.dumps(result)


# ---------------------------------------------------------------------------
# 4. 超时 / 错误 / 重试上限
# ---------------------------------------------------------------------------
def test_timeout_mapped_and_retried_to_limit():
    transport = FakeTransport([TransportTimeout("t")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    with pytest.raises(LLMTimeoutError):
        provider.chat(_req())
    assert len(transport.calls) == 3  # 1 + 2 重试


def test_connection_error_mapped():
    transport = FakeTransport([TransportConnectionError("c")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=0), transport=transport)
    with pytest.raises(Exception) as exc:
        provider.chat(_req())
    assert exc.value.code == "connection_error"


def test_retry_then_success_on_500():
    transport = FakeTransport([HttpTransportResponse(500, {}, "boom"), _body("ok")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    assert provider.chat(_req()).content == "ok"
    assert len(transport.calls) == 2


def test_persistent_500_reaches_retry_limit():
    transport = FakeTransport([HttpTransportResponse(503, {}, json.dumps({"error": "x"}))])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    with pytest.raises(LLMUpstreamError):
        provider.chat(_req())
    assert len(transport.calls) == 3


def test_401_not_retried():
    transport = FakeTransport([HttpTransportResponse(401, {}, "unauthorized")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=3), transport=transport)
    with pytest.raises(LLMAuthenticationError):
        provider.chat(_req())
    assert len(transport.calls) == 1


def test_429_retried_and_mapped():
    transport = FakeTransport([HttpTransportResponse(429, {}, "rate"), HttpTransportResponse(429, {}, "rate")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=1), transport=transport)
    with pytest.raises(LLMRateLimitError):
        provider.chat(_req())
    assert len(transport.calls) == 2


def test_vendor_error_body_not_exposed():
    vendor = json.dumps({"error": {"message": "internal detail SHOULD-NOT-LEAK"}})
    transport = FakeTransport([HttpTransportResponse(500, {}, vendor)])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=0), transport=transport)
    with pytest.raises(LLMUpstreamError) as exc:
        provider.chat(_req())
    assert "SHOULD-NOT-LEAK" not in str(exc.value)
    assert exc.value.http_status == 500


def test_bad_request_4xx_not_retried():
    transport = FakeTransport([HttpTransportResponse(400, {}, "bad")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    with pytest.raises(LLMUpstreamError) as exc:
        provider.chat(_req())
    assert exc.value.code == "bad_request" and len(transport.calls) == 1


# ---------------------------------------------------------------------------
# 5. 结构化输出 / 非法 JSON
# ---------------------------------------------------------------------------
def test_structured_json_success():
    transport = FakeTransport([_body(content=json.dumps({"answer": 42}))])
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=transport)
    resp = provider.chat(_req(response_format=ResponseFormat.JSON_OBJECT))
    assert resp.structured == {"answer": 42}
    assert transport.calls[0]["payload"]["response_format"] == {"type": "json_object"}


def test_invalid_json_raises():
    transport = FakeTransport([_body(content="{not valid json")])
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=transport)
    with pytest.raises(LLMInvalidResponseError) as exc:
        provider.chat(_req(response_format=ResponseFormat.JSON_OBJECT))
    assert exc.value.code == "invalid_json"


def test_missing_choices_raises_invalid_structure():
    transport = FakeTransport([HttpTransportResponse(200, {}, json.dumps({"id": "x"}))])
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=transport)
    with pytest.raises(LLMInvalidResponseError) as exc:
        provider.chat(_req())
    assert exc.value.code == "invalid_structure"


def test_mock_invalid_json_path():
    provider = MockProvider(
        LLMProviderConfig(name="m", provider_type="mock", extras={"mock_invalid_json": True})
    )
    with pytest.raises(LLMInvalidResponseError):
        provider.chat(_req(response_format=ResponseFormat.JSON_OBJECT))


# ---------------------------------------------------------------------------
# 6. token 上限 / 成本估算 / 上限 fail-fast
# ---------------------------------------------------------------------------
def test_max_tokens_passed_to_payload():
    transport = FakeTransport([_body()])
    provider = OpenAICompatibleProvider(_openai_cfg(max_tokens=777), transport=transport)
    provider.chat(_req("hi", max_tokens=321))
    assert transport.calls[0]["payload"]["max_tokens"] == 321  # 请求级覆盖
    transport2 = FakeTransport([_body()])
    OpenAICompatibleProvider(_openai_cfg(max_tokens=777), transport=transport2).chat(_req("hi"))
    assert transport2.calls[0]["payload"]["max_tokens"] == 777  # 配置级默认


def test_cost_estimator_and_budget():
    usage = LLMUsage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500)
    assert CostEstimator.estimate(usage, 1.0, 2.0) == 2.0
    BudgetGuard(1.0, scope="request").check(0.5)
    with pytest.raises(LLMBudgetExceededError):
        BudgetGuard(1.0, scope="request").check(1.5)
    BudgetGuard(None).check(10_000.0)


def test_client_precheck_blocks_over_request_cap():
    cfg = LLMProviderConfig(
        name="m", provider_type="mock", max_tokens=10_000,
        input_cost_per_1k_usd=10.0, output_cost_per_1k_usd=10.0, max_cost_usd_per_request=0.001,
    )
    provider = MockProvider(cfg)
    client = LLMClient(provider, organization_id=1)
    with pytest.raises(LLMBudgetExceededError):
        client.chat(_req("hi"))
    assert provider.calls == []  # fail-fast：未发生调用


def test_client_org_cap_accumulates():
    cfg = LLMProviderConfig(
        name="m", provider_type="mock", max_tokens=1,
        input_cost_per_1k_usd=1000.0, output_cost_per_1k_usd=1000.0,
    )
    provider = MockProvider(cfg)
    ledger = UsageLedger()
    client = LLMClient(provider, usage_ledger=ledger, organization_id=9, max_cost_usd_per_org=1e-9)
    with pytest.raises(LLMBudgetExceededError):
        client.chat(_req("x"))
    assert ledger.summary(9)["calls"] == 0


# ---------------------------------------------------------------------------
# 7. 用量按组织记录（成功/失败均记录）
# ---------------------------------------------------------------------------
def test_usage_recorded_by_org():
    cfg = LLMProviderConfig(name="m", provider_type="mock",
                            input_cost_per_1k_usd=1000.0, output_cost_per_1k_usd=1000.0)
    provider = MockProvider(cfg, default_content="abcdefgh")
    ledger = UsageLedger()
    client = LLMClient(provider, usage_ledger=ledger, organization_id=5)
    client.chat(_req("hello"))
    client.chat(_req("world"), organization_id=6)
    assert ledger.summary(5)["calls"] == 1 and ledger.summary(5)["cost_usd"] > 0
    assert ledger.summary(6)["calls"] == 1
    assert set(ledger.summary_by_org().keys()) == {5, 6}


def test_error_usage_recorded_status_error():
    provider = MockProvider(
        LLMProviderConfig(name="m", provider_type="mock"),
        raise_error=LLMUpstreamError("boom", provider="m", code="upstream_error"),
    )
    ledger = UsageLedger()
    client = LLMClient(provider, usage_ledger=ledger, organization_id=3)
    with pytest.raises(LLMUpstreamError):
        client.chat(_req())
    summary = ledger.summary(3)
    assert summary["calls"] == 1 and summary["error_calls"] == 1 and summary["cost_usd"] == 0.0


def test_client_unavailable_when_provider_disabled():
    cfg = LLMProviderConfig(name="m", provider_type="mock", enabled=False)
    with pytest.raises(LLMUnavailableError):
        LLMClient(MockProvider(cfg), organization_id=1).chat(_req())


# ---------------------------------------------------------------------------
# 8. Registry（全局开关 / 启停 / 掩码视图 / 生产禁 Mock）
# ---------------------------------------------------------------------------
def test_registry_global_disabled_fail_closed():
    registry = ProviderRegistry([LLMProviderConfig(name="m", provider_type="mock")], global_enabled=False)
    with pytest.raises(LLMUnavailableError):
        registry.get("m")


def test_registry_enable_disable_toggle():
    registry = ProviderRegistry([LLMProviderConfig(name="m", provider_type="mock")], global_enabled=True)
    assert registry.get("m").name == "m"
    assert registry.set_enabled("m", False) is True
    with pytest.raises(LLMUnavailableError):
        registry.get("m")
    assert registry.set_enabled("m", True) is True
    assert registry.set_enabled("nope", True) is False


def test_registry_list_masked_no_plaintext():
    registry = ProviderRegistry(
        [_openai_cfg(), LLMProviderConfig(name="m", provider_type="mock")], global_enabled=True
    )
    view = registry.list_providers()
    assert API_KEY not in json.dumps(view)
    oa = next(v for v in view if v["name"] == "oa")
    assert oa["api_key_masked"] == "***" + API_KEY[-4:]


def test_registry_production_mock_forbidden():
    registry = ProviderRegistry(
        [LLMProviderConfig(name="m", provider_type="mock")], global_enabled=True, production=True
    )
    with pytest.raises(LLMConfigError):
        registry.get("m")


# ---------------------------------------------------------------------------
# 9. 管理 API（独立挂载；掩码/测试连接/启停/按组织用量/无明文密钥）
# ---------------------------------------------------------------------------
@pytest.fixture()
def api_client():
    from app.ai.registry import get_provider_registry, get_usage_ledger
    from app.api.ai_provider import router as ai_router
    from app.security.deps import get_tenant_context
    from app.security.tenant import TenantContext

    registry = ProviderRegistry(
        [_openai_cfg(), LLMProviderConfig(name="m", provider_type="mock")], global_enabled=True
    )
    ledger = UsageLedger()
    app = FastAPI()
    app.include_router(ai_router)
    app.dependency_overrides[get_provider_registry] = lambda: registry
    app.dependency_overrides[get_usage_ledger] = lambda: ledger
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(organization_id=1, user_id=7, role="admin")
    with TestClient(app) as client:
        client._test_ledger = ledger  # type: ignore[attr-defined]
        yield client


def test_api_list_providers_masked(api_client):
    r = api_client.get("/api/v1/ai/providers")
    assert r.status_code == 200
    assert API_KEY not in r.text
    assert {p["name"] for p in r.json()["providers"]} == {"oa", "m"}


def test_api_test_connection(api_client):
    body = api_client.post("/api/v1/ai/providers/m/test").json()
    assert body["ok"] is True and body["mock"] is True and "api_key_masked" in body


def test_api_toggle_enabled(api_client):
    assert api_client.post("/api/v1/ai/providers/m/enabled", json={"enabled": False}).json()["enabled"] is False
    assert api_client.post("/api/v1/ai/providers/m/enabled", json={"enabled": True}).json()["enabled"] is True
    assert api_client.post("/api/v1/ai/providers/nope/enabled", json={"enabled": True}).status_code == 404


def test_api_usage_by_org(api_client):
    api_client._test_ledger.record(  # type: ignore[attr-defined]
        organization_id=1, provider="m", model="mock-model",
        usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        cost_usd=0.02, latency_ms=3.0, status="success",
    )
    body = api_client.get("/api/v1/ai/usage").json()
    assert body["organization_id"] == 1 and body["calls"] == 1 and body["total_tokens"] == 15
    assert abs(body["cost_usd"] - 0.02) < 1e-9
