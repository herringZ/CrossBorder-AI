"""P2.10-01 统一 LLM Provider 抽象层 —— 单元测试。

覆盖任务验收：
- provider / factory：按配置构建（openai_compatible / deepseek / custom / mock）、生产 fail-closed；
- key 加密：加密落库无明文、读取解密、对外只写掩码、日志/Prompt 无明文；
- 连接：Mock/真实(假传输) 测试连接、错误分类；
- 超时：传输超时映射 + 重试上限；
- 非法 JSON：结构化模式解析失败明确报错；
- 成本上限：CostEstimator 计价、BudgetGuard、LLMClient 预检 fail-fast、按组织累计；
- 用量/成本记录：按组织聚合（成功/失败均记录）；
- 重试上限：500 重试后成功 / 持续失败到达上限；401 不重试；
- 供应商错误不原样暴露；
- 管理 API（测试连接 / 启用禁用 / 按组织用量）——独立 FastAPI 挂载验证。

真实模型/网络 = NOT VERIFIED（全部用 MockProvider 与注入式 FakeTransport 覆盖，无外网）。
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
from app.ai.transport import (
    HttpTransportResponse,
    TransportConnectionError,
    TransportTimeout,
)
from app.ai.types import (
    ChatCompletionRequest,
    ChatMessage,
    ChatRole,
    LLMUsage,
    ResponseFormat,
)
from app.ai.usage import UsageLedger

API_KEY = "sk-SUPERSECRET-do-not-leak-1234"


# ---------------------------------------------------------------------------
# 假传输（实现 HttpTransport 协议；按序列返回响应或抛异常）
# ---------------------------------------------------------------------------
class FakeTransport:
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
    return ChatCompletionRequest(
        messages=[ChatMessage(role=ChatRole.USER, content=content)], **kwargs
    )


def _openai_cfg(**overrides) -> LLMProviderConfig:
    base = dict(
        name="oa",
        provider_type="openai_compatible",
        base_url="https://example.invalid/v1",
        model="test-model",
        api_key=SecretStr(API_KEY),
        max_retries=2,
        retry_backoff_seconds=0.0,
        timeout_seconds=5.0,
    )
    base.update(overrides)
    return LLMProviderConfig(**base)


# ---------------------------------------------------------------------------
# 1. 配置与 factory
# ---------------------------------------------------------------------------
def test_config_validation_rejects_non_mock_without_endpoint_or_model():
    with pytest.raises(Exception):
        LLMProviderConfig(name="x", provider_type="openai_compatible", model="m")  # 缺 base_url
    with pytest.raises(Exception):
        LLMProviderConfig(
            name="x", provider_type="custom", base_url="https://e/v1"
        )  # 缺 model


def test_factory_builds_supported_types_and_rejects_unknown():
    factory = LLMProviderFactory(transport=FakeTransport([_body()]))
    assert isinstance(factory.create(_openai_cfg(provider_type="openai_compatible")), OpenAICompatibleProvider)
    assert factory.create(_openai_cfg(provider_type="deepseek")).provider_type == "deepseek"
    assert factory.create(_openai_cfg(provider_type="custom")).provider_type == "custom"
    mock_cfg = LLMProviderConfig(name="m", provider_type="mock")
    assert isinstance(factory.create(mock_cfg), MockProvider)
    bad = LLMProviderConfig(name="m", provider_type="mock")
    bad.provider_type = "not-a-type"  # 绕过校验，直接测 factory 分支
    with pytest.raises(LLMConfigError):
        factory.create(bad)


def test_factory_production_fail_closed():
    factory = LLMProviderFactory(transport=FakeTransport([_body()]))
    # 生产禁 Mock
    with pytest.raises(LLMConfigError) as exc:
        factory.create(LLMProviderConfig(name="m", provider_type="mock"), production=True)
    assert "mock" in str(exc.value).lower() or "Mock" in str(exc.value)
    # 生产非 Mock 缺 Key
    cfg = LLMProviderConfig(
        name="oa", provider_type="openai_compatible",
        base_url="https://e/v1", model="m", api_key=None,
    )
    with pytest.raises(LLMConfigError) as exc2:
        factory.create(cfg, production=True)
    assert "API Key" in str(exc2.value)


def test_config_from_settings_no_hardcoded_endpoint():
    cfg = config_from_settings()  # 默认 mock，无硬编码 endpoint/model
    assert cfg.provider_type == "mock"
    assert cfg.base_url is None and cfg.model is None


def test_configs_from_settings_parses_json_and_env(monkeypatch):
    monkeypatch.setenv("MY_LLM_KEY", "sk-from-env")
    raw = json.dumps([
        {"name": "prov1", "provider_type": "deepseek", "base_url": "https://api.deepseek.com/v1",
         "model": "deepseek-chat", "api_key_env": "MY_LLM_KEY"}
    ])

    class _S:
        llm_providers = raw

    configs = configs_from_settings(_S())
    assert len(configs) == 1
    assert configs[0].provider_type == "deepseek"
    assert configs[0].api_key_value == "sk-from-env"


# ---------------------------------------------------------------------------
# 2. API Key 加密 / 掩码 / 不入日志/Prompt
# ---------------------------------------------------------------------------
def test_mask_secret():
    assert mask_secret(None) == "***"
    assert mask_secret("ab") == "***"
    assert mask_secret("sk-123456") == "***3456"


def test_api_key_encrypted_at_rest_and_masked(monkeypatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p210-test-encryption-key")
    from app.core.config import get_settings

    get_settings.cache_clear()
    store = InMemoryProviderConfigStore()
    cfg = _openai_cfg()
    store.upsert(cfg)

    raw = store.raw_row("oa")
    assert raw is not None
    assert "api_key" not in raw  # 存储内无明文键名
    ciphertext = raw["api_key_encrypted"]
    assert ciphertext and API_KEY not in ciphertext  # 密文不含明文
    assert API_KEY not in json.dumps({k: str(v) for k, v in raw.items()})

    # 加密可解回原文
    assert decrypt_api_key(ciphertext) == API_KEY
    # 读取解密（内部）与安全视图（掩码）
    restored = store.get_config("oa")
    assert restored.api_key_value == API_KEY
    safe = store.safe_view("oa")
    assert safe["has_api_key"] is True
    assert safe["api_key_masked"] == "***" + API_KEY[-4:]
    assert API_KEY not in json.dumps(safe)
    get_settings.cache_clear()


def test_encrypt_decrypt_roundtrip(monkeypatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p210-roundtrip-key")
    from app.core.config import get_settings

    get_settings.cache_clear()
    token = encrypt_api_key(API_KEY)
    assert token != API_KEY
    assert decrypt_api_key(token) == API_KEY
    get_settings.cache_clear()


def test_api_key_not_in_repr_or_safe_dict():
    cfg = _openai_cfg()
    assert API_KEY not in repr(cfg)
    assert API_KEY not in json.dumps(cfg.to_safe_dict())
    assert cfg.masked_api_key() == "***" + API_KEY[-4:]


def test_api_key_not_in_request_payload_or_logs(caplog):
    transport = FakeTransport([_body()])
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=transport)
    with caplog.at_level(logging.DEBUG):
        provider.chat(_req("hello world"))
    # 头部含 Bearer（正确用法），但 payload / 日志绝不含明文
    sent = transport.calls[0]
    assert sent["headers"]["Authorization"] == f"Bearer {API_KEY}"
    assert API_KEY not in json.dumps(sent["payload"])
    assert API_KEY not in caplog.text
    # 请求对象本身不含密钥
    assert API_KEY not in _req("hello").model_dump_json()


def test_llm_api_key_registered_for_log_redaction():
    from app.core.config import Settings
    from app.core.redaction import known_secret_values

    values = known_secret_values(Settings(llm_api_key="sk-redact-me"))
    assert "sk-redact-me" in values


# ---------------------------------------------------------------------------
# 3. 连接测试
# ---------------------------------------------------------------------------
def test_mock_test_connection_ok():
    provider = MockProvider(LLMProviderConfig(name="m", provider_type="mock"))
    result = provider.test_connection()
    assert result["ok"] is True and result["mock"] is True


def test_real_test_connection_ok_with_fake_transport():
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=FakeTransport([_body()]))
    result = provider.test_connection()
    assert result["ok"] is True and result["mock"] is False


def test_test_connection_auth_error_is_safe():
    vendor_body = json.dumps({"error": {"message": "invalid key provided by vendor XYZ"}})
    transport = FakeTransport([HttpTransportResponse(401, {}, vendor_body)])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=0), transport=transport)
    result = provider.test_connection()
    assert result["ok"] is False
    assert result["error_code"] == "authentication_error"
    assert "vendor XYZ" not in json.dumps(result)


# ---------------------------------------------------------------------------
# 4. 超时 + 重试上限
# ---------------------------------------------------------------------------
def test_timeout_mapped_and_retried_up_to_limit():
    transport = FakeTransport([TransportTimeout("t")])  # 持续超时
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    with pytest.raises(LLMTimeoutError):
        provider.chat(_req())
    assert len(transport.calls) == 3  # 1 次 + 2 重试


def test_connection_error_mapped():
    transport = FakeTransport([TransportConnectionError("c")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=0), transport=transport)
    with pytest.raises(Exception) as exc:
        provider.chat(_req())
    assert exc.value.code == "connection_error"


def test_retry_then_success_on_500():
    transport = FakeTransport([HttpTransportResponse(500, {}, "boom"), _body("ok")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    resp = provider.chat(_req())
    assert resp.content == "ok"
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
    vendor_body = json.dumps({"error": {"message": "internal detail SHOULD-NOT-LEAK"}})
    transport = FakeTransport([HttpTransportResponse(500, {}, vendor_body)])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=0), transport=transport)
    with pytest.raises(LLMUpstreamError) as exc:
        provider.chat(_req())
    assert "SHOULD-NOT-LEAK" not in str(exc.value)
    assert "internal detail" not in str(exc.value)
    assert exc.value.http_status == 500


def test_bad_request_4xx_not_retried():
    transport = FakeTransport([HttpTransportResponse(400, {}, "bad")])
    provider = OpenAICompatibleProvider(_openai_cfg(max_retries=2), transport=transport)
    with pytest.raises(LLMUpstreamError) as exc:
        provider.chat(_req())
    assert exc.value.code == "bad_request"
    assert len(transport.calls) == 1


# ---------------------------------------------------------------------------
# 5. 结构化 JSON
# ---------------------------------------------------------------------------
def test_structured_json_success():
    transport = FakeTransport([_body(content=json.dumps({"answer": 42}))])
    provider = OpenAICompatibleProvider(_openai_cfg(), transport=transport)
    resp = provider.chat(_req(response_format=ResponseFormat.JSON_OBJECT))
    assert resp.structured == {"answer": 42}
    # 请求确实下发了 response_format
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
# 6. 成本估算与上限
# ---------------------------------------------------------------------------
def test_cost_estimator():
    usage = LLMUsage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500)
    assert CostEstimator.estimate(usage, 1.0, 2.0) == 2.0  # 1.0 + 1.0
    assert CostEstimator.estimate(LLMUsage(prompt_tokens=0, completion_tokens=0), 5.0, 5.0) == 0.0


def test_budget_guard_raises_over_cap():
    BudgetGuard(1.0, scope="request").check(0.5)  # ok
    with pytest.raises(LLMBudgetExceededError):
        BudgetGuard(1.0, scope="request").check(1.5)
    BudgetGuard(None).check(10_000.0)  # None=不限


def test_client_precheck_blocks_over_request_cap():
    # 高单价 + 大 max_tokens -> 最坏上界超限 -> 调用前拦截（provider 不被调用）
    cfg = LLMProviderConfig(
        name="m", provider_type="mock", max_tokens=10_000,
        input_cost_per_1k_usd=10.0, output_cost_per_1k_usd=10.0,
        max_cost_usd_per_request=0.001,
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
    # 组织累计上限设为极小 -> 第一次请求的最坏上界即超限
    client = LLMClient(provider, usage_ledger=ledger, organization_id=9, max_cost_usd_per_org=1e-9)
    with pytest.raises(LLMBudgetExceededError):
        client.chat(_req("x"))
    assert ledger.summary(9)["calls"] == 0  # 预检拦截，无记录


# ---------------------------------------------------------------------------
# 7. 用量/成本记录（按组织）
# ---------------------------------------------------------------------------
def test_usage_recorded_and_aggregated_by_org():
    cfg = LLMProviderConfig(
        name="m", provider_type="mock",
        input_cost_per_1k_usd=1000.0, output_cost_per_1k_usd=1000.0,
    )
    provider = MockProvider(cfg, default_content="abcdefgh")
    ledger = UsageLedger()
    client = LLMClient(provider, usage_ledger=ledger, organization_id=5)
    client.chat(_req("hello"))
    client.chat(_req("world"), organization_id=6)

    s5 = ledger.summary(5)
    assert s5["calls"] == 1 and s5["success_calls"] == 1
    assert s5["total_tokens"] > 0 and s5["cost_usd"] > 0
    s6 = ledger.summary(6)
    assert s6["calls"] == 1
    by_org = ledger.summary_by_org()
    assert set(by_org.keys()) == {5, 6}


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
    assert summary["calls"] == 1 and summary["error_calls"] == 1
    assert summary["cost_usd"] == 0.0


def test_client_unavailable_when_provider_disabled():
    cfg = LLMProviderConfig(name="m", provider_type="mock", enabled=False)
    client = LLMClient(MockProvider(cfg), organization_id=1)
    with pytest.raises(LLMUnavailableError):
        client.chat(_req())


# ---------------------------------------------------------------------------
# 8. Registry（启用禁用 / 全局开关 / 掩码视图 / 生产禁 mock）
# ---------------------------------------------------------------------------
def test_registry_global_disabled_fail_closed():
    registry = ProviderRegistry(
        [LLMProviderConfig(name="m", provider_type="mock")], global_enabled=False
    )
    with pytest.raises(LLMUnavailableError):
        registry.get("m")


def test_registry_enable_disable_toggle():
    registry = ProviderRegistry(
        [LLMProviderConfig(name="m", provider_type="mock")], global_enabled=True
    )
    provider = registry.get("m")
    assert provider.name == "m"
    assert registry.set_enabled("m", False) is True
    with pytest.raises(LLMUnavailableError):
        registry.get("m")
    assert registry.set_enabled("m", True) is True
    assert registry.get("m").name == "m"
    assert registry.set_enabled("nope", True) is False


def test_registry_list_masked_no_plaintext():
    registry = ProviderRegistry(
        [_openai_cfg(), LLMProviderConfig(name="m", provider_type="mock")],
        global_enabled=True,
    )
    view = registry.list_providers()
    dumped = json.dumps(view)
    assert API_KEY not in dumped
    oa = next(v for v in view if v["name"] == "oa")
    assert oa["api_key_masked"] == "***" + API_KEY[-4:]


def test_registry_production_mock_forbidden():
    registry = ProviderRegistry(
        [LLMProviderConfig(name="m", provider_type="mock")],
        global_enabled=True, production=True,
    )
    with pytest.raises(LLMConfigError):
        registry.get("m")


# ---------------------------------------------------------------------------
# 9. 管理 API（独立挂载；验证测试连接 / 启用禁用 / 按组织用量 / 无明文密钥）
# ---------------------------------------------------------------------------
@pytest.fixture()
def api_client():
    from app.api.ai_provider import router as ai_router
    from app.ai.registry import get_provider_registry, get_usage_ledger
    from app.security.deps import get_tenant_context
    from app.security.tenant import TenantContext

    registry = ProviderRegistry(
        [_openai_cfg(), LLMProviderConfig(name="m", provider_type="mock")],
        global_enabled=True,
    )
    ledger = UsageLedger()

    app = FastAPI()
    app.include_router(ai_router)
    app.dependency_overrides[get_provider_registry] = lambda: registry
    app.dependency_overrides[get_usage_ledger] = lambda: ledger
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        organization_id=1, user_id=7, role="admin"
    )
    with TestClient(app) as client:
        client._test_registry = registry  # type: ignore[attr-defined]
        client._test_ledger = ledger  # type: ignore[attr-defined]
        yield client


def test_api_list_providers_masked(api_client):
    r = api_client.get("/api/v1/ai/providers")
    assert r.status_code == 200
    data = r.json()
    assert data["global_enabled"] is True
    assert API_KEY not in r.text
    names = {p["name"] for p in data["providers"]}
    assert names == {"oa", "m"}


def test_api_test_connection(api_client):
    r = api_client.post("/api/v1/ai/providers/m/test")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["mock"] is True
    assert "api_key_masked" in body


def test_api_toggle_enabled(api_client):
    r = api_client.post("/api/v1/ai/providers/m/enabled", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["enabled"] is False
    # 再次启用
    r2 = api_client.post("/api/v1/ai/providers/m/enabled", json={"enabled": True})
    assert r2.status_code == 200 and r2.json()["enabled"] is True


def test_api_toggle_unknown_404(api_client):
    r = api_client.post("/api/v1/ai/providers/nope/enabled", json={"enabled": True})
    assert r.status_code == 404


def test_api_usage_by_org(api_client):
    ledger = api_client._test_ledger  # type: ignore[attr-defined]
    ledger.record(organization_id=1, provider="m", model="mock-model",
                  usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                  cost_usd=0.02, latency_ms=3.0, status="success")
    r = api_client.get("/api/v1/ai/usage")
    assert r.status_code == 200
    body = r.json()
    assert body["organization_id"] == 1
    assert body["calls"] == 1 and body["total_tokens"] == 15
    assert abs(body["cost_usd"] - 0.02) < 1e-9


# ---------------------------------------------------------------------------
# 10. REV-AI-04：GET /ai/providers 平台管理员限定 + 最小暴露
# ---------------------------------------------------------------------------
_MINIMAL_FIELDS = {"name", "provider_type", "enabled", "available", "default", "has_api_key"}


def test_api_list_providers_minimal_exposure(api_client):
    """REV-AI-04：列表仅暴露最小字段；不含 base_url/model/api_key_masked。"""
    r = api_client.get("/api/v1/ai/providers")
    assert r.status_code == 200
    data = r.json()
    assert {p["name"] for p in data["providers"]} == {"oa", "m"}
    for p in data["providers"]:
        assert "base_url" not in p, "不得暴露内部端点 base_url"
        assert "model" not in p, "不得暴露 model"
        assert "api_key_masked" not in p, "不得暴露密钥末 4 位"
        assert set(p) <= _MINIMAL_FIELDS
        assert "has_api_key" in p
    assert API_KEY not in r.text


def _patch_settings(monkeypatch, *, app_env: str, admin_ids: str) -> None:
    """就地改写进程级 Settings 单例（monkeypatch 自动回滚），用于模拟生产门禁。"""
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "app_env", app_env, raising=False)
    monkeypatch.setattr(s, "ai_platform_admin_user_ids", admin_ids, raising=False)


def test_api_list_providers_prod_no_admin_403(api_client, monkeypatch):
    """生产未配置平台管理员 -> fail-closed 403（不向普通成员暴露 provider 信息）。"""
    _patch_settings(monkeypatch, app_env="production", admin_ids="")
    r = api_client.get("/api/v1/ai/providers")
    assert r.status_code == 403


def test_api_list_providers_prod_admin_ok_minimal(api_client, monkeypatch):
    """生产配置了平台管理员（当前 user_id=7）-> 200 且仍为最小暴露。"""
    _patch_settings(monkeypatch, app_env="production", admin_ids="7")
    r = api_client.get("/api/v1/ai/providers")
    assert r.status_code == 200
    for p in r.json()["providers"]:
        assert set(p) <= _MINIMAL_FIELDS
        assert "base_url" not in p and "api_key_masked" not in p


def test_api_list_providers_prod_non_admin_403(api_client, monkeypatch):
    """生产配置了管理员但当前用户不在白名单 -> 403。"""
    _patch_settings(monkeypatch, app_env="production", admin_ids="999")
    assert api_client.get("/api/v1/ai/providers").status_code == 403
