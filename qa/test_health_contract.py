"""健康检查 API 契约测试（QA-OWNED）。

独立于 backend/tests 复验 /health 契约（Brief 第七节完成标准 #1/#2/#3 的可观测面）：
- /health/live 存活探针：进程存活即 200；
- /health 就绪检查：db/redis/worker 全 ok → 200；任一 down → 503；
- 单个依赖抛异常时必须降级为 down，而不是让 /health 崩溃。
外部依赖通过 monkeypatch 隔离，无需真实 MySQL/Redis/Worker。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import health as health_mod

client = TestClient(app)


def _fake(status: str, detail: str = ""):
    def _inner(*_a, **_kw):
        return health_mod.CheckResult(status=status, detail=detail)

    return _inner


def test_root_meta_contract() -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["health"] == "/health"
    assert "version" in body and "service" in body


def test_liveness_probe_200() -> None:
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_readiness_all_ok_200(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("ok"))
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert set(body["checks"]) == {"db", "redis", "worker"}


@pytest.mark.parametrize("down", ["db", "redis", "worker"])
def test_readiness_any_dependency_down_503(monkeypatch: pytest.MonkeyPatch, down: str) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("down" if down == "db" else "ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("down" if down == "redis" else "ok"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("down" if down == "worker" else "ok"))
    resp = client.get("/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "down"
    assert body["checks"][down]["status"] == "down"


def test_check_redis_degrades_on_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom():
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(health_mod, "get_redis", _boom)
    result = health_mod.check_redis()
    assert result.status == "down"
    assert "ConnectionError" in result.detail
