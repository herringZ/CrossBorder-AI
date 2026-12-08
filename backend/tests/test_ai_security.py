"""P2.10-11 AI 安全与数据保护（纵深加固）测试。

覆盖本次加固：
- LLM 输入上限（prompt 字符数超限 fail-closed，防成本放大/超上下文）；
- 组织累计成本额度真正接线（analytics / agent 的 LLMClient 传入 llm_max_cost_usd_per_org）；
- AI 端点频率限制（按 org+user 计数，超限 429；限流器故障 fail-open）；
- Agent 消息长度上限（schema + runtime 双重校验）；
- P2.9 L-E 读路径强制 mask（不信任上游 masked 标志，明文 PII 不外泄）；
- 告警 secret-safe（detail 中 secret/PII 被剔除，不落日志明文）；
- Prompt 净化（secret/PII 字段递归替换为 ***REDACTED***，不进 LLM）。

只读、离线；真实模型/真实平台 = NOT VERIFIED（MockProvider + 本地镜像）。
"""
from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai.client import LLMClient
from app.ai.config import LLMProviderConfig
from app.ai.errors import LLMBudgetExceededError, LLMInputTooLargeError
from app.ai.providers.mock import MockProvider
from app.ai.types import ChatCompletionRequest, ChatMessage, ChatRole
from app.adapters.platforms.shopee.dto.order import OrderDetail, RecipientAddress
from app.core.alerting import emit_alert, sanitize_detail
from app.core.config import get_settings
from app.db.base import Base
from app.models.organization import Organization
from app.security.tenant import TenantContext
from app.services import rate_limit as rl
from app.services.agent_prompt_guard import sanitize_for_prompt
from app.services.agent_runtime import AgentRuntime
from app.services.catalog_query_service import serialize_order_detail
from app.services.rate_limit import RateLimitedError, ai_rate_limit


# ---------------------------------------------------------------------------
# LLM 输入上限
# ---------------------------------------------------------------------------
def _request(content: str) -> ChatCompletionRequest:
    return ChatCompletionRequest(messages=[ChatMessage(role=ChatRole.USER, content=content)])


def test_llm_input_too_large_rejected(monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_max_input_chars", 10)
    provider = MockProvider(LLMProviderConfig(name="mock", provider_type="mock"))
    client = LLMClient(provider)
    with pytest.raises(LLMInputTooLargeError) as ei:
        client.chat(_request("x" * 100))
    assert ei.value.code == "input_too_large"
    # 预检在调用 provider 之前拒绝：未发生任何上游调用。
    assert provider.calls == []


def test_llm_input_within_limit_passes(monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_max_input_chars", 1000)
    provider = MockProvider(LLMProviderConfig(name="mock", provider_type="mock"))
    client = LLMClient(provider)
    resp = client.chat(_request("订单情况"))
    assert resp.content
    assert provider.calls  # 正常调用


# ---------------------------------------------------------------------------
# 组织累计成本额度接线 + 强制
# ---------------------------------------------------------------------------
def test_llm_org_cost_cap_enforced(monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_max_input_chars", 100000)
    cfg = LLMProviderConfig(
        name="mock", provider_type="mock",
        max_tokens=1000, input_cost_per_1k_usd=1.0, output_cost_per_1k_usd=1.0,
    )
    provider = MockProvider(cfg)
    # 组织上限极小 -> 预检 worst-case 必超 -> 拒绝（LLM 调用不发生）
    client = LLMClient(provider, max_cost_usd_per_org=0.0001)
    with pytest.raises(LLMBudgetExceededError):
        client.chat(_request("hello"), organization_id=1)
    assert provider.calls == []


def test_analytics_and_agent_org_cap_from_settings(monkeypatch):
    from app.analytics.base import BaseAnalysisService
    from app.ai.registry import ProviderRegistry

    monkeypatch.setattr(get_settings(), "llm_max_cost_usd_per_org", 5.0)
    assert BaseAnalysisService._org_cost_cap() == 5.0

    # Agent 解析出的 LLMClient 必须带组织成本上限（真正接线，而非仅字段存在）。
    import app.ai.registry as registry_mod

    registry = ProviderRegistry(
        [LLMProviderConfig(name="mock", provider_type="mock")], global_enabled=True
    )
    monkeypatch.setattr(registry_mod, "get_provider_registry", lambda: registry)

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Organization(id=1, name="O", slug="o"))
        s.commit()
        rt = AgentRuntime(s, TenantContext(organization_id=1, user_id=1, role="admin"))
        client, warnings = rt._resolve_client()
        assert warnings == []
        assert client is not None
        assert client.max_cost_usd_per_org == 5.0
    engine.dispose()


# ---------------------------------------------------------------------------
# AI 端点频率限制
# ---------------------------------------------------------------------------
def test_ai_rate_limit_enforced(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_rate_limit_per_window", 2)
    monkeypatch.setattr(get_settings(), "ai_rate_limit_window_seconds", 60)
    rl.reset_rate_limit_store_for_tests(rl.InMemoryRateLimitStore())
    try:
        ai_rate_limit(organization_id=1, user_id=7)
        ai_rate_limit(organization_id=1, user_id=7)
        with pytest.raises(RateLimitedError):
            ai_rate_limit(organization_id=1, user_id=7)
    finally:
        rl.reset_rate_limit_store_for_tests(None)


def test_ai_rate_limit_is_per_org_and_user(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_rate_limit_per_window", 1)
    monkeypatch.setattr(get_settings(), "ai_rate_limit_window_seconds", 60)
    rl.reset_rate_limit_store_for_tests(rl.InMemoryRateLimitStore())
    try:
        ai_rate_limit(organization_id=1, user_id=7)
        # 其它用户/其它组织额度独立，不共享计数
        ai_rate_limit(organization_id=1, user_id=8)
        ai_rate_limit(organization_id=2, user_id=7)
        with pytest.raises(RateLimitedError):
            ai_rate_limit(organization_id=1, user_id=7)
    finally:
        rl.reset_rate_limit_store_for_tests(None)


def test_ai_rate_limit_fail_open_on_store_error(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_rate_limit_per_window", 1)
    monkeypatch.setattr(get_settings(), "ai_rate_limit_window_seconds", 60)

    class _Broken:
        def incr(self, key, window):  # noqa: ANN001
            raise RuntimeError("store down")

    # 限流器故障 -> fail-open（不阻断合法只读分析）
    ai_rate_limit(organization_id=1, user_id=7, store=_Broken())


# ---------------------------------------------------------------------------
# Agent 消息长度上限
# ---------------------------------------------------------------------------
def test_agent_message_schema_max_length():
    from app.api.agent import AGENT_MAX_MESSAGE_CHARS, AgentMessageIn

    AgentMessageIn(content="ok")  # 正常
    with pytest.raises(ValidationError):
        AgentMessageIn(content="x" * (AGENT_MAX_MESSAGE_CHARS + 1))


def test_agent_runtime_message_length_guard(monkeypatch):
    monkeypatch.setattr(get_settings(), "agent_max_message_chars", 20)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with factory() as s:
        s.add(Organization(id=1, name="O", slug="o"))
        s.commit()
        rt = AgentRuntime(s, TenantContext(organization_id=1, user_id=1, role="admin"))
        sid = rt.create_session().id
        with pytest.raises(ValueError):
            rt.handle(sid, "x" * 200)
    engine.dispose()


# ---------------------------------------------------------------------------
# P2.9 L-E 读路径强制 mask（纵深防御）
# ---------------------------------------------------------------------------
def test_serialize_order_detail_forces_mask_when_upstream_not_masked():
    item = OrderDetail(
        order_sn="SN1",
        order_status="COMPLETED",
        currency="TWD",
        total_amount=100.0,
        recipient_address=RecipientAddress(
            name="Alice", phone="0900000000", full_address="Taipei 101", masked=False
        ),
    )
    out = serialize_order_detail(item)
    addr = out["recipient_address"]
    assert addr is not None
    # 即使上游 masked=False，读路径也强制脱敏
    assert addr["masked"] is True
    assert "Alice" not in (addr["name"] or "")
    assert "0900000000" not in (addr["phone"] or "")
    assert (addr["full_address"] or "").endswith("****")


def test_serialize_order_detail_keeps_placeholder_when_masked():
    from app.adapters.platforms.shopee.dto.order import PII_MASK

    item = OrderDetail(order_sn="SN2", recipient_address=RecipientAddress.masked_placeholder())
    out = serialize_order_detail(item)
    addr = out["recipient_address"]
    assert addr["masked"] is True
    assert addr["name"] == PII_MASK


# ---------------------------------------------------------------------------
# 告警 secret-safe / Prompt 净化
# ---------------------------------------------------------------------------
def test_emit_alert_sanitizes_secret_and_pii(caplog):
    caplog.set_level(logging.WARNING, logger="security.alert")
    emit_alert(
        "unit_test",
        severity="warning",
        organization_id=1,
        detail={
            "provider": "mock",
            "api_key": "sk-SUPERSECRET-123",
            "buyer_phone": "0900000000",
            "prompt": "system prompt text",
            "count": 2,
        },
    )
    text = caplog.text
    assert "sk-SUPERSECRET-123" not in text
    assert "0900000000" not in text
    assert "system prompt text" not in text
    assert "***REDACTED***" in text
    assert "provider" in text and "count" in text  # 安全字段保留


def test_sanitize_detail_direct():
    out = sanitize_detail({"api_key": "k", "nested": {"buyer_name": "Alice", "ok": 1}})
    assert out["api_key"] == "***REDACTED***"
    assert out["nested"]["buyer_name"] == "***REDACTED***"
    assert out["nested"]["ok"] == 1


def test_prompt_sanitize_removes_secret_and_pii():
    src = {
        "api_key": "sk-xyz",
        "buyer_name": "Alice",
        "buyer_phone": "0900000000",
        "metrics": {"order.total": 3},
        "items": [{"access_token": "tok", "qty": 2}],
    }
    out = sanitize_for_prompt(src)
    assert out["api_key"] == "***REDACTED***"
    assert out["buyer_name"] == "***REDACTED***"
    assert out["buyer_phone"] == "***REDACTED***"
    assert out["metrics"]["order.total"] == 3
    assert out["items"][0]["access_token"] == "***REDACTED***"
    assert out["items"][0]["qty"] == 2
    # 净化后不含任何 PII/secret 明文
    import json

    dumped = json.dumps(out, ensure_ascii=False)
    assert "sk-xyz" not in dumped and "Alice" not in dumped and "0900000000" not in dumped
