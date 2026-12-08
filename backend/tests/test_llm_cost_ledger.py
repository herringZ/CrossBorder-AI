"""P2.11-03 LLM 成本台账测试。

覆盖：
- micro-USD 换算、跨日/跨月 period key（本地时区）；
- 配额存储（InMemory + RedisQuotaStore/FakeRedis）预检/占用/结算/回滚 + 幂等；
- MySQL 持久化台账（SQLite）结算落库、聚合、``(org, request_id)`` 防重复计费；
- 配额超限拒绝、回滚归还额度、失败记录 cost=0；
- 70/85/95/100% 阈值告警；
- Prompt/Completion/Total 分列 与 usage_source（provider/estimated/none）区分；
- LLMClient 集成（注入 cost_ledger 后 reserve→settle；无成本台账行为不回归）。

**真实 Redis / MySQL 真跑 = NOT VERIFIED**（本机无实例）；本测试用 InMemory 配额 + SQLite。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai import cost_ledger as cl
from app.ai.client import LLMClient, detect_usage_source
from app.ai.config import LLMProviderConfig
from app.ai.errors import LLMBudgetExceededError
from app.ai.providers.mock import MockProvider
from app.ai.types import ChatCompletionRequest, ChatCompletionResponse, ChatMessage, ChatRole, LLMUsage
from app.db.base import Base
from app.ai.cost_ledger import (
    CostLedger,
    InMemoryQuotaStore,
    RedisQuotaStore,
    from_micro,
    period_keys,
    to_micro,
)
from tests._fake_redis import FakeRedis


def _engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return eng


# ---------------------------------------------------------------------------
# 基础：换算 / 周期键
# ---------------------------------------------------------------------------
def test_micro_usd_roundtrip():
    assert to_micro(0.012345) == 12345
    assert from_micro(12345) == 0.012345
    assert to_micro(0.0) == 0


def test_period_keys_timezone_and_month_boundary():
    # 2026-12-08 15:00 UTC = 2026-12-08 23:00 Asia/Shanghai
    day, month = period_keys(datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc), tz="Asia/Shanghai")
    assert (day, month) == ("2026-12-08", "2026-12")
    # 2026-12-31 16:30 UTC = 2027-01-01 00:30 Asia/Shanghai（跨月）
    day2, month2 = period_keys(datetime(2026, 12, 31, 16, 30, tzinfo=timezone.utc), tz="Asia/Shanghai")
    assert (day2, month2) == ("2027-01-01", "2027-01")
    # 同日 UTC 08:00 = 16:00 Asia/Shanghai，同一本地日
    day3, _ = period_keys(datetime(2026, 12, 8, 8, 0, tzinfo=timezone.utc), tz="Asia/Shanghai")
    assert day3 == "2026-12-08"


# ---------------------------------------------------------------------------
# 配额存储：InMemory + Redis(FakeRedis) 语义一致
# ---------------------------------------------------------------------------
def _exercise_quota_store(store):
    # 预检/占用
    r = store.reserve(1, "req1", 100_000, None, None, day_key="d1", month_key="m1")
    assert r.allowed is True
    assert store.usage(1, day_key="d1", month_key="m1") == (100_000, 100_000)
    # 重复占用幂等
    r_dup = store.reserve(1, "req1", 100_000, None, None, day_key="d1", month_key="m1")
    assert r_dup.allowed and r_dup.already_reserved
    assert store.usage(1, day_key="d1", month_key="m1") == (100_000, 100_000)
    # 结算 est -> actual
    delta = store.settle(1, "req1", 60_000, day_key="d1", month_key="m1")
    assert delta == -40_000
    assert store.usage(1, day_key="d1", month_key="m1") == (60_000, 60_000)
    # 二次结算幂等（无预留）
    assert store.settle(1, "req1", 1, day_key="d1", month_key="m1") == 0
    # 回滚
    store.reserve(1, "req2", 20_000, None, None, day_key="d1", month_key="m1")
    assert store.usage(1, day_key="d1", month_key="m1") == (80_000, 80_000)
    released = store.rollback(1, "req2", day_key="d1", month_key="m1")
    assert released == 20_000
    assert store.usage(1, day_key="d1", month_key="m1") == (60_000, 60_000)
    # 超限拒绝
    denied = store.reserve(1, "req3", 50_000, 100_000, None, day_key="d1", month_key="m1")
    assert denied.allowed is False and denied.reason == "day_limit"


def test_inmemory_quota_store_semantics():
    _exercise_quota_store(InMemoryQuotaStore())


def test_redis_quota_store_semantics():
    _exercise_quota_store(RedisQuotaStore(FakeRedis()))


# ---------------------------------------------------------------------------
# CostLedger：结算落库 + 聚合 + 防重复计费
# ---------------------------------------------------------------------------
def test_cost_ledger_settle_persists_and_dedupes():
    eng = _engine()
    with Session(eng) as s:
        led = CostLedger(s, quota_store=InMemoryQuotaStore(), day_limit_usd=5.0, month_limit_usd=100.0)
        res = led.reserve(1, "reqA", est_cost_usd=0.01)
        assert res.allowed
        entry = led.settle(
            res, actual_cost_usd=0.008, provider="deepseek", model="deepseek-chat",
            prompt_tokens=20, completion_tokens=10, total_tokens=30, usage_source="provider",
        )
        assert entry.cost_micro_usd == to_micro(0.008)
        summary = led.summary(1)
        assert summary["calls"] == 1 and summary["success_calls"] == 1
        assert summary["prompt_tokens"] == 20 and summary["completion_tokens"] == 10
        assert summary["by_usage_source"]["provider"]["calls"] == 1
        used_day, _ = led.quota.usage(1, day_key=res.day_key, month_key=res.month_key)
        assert used_day == to_micro(0.008)

        # 同 request_id 再次结算 -> 不重复计费、不重复落库
        res2 = led.reserve(1, "reqA", est_cost_usd=0.01)
        entry2 = led.settle(res2, actual_cost_usd=0.5, provider="deepseek", model="deepseek-chat")
        assert entry2.id == entry.id
        assert led.summary(1)["calls"] == 1
        used_day2, _ = led.quota.usage(1, day_key=res.day_key, month_key=res.month_key)
        assert used_day2 == to_micro(0.008)  # 配额未被二次调整
    eng.dispose()


def test_cost_ledger_quota_exceeded_rejects():
    eng = _engine()
    with Session(eng) as s:
        led = CostLedger(s, quota_store=InMemoryQuotaStore(), day_limit_usd=0.01, month_limit_usd=None)
        res = led.reserve(1, "big", est_cost_usd=1.0)
        assert res.allowed is False and res.reason == "day_limit"
        assert led.summary(1)["calls"] == 0
    eng.dispose()


def test_cost_ledger_rollback_returns_quota_and_records_error():
    eng = _engine()
    with Session(eng) as s:
        led = CostLedger(s, quota_store=InMemoryQuotaStore(), day_limit_usd=5.0, month_limit_usd=None)
        res = led.reserve(1, "reqF", est_cost_usd=0.02)
        assert res.allowed
        led.rollback(res, provider="p", model="m", error_code="timeout", latency_ms=12.0)
        used_day, _ = led.quota.usage(1, day_key=res.day_key, month_key=res.month_key)
        assert used_day == 0  # 额度已归还
        summary = led.summary(1)
        assert summary["calls"] == 1 and summary["error_calls"] == 1
        assert summary["cost_usd"] == 0.0
    eng.dispose()


def test_cost_ledger_threshold_alerts_70_85_100():
    eng = _engine()
    events: list[dict] = []
    sink = lambda event, **kw: events.append({"event": event, **kw})  # noqa: E731
    with Session(eng) as s:
        led = CostLedger(
            s, quota_store=InMemoryQuotaStore(),
            day_limit_usd=1.0, month_limit_usd=None,
            alert_thresholds=(0.70, 0.85, 0.95, 1.00), alert_sink=sink,
        )
        for rid, cost in [("a", 0.70), ("b", 0.10), ("c", 0.10), ("d", 0.10)]:
            r = led.reserve(1, rid, est_cost_usd=0.0)
            led.settle(r, actual_cost_usd=cost, provider="p", model="m")
        thresholds = sorted(
            {e["detail"]["threshold"] for e in events if e.get("event") == "llm_cost_threshold"}
        )
    eng.dispose()
    # 70% 在 0.70 触发；0.80 无新档；0.90 触发 85%；1.00 触发最高 100%
    assert 70 in thresholds
    assert 85 in thresholds
    assert 100 in thresholds


def test_usage_source_vs_provider_real_usage():
    mock_resp = ChatCompletionResponse(
        id="1", provider="mock", model="m", content="x",
        usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2), meta={"mock": True},
    )
    assert detect_usage_source(mock_resp, "mock") == "estimated"
    real_resp = ChatCompletionResponse(
        id="2", provider="deepseek", model="m", content="x",
        usage=LLMUsage(prompt_tokens=5, completion_tokens=3, total_tokens=8), meta={},
    )
    assert detect_usage_source(real_resp, "deepseek") == "provider"
    empty_resp = ChatCompletionResponse(
        id="3", provider="deepseek", model="m", content="x", usage=LLMUsage(), meta={},
    )
    assert detect_usage_source(empty_resp, "deepseek") == "none"


# ---------------------------------------------------------------------------
# LLMClient 集成
# ---------------------------------------------------------------------------
def _req(content: str = "hello") -> ChatCompletionRequest:
    return ChatCompletionRequest(messages=[ChatMessage(role=ChatRole.USER, content=content)])


def _mock_provider():
    cfg = LLMProviderConfig(
        name="mock", provider_type="mock",
        input_cost_per_1k_usd=1.0, output_cost_per_1k_usd=1.0, max_tokens=100,
    )
    return MockProvider(cfg, default_content="abcdefgh")


def test_llmclient_with_cost_ledger_settles_and_records():
    eng = _engine()
    with Session(eng) as s:
        led = CostLedger(s, quota_store=InMemoryQuotaStore(), day_limit_usd=100.0, month_limit_usd=1000.0)
        provider = _mock_provider()
        client = LLMClient(provider, cost_ledger=led, organization_id=1)
        resp = client.chat(_req("hello world"))
        assert resp.content
        summary = led.summary(1)
        assert summary["calls"] == 1 and summary["success_calls"] == 1
        assert summary["by_usage_source"]["estimated"]["calls"] == 1  # Mock 用量=估算
        assert summary["cost_usd"] > 0
        status = led.quota_status(1)
        assert status.used_day_micro > 0
    eng.dispose()


def test_llmclient_without_cost_ledger_no_persist():
    eng = _engine()
    with Session(eng) as s:
        provider = _mock_provider()
        client = LLMClient(provider, organization_id=1)
        client.chat(_req())
        # 无 cost_ledger -> 不落 MySQL 台账（沿用旧内存台账）
        led = CostLedger(s, quota_store=InMemoryQuotaStore())
        assert led.summary(1)["calls"] == 0
    eng.dispose()


def test_llmclient_quota_exceeded_blocks_call():
    eng = _engine()
    with Session(eng) as s:
        # 极小日配额 -> 预留最坏上界即超限 -> 拒绝，provider 不被调用
        led = CostLedger(s, quota_store=InMemoryQuotaStore(), day_limit_usd=1e-6, month_limit_usd=None)
        provider = _mock_provider()
        client = LLMClient(provider, cost_ledger=led, organization_id=1)
        with pytest.raises(LLMBudgetExceededError) as ei:
            client.chat(_req("x"))
        assert ei.value.code == "quota_exceeded"
        assert provider.calls == []
    eng.dispose()
