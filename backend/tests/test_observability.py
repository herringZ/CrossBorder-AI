"""P2.11-07 可观测性测试：结构化日志 / 指标 / 健康检查端点 / 告警。

覆盖：
- 指标注册表（counter/gauge/histogram）与 Prometheus 文本渲染、JSON 快照；
- HTTP 指标中间件（路由模板/状态类/请求 id/并发归零）；
- Celery 信号接线（成功/重试）；
- LLM / 同步 / 备份指标；
- 结构化日志 JSON 字段 + secret/PII 脱敏 + contextvars；
- /health/live|ready|dependencies 与 /health 语义区分（live 恒 200，依赖不拖垮 live）；
- 告警规则全覆盖 + 渠道（recording/webhook，webhook payload 脱敏）+ 阈值不误报；
- /metrics 端点（文本/禁用 404）。

全部为进程内单测（无 Redis/MySQL/Docker）；真实链路 NOT VERIFIED（见 docs）。
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import health as health_api
from app.core import metrics as m
from app.core import structured_logging as sl
from app.core.config import get_settings
from app.core.observability import install_observability
from app.main import app as main_app
from app.services import alert_rules as ar
from app.services import health as health_mod

client = TestClient(main_app)


@pytest.fixture(autouse=True)
def _reset_metrics() -> None:
    m.reset_metrics()
    yield
    m.reset_metrics()


def _fake(status: str, detail: str = ""):
    def _inner(*_args, **_kwargs):
        return health_mod.CheckResult(status=status, detail=detail)

    return _inner


# --------------------------------------------------------------------------- #
# 指标注册表
# --------------------------------------------------------------------------- #
def test_metrics_counter_gauge_histogram_and_render() -> None:
    m.record_http_request("GET", "/x", 200, 0.02)
    m.record_http_request("GET", "/x", 500, 0.30)

    assert m.get_registry().sum_where("http_requests_total", status_class="2xx") == 1
    assert m.get_registry().sum_where("http_requests_total", status_class="5xx") == 1

    text = m.prometheus_text(include_rate_limit=False)
    assert "# TYPE http_requests_total counter" in text
    assert 'http_requests_total{method="GET",path="/x",status_class="2xx"} 1' in text
    assert "# TYPE http_request_duration_seconds histogram" in text
    assert "http_request_duration_seconds_bucket" in text
    assert "http_request_duration_seconds_count" in text

    snap = m.json_snapshot()
    assert snap["http"]["total"] == 2
    assert snap["http"]["server_error"] == 1
    assert snap["http"]["success"] == 1


def test_dependency_gauge_and_rate_limit_section() -> None:
    from app.services.rate_limit import get_rate_limit_metrics

    rlm = get_rate_limit_metrics()
    rlm.reset()
    try:
        rlm.record_allowed("api", "read")
        rlm.record_denied("api", "read")
        m.set_dependency_up("redis", False)
        text = m.prometheus_text()  # 默认含限流快照
        assert 'dependency_up{dependency="redis"} 0' in text
        assert 'rate_limit_events_total{tier="api",outcome="allowed"} 1' in text
        assert "rate_limit_allowed_total 1" in text
        assert "rate_limit_denied_total 1" in text
    finally:
        rlm.reset()


def test_llm_metrics_recording() -> None:
    m.record_llm_call(
        provider="deepseek",
        model="chat",
        status="success",
        latency_ms=120,
        prompt_tokens=10,
        completion_tokens=20,
        cost_usd=0.001,
    )
    m.record_llm_call(provider="deepseek", model="chat", status="failure", error_code="rate_limited")
    m.record_llm_quota_denied("deepseek")
    m.set_llm_provider_up("deepseek", True)

    snap = m.json_snapshot()
    assert snap["llm"]["total"] == 2
    assert snap["llm"]["failure"] == 1
    assert snap["llm"]["quota_denied"] == 1

    text = m.prometheus_text(include_rate_limit=False)
    assert 'llm_requests_total{model="chat",provider="deepseek",status="success"} 1' in text
    assert 'llm_cost_usd_total{provider="deepseek"} 0.001' in text
    assert 'llm_provider_up{provider="deepseek"} 1' in text


def test_sync_and_backup_metrics() -> None:
    m.record_sync_run("failed")
    m.set_sync_freshness(120.0)
    m.record_backup_result(False)
    text = m.prometheus_text(include_rate_limit=False)
    assert 'sync_runs_total{status="failed"} 1' in text
    assert 'sync_freshness_seconds{scope="all"} 120' in text
    assert "backup_last_status 0" in text


# --------------------------------------------------------------------------- #
# Celery 信号
# --------------------------------------------------------------------------- #
def _fake_task(name: str, queue: str):
    task = SimpleNamespace()
    task.name = name
    task.request = SimpleNamespace(delivery_info={"routing_key": queue})
    return task


def test_celery_signal_metrics_success_and_retry() -> None:
    from celery import signals

    m.register_celery_metrics()
    task = _fake_task("app.tasks.demo", "sync")

    signals.task_prerun.send(sender=object, task_id="tid-success", task=task)
    signals.task_postrun.send(sender=object, task_id="tid-success", task=task, state="SUCCESS")

    assert m.get_registry().sum_where("celery_tasks_total", status="success") == 1
    assert any(
        labels.get("task") == "app.tasks.demo"
        for labels, _ in m.get_registry().get_labeled("celery_task_duration_seconds")
    )

    signals.task_retry.send(sender=object, task=task)
    assert m.get_registry().sum_where("celery_task_retries_total", task="app.tasks.demo") == 1

    # 并发量归零（prerun +1 / postrun -1）
    assert (m.get_registry().get_value("celery_tasks_in_flight") or 0.0) == 0.0


def test_celery_signal_metrics_failure() -> None:
    from celery import signals

    m.register_celery_metrics()
    task = _fake_task("app.tasks.fail", "default")
    signals.task_failure.send(sender=object, task_id="tid-fail", task=task)
    assert m.get_registry().sum_where("celery_tasks_total", status="failure", task="app.tasks.fail") == 1


# --------------------------------------------------------------------------- #
# 结构化日志
# --------------------------------------------------------------------------- #
def _json_capture_logger():
    logger = logging.getLogger("tests.structured.obs")
    logger.handlers.clear()
    logger.propagate = False
    logger.setLevel(logging.INFO)
    records: list[str] = []

    class _H(logging.Handler):
        def emit(self, record):  # noqa: ANN001
            records.append(self.format(record))

    handler = _H()
    handler.setFormatter(sl.JsonLogFormatter(service="svc", version="1"))
    handler.addFilter(sl.StructuredContextFilter())
    logger.addHandler(handler)
    return logger, records


def test_structured_logging_json_fields_and_redaction() -> None:
    logger, records = _json_capture_logger()
    token = sl.bind_request_context(request_id="rid-1", trace_id="tr-1", org_id=7, user_id=9)
    try:
        sl.log_event(
            "llm.call",
            logger=logger,
            provider="deepseek",
            model="deepseek-chat",
            api_key="sk-SUPERSECRET-XYZ",
            buyer_phone="0900000000",
            count=3,
        )
    finally:
        sl.reset_log_context(token)
        logger.handlers.clear()

    assert records
    blob = records[0]
    payload = json.loads(blob)
    assert payload["event"] == "llm.call"
    assert payload["service"] == "svc"
    assert payload["request_id"] == "rid-1" and payload["trace_id"] == "tr-1"
    assert payload["org_id"] == 7 and payload["user_id"] == 9
    assert payload["provider"] == "deepseek" and payload["model"] == "deepseek-chat"
    assert payload["api_key"] == "***REDACTED***"
    assert payload["buyer_phone"] == "***REDACTED***"
    assert payload["count"] == 3
    # secret / PII 明文绝不出现
    assert "sk-SUPERSECRET-XYZ" not in blob
    assert "0900000000" not in blob


def test_structured_context_cleared_after_reset() -> None:
    token = sl.bind_task_context(task_id="task-42", operation="sync")
    try:
        assert sl.get_log_context()["task_id"] == "task-42"
        assert sl.get_log_context()["operation"] == "sync"
    finally:
        sl.reset_log_context(token)
    assert sl.get_log_context() == {}


# --------------------------------------------------------------------------- #
# 健康检查端点
# --------------------------------------------------------------------------- #
def test_health_live_ignores_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    # 所有依赖都不可用
    monkeypatch.setattr(health_mod, "check_db", _fake("down", "db down"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("down", "redis down"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("down", "no worker"))
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_health_ready_gates_on_critical_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("down", "redis down"))
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "down"
    assert set(body["checks"].keys()) == {"db", "redis"}

    monkeypatch.setattr(health_mod, "check_redis", _fake("ok"))
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_health_dependencies_reports_all_and_503_when_critical_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("down"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_beat", _fake("unknown"))
    monkeypatch.setattr(health_mod, "check_llm_provider", _fake("ok"))

    resp = client.get("/health/dependencies")
    assert resp.status_code == 503  # redis 是关键依赖且 down
    body = resp.json()
    assert set(body["checks"].keys()) == {"db", "redis", "worker", "beat", "llm_provider"}
    assert body["checks"]["redis"]["status"] == "down"
    assert "role" in body["checks"]["db"]
    assert body["critical"] == ["db", "redis"]


def test_health_dependencies_degraded_when_non_critical_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("down", "no worker"))
    monkeypatch.setattr(health_mod, "check_beat", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_llm_provider", _fake("ok"))
    resp = client.get("/health/dependencies")
    assert resp.status_code == 200  # 关键依赖 ok，非关键 down → degraded 仍可返回诊断
    assert resp.json()["status"] == "degraded"


def test_health_backward_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_mod, "check_db", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_redis", _fake("ok"))
    monkeypatch.setattr(health_mod, "check_worker", _fake("down", "no worker"))
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["checks"]["worker"]["status"] == "down"


# --------------------------------------------------------------------------- #
# /metrics 端点
# --------------------------------------------------------------------------- #
def test_metrics_endpoint_text() -> None:
    m.record_http_request("GET", "/x", 200, 0.01)
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in resp.text


def test_metrics_endpoint_disabled_returns_404(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        health_api,
        "get_settings",
        lambda: SimpleNamespace(
            metrics_enabled=False, app_name="x", app_version="1", app_env="test"
        ),
    )
    resp = client.get("/metrics")
    assert resp.status_code == 404


# --------------------------------------------------------------------------- #
# HTTP 指标中间件
# --------------------------------------------------------------------------- #
def test_observability_middleware_records_http_and_request_id() -> None:
    app2 = FastAPI()
    install_observability(app2)

    @app2.get("/ping")
    def ping() -> dict:
        return {"ok": True}

    c = TestClient(app2)
    resp = c.get("/ping", headers={"x-request-id": "rid-42"})
    assert resp.status_code == 200
    assert resp.headers.get("x-request-id") == "rid-42"
    assert m.get_registry().sum_where("http_requests_total", path="/ping", status_class="2xx") == 1
    assert (m.get_registry().get_value("http_requests_in_flight") or 0.0) == 0.0


# --------------------------------------------------------------------------- #
# 告警规则
# --------------------------------------------------------------------------- #
def test_alert_rules_all_categories() -> None:
    signals = {
        "http": {"total": 100, "server_error": 10, "client_error": 5},
        "dependencies": {
            "db": "down",
            "redis": "down",
            "worker": "down",
            "beat": "down",
            "llm_provider": "down",
        },
        "celery": {"queue_lengths": {"sync": 500}},
        "sync": {"failure_count": 3, "last_success_age_seconds": 999999},
        "llm": {"total": 20, "failure": 10, "quota_denied": 2},
        "backup": {"last_status": "failed", "backup_id": "b1"},
    }
    alerts = ar.evaluate_alerts(signals)
    events = {a.event for a in alerts}
    expected = {
        "http_5xx_rate_high",
        "redis_down",
        "mysql_down",
        "celery_worker_missing",
        "beat_missing",
        "llm_provider_down",
        "celery_queue_backlog",
        "sync_failure",
        "sync_stale",
        "llm_failure_rate_high",
        "llm_quota_exceeded",
        "backup_failure",
    }
    assert expected <= events
    sev = {a.event: a.severity for a in alerts}
    assert sev["redis_down"] == "critical"
    assert sev["mysql_down"] == "critical"
    assert sev["backup_failure"] == "critical"
    assert sev["http_5xx_rate_high"] == "error"


def test_alert_rules_clean_signals_no_alerts() -> None:
    signals = {
        "http": {"total": 100, "server_error": 0},
        "dependencies": {
            "db": "ok",
            "redis": "ok",
            "worker": "ok",
            "beat": "ok",
            "llm_provider": "ok",
        },
        "celery": {"queue_lengths": {"default": 0}},
        "sync": {"failure_count": 0, "last_success_age_seconds": 10},
        "llm": {"total": 10, "failure": 0, "quota_denied": 0},
        "backup": {"last_status": "ok"},
    }
    assert ar.evaluate_alerts(signals) == []


def test_alert_rules_min_samples_respected() -> None:
    # 样本数不足（total < min_requests）时即使比例高也不告警
    signals = {
        "http": {"total": 3, "server_error": 3},
        "llm": {"total": 2, "failure": 2, "quota_denied": 0},
    }
    events = {a.event for a in ar.evaluate_alerts(signals)}
    assert "http_5xx_rate_high" not in events
    assert "llm_failure_rate_high" not in events


def test_alert_dispatcher_channels_and_payload_redaction() -> None:
    recorded = ar.RecordingAlertChannel()
    captured: dict = {}

    def _sender(url: str, payload: dict) -> bool:
        captured["url"] = url
        captured["payload"] = payload
        return True

    webhook = ar.WebhookAlertChannel("http://example.invalid/hook", sender=_sender)
    dispatcher = ar.AlertDispatcher([recorded, webhook])
    alert = ar.Alert(
        "redis_down",
        "critical",
        "Redis down",
        detail={"api_key": "sk-LEAK", "secret": "topsecret", "provider": "redis"},
        organization_id=5,
    )
    result = dispatcher.dispatch(alert)
    assert result["recording"] is True
    assert result["webhook"] is True
    assert recorded.alerts[0].event == "redis_down"
    dumped = json.dumps(captured["payload"])
    assert "sk-LEAK" not in dumped
    assert "topsecret" not in dumped
    assert captured["payload"]["detail"]["api_key"] == "***REDACTED***"
    assert captured["payload"]["detail"]["provider"] == "redis"


def test_build_channels_from_settings() -> None:
    settings = SimpleNamespace(
        alert_channels="log,webhook",
        alert_webhook_url="http://example.invalid/hook",
        alert_webhook_timeout_seconds=1.0,
    )
    channels = ar.build_channels(settings)
    assert {c.name for c in channels} == {"log", "webhook"}

    none_settings = SimpleNamespace(alert_channels="none")
    assert ar.build_channels(none_settings) == []


def test_collect_signals_from_metrics() -> None:
    m.record_http_request("GET", "/y", 500, 0.1)
    m.set_celery_queue_length("sync", 42)
    signals = ar.collect_signals(dependencies={"db": "ok"})
    assert signals["http"]["total"] == 1
    assert signals["http"]["server_error"] == 1
    assert signals["celery"]["queue_lengths"]["sync"] == 42
    assert signals["dependencies"] == {"db": "ok"}


def test_observability_settings_present() -> None:
    settings = get_settings()
    for name in (
        "log_format",
        "metrics_enabled",
        "alert_channels",
        "alert_http_5xx_rate_threshold",
        "alert_celery_queue_backlog_threshold",
        "alert_worker_missing_enabled",
        "alert_beat_missing_seconds",
        "alert_sync_staleness_seconds",
        "alert_llm_failure_rate_threshold",
        "alert_llm_quota_denied_threshold",
        "alert_backup_failure_enabled",
    ):
        assert hasattr(settings, name), f"missing observability setting: {name}"
