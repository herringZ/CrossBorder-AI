"""应用与 /health 端点测试。

单元测试通过 monkeypatch 隔离外部依赖（DB / Redis / Worker），
保证无需真实中间件即可验证路由契约与降级逻辑。
真实中间件联调见 tests/test_integration_infra.py（需显式开启）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import health as health_mod

client = TestClient(app)


def _fake(status: str, detail: str = ""):
    def _inner(*_args, **_kwargs):
        return health_mod.CheckResult(status=status, detail=detail)

    return _inner


def test_root_meta() -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["health"] == "/health"
    assert "version" in body


def test_liveness() -> None:
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_health_all_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok", "SELECT 1 成功"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("ok", "PING -> PONG"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("ok", "worker 在线: celery@x"))

    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert set(body["checks"].keys()) == {"db", "redis", "worker"}
    assert all(c["status"] == "ok" for c in body["checks"].values())


def test_health_degraded_when_db_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("down", "OperationalError"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("ok"))

    resp = client.get("/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "down"
    assert body["checks"]["db"]["status"] == "down"


def test_health_degraded_when_worker_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("down", "no worker"))

    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["checks"]["worker"]["status"] == "down"


def test_check_redis_handles_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_redis 抛异常时 check_redis 必须降级而不是抛出。"""

    def _boom():
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(health_mod, "get_redis", _boom)
    result = health_mod.check_redis()
    assert result.status == "down"
    assert "ConnectionError" in result.detail
