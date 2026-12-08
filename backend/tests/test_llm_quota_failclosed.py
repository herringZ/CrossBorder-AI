"""SEC-M-03：LLM 配额后端生产 fail-closed 测试（`app.ai.cost_ledger`）。

覆盖：
- ``validate_quota_backend``：生产且启用成本台账且后端非 redis -> 抛错；redis -> 通过；
  非生产允许 memory；生产但未启用成本台账 -> 不阻断。
- ``build_cost_ledger``：生产 + memory -> 抛 ``LLMQuotaBackendError``（禁止静默降级）；
  非生产 + memory -> 返回 InMemoryQuotaStore；生产 + redis 但客户端不可用 -> 抛错；
  生产 + redis 且客户端可用 -> 使用 RedisQuotaStore。

真实 Redis 真跑 = NOT VERIFIED（用 FakeRedis / monkeypatch）；生产 fail-closed 语义由单测覆盖。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
import app.redis_client as redis_client
from app.ai import cost_ledger as cl
from app.ai.cost_ledger import (
    CostLedger,
    LLMQuotaBackendError,
    RedisQuotaStore,
    InMemoryQuotaStore,
    build_cost_ledger,
    validate_quota_backend,
)
from app.core.config import Settings
from app.db.base import Base
from tests._fake_redis import FakeRedis


def _settings(**over) -> Settings:
    defaults: dict = dict(
        _env_file=None,
        app_env="production",
        llm_cost_ledger_enabled=True,
        llm_quota_backend="memory",
        redis_url="redis://redis:6379/0",
    )
    defaults.update(over)
    return Settings(**defaults)


def _patch_config(monkeypatch, settings: Settings) -> None:
    """让 cost_ledger._cfg 走测试 Settings（_cfg 每次从 app.core.config 取 get_settings）。"""
    import app.core.config as core_config

    monkeypatch.setattr(core_config, "get_settings", lambda: settings)


def _engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return eng


# --------------------------------------------------------------------------- #
# validate_quota_backend（启动期使用）
# --------------------------------------------------------------------------- #
def test_validate_quota_backend_prod_memory_raises():
    with pytest.raises(LLMQuotaBackendError):
        validate_quota_backend(_settings(app_env="production", llm_quota_backend="memory"))


def test_validate_quota_backend_prod_redis_ok():
    assert (
        validate_quota_backend(_settings(app_env="production", llm_quota_backend="redis"))
        == "redis"
    )


def test_validate_quota_backend_prod_but_disabled_ok():
    # 未启用成本台账 -> 生产不阻断（不涉及配额）
    assert (
        validate_quota_backend(
            _settings(app_env="production", llm_cost_ledger_enabled=False, llm_quota_backend="memory")
        )
        == "memory"
    )


def test_validate_quota_backend_dev_memory_ok():
    assert (
        validate_quota_backend(_settings(app_env="development", llm_quota_backend="memory"))
        == "memory"
    )


# --------------------------------------------------------------------------- #
# build_cost_ledger（请求期构建）
# --------------------------------------------------------------------------- #
def test_build_cost_ledger_prod_memory_fail_closed(monkeypatch):
    _patch_config(monkeypatch, _settings(app_env="production", llm_quota_backend="memory"))
    eng = _engine()
    with Session(eng) as s:
        with pytest.raises(LLMQuotaBackendError):
            build_cost_ledger(s)
    eng.dispose()


def test_build_cost_ledger_dev_memory_uses_inmemory(monkeypatch):
    _patch_config(monkeypatch, _settings(app_env="development", llm_quota_backend="memory"))
    eng = _engine()
    with Session(eng) as s:
        led = build_cost_ledger(s)
        assert isinstance(led, CostLedger)
        assert isinstance(led.quota, InMemoryQuotaStore)
    eng.dispose()


def test_build_cost_ledger_prod_redis_uses_redis(monkeypatch):
    _patch_config(monkeypatch, _settings(app_env="production", llm_quota_backend="redis"))
    monkeypatch.setattr(redis_client, "get_redis", lambda: FakeRedis())
    eng = _engine()
    with Session(eng) as s:
        led = build_cost_ledger(s)
        assert isinstance(led.quota, RedisQuotaStore)
    eng.dispose()


def test_build_cost_ledger_prod_redis_unavailable_fail_closed(monkeypatch):
    _patch_config(monkeypatch, _settings(app_env="production", llm_quota_backend="redis"))

    def _boom():
        raise RuntimeError("redis connect refused")

    monkeypatch.setattr(redis_client, "get_redis", _boom)
    eng = _engine()
    with Session(eng) as s:
        with pytest.raises(LLMQuotaBackendError):
            build_cost_ledger(s)
    eng.dispose()


def test_build_cost_ledger_disabled_returns_none(monkeypatch):
    _patch_config(
        monkeypatch,
        _settings(app_env="production", llm_cost_ledger_enabled=False, llm_quota_backend="memory"),
    )
    eng = _engine()
    with Session(eng) as s:
        assert build_cost_ledger(s) is None
    eng.dispose()


def test_is_production_env_helper(monkeypatch):
    _patch_config(monkeypatch, _settings(app_env="prod"))
    assert cl.is_production_env() is True
    _patch_config(monkeypatch, _settings(app_env="staging"))
    assert cl.is_production_env() is False
