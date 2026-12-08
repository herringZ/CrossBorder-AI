"""P2.11-07 告警规则、可配置渠道与分发（secret-safe，非阻断）。

覆盖告警类别（对应任务清单）：
- HTTP 5xx 比例过高；
- Redis 不可用 / MySQL 不可用；
- Celery 队列积压；
- Worker 心跳缺失 / Beat 心跳缺失；
- 同步失败 / 同步数据陈旧；
- LLM 失败率过高 / LLM 配额（额度）拒绝；
- 备份失败。

渠道可配（``ALERT_CHANNELS``，逗号分隔）：
- ``log``：落地结构化 ``security.alert`` 日志（经 ``app.core.alerting.emit_alert`` 二次脱敏）；
- ``webhook``：POST JSON 到 ``ALERT_WEBHOOK_URL``（值经 ``sanitize_detail`` 脱敏；可注入 sender 便于测试）；
- ``none``：不发送（仅用于测试/关闭）。

设计：告警是观测手段，**绝不阻断业务**；任何渠道异常都被捕获。规则纯函数、阈值全部来自
``Settings``（缺省安全默认），便于审计与按环境调整。真实 Webhook 送达 = 需真实网络（本机不验证）。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from app.core.alerting import emit_alert, sanitize_detail

logger = logging.getLogger(__name__)

_SENTINEL = object()


def _get_setting(settings: Any, name: str, default: Any) -> Any:
    """从 settings（或环境/默认）读取阈值（健壮兜底）。"""
    if settings is not None:
        value = getattr(settings, name, _SENTINEL)
        if value is not _SENTINEL and value is not None:
            return value
    try:
        from app.core.config import get_settings

        value = getattr(get_settings(), name, _SENTINEL)
        if value is not _SENTINEL and value is not None:
            return value
    except Exception:  # noqa: BLE001
        pass
    return default


@dataclass(frozen=True)
class Alert:
    """一条结构化告警（仅含安全字段；绝不含 secret/PII/正文）。"""

    event: str
    severity: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)
    organization_id: int | None = None
    source: str = "observability"
    timestamp: str = field(default_factory=lambda: datetime.now(tz=timezone.utc).isoformat())

    def as_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "severity": self.severity,
            "message": self.message,
            "detail": sanitize_detail(self.detail),
            "organization_id": self.organization_id,
            "source": self.source,
            "timestamp": self.timestamp,
        }


class AlertChannel(Protocol):
    name: str

    def send(self, alert: Alert) -> bool: ...


class LogAlertChannel:
    """落地结构化 ``security.alert`` 日志（可被日志采集/告警规则匹配）。"""

    name = "log"

    def send(self, alert: Alert) -> bool:
        emit_alert(
            alert.event,
            severity=alert.severity,
            organization_id=alert.organization_id,
            detail={**sanitize_detail(alert.detail), "message": alert.message, "source": alert.source},
        )
        return True


class RecordingAlertChannel:
    """内存记录通道（测试用）。"""

    name = "recording"

    def __init__(self) -> None:
        self.alerts: list[Alert] = []

    def send(self, alert: Alert) -> bool:
        self.alerts.append(alert)
        return True


class WebhookAlertChannel:
    """POST JSON 到 Webhook（默认使用 urllib；可注入 sender 便于离线测试）。"""

    name = "webhook"

    def __init__(self, url: str, *, timeout: float = 2.0, sender=None) -> None:  # noqa: ANN001
        self.url = url
        self.timeout = timeout
        self._sender = sender

    def send(self, alert: Alert) -> bool:
        payload = alert.as_dict()
        if self._sender is not None:
            return bool(self._sender(self.url, payload))
        import urllib.request

        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
            return 200 <= int(getattr(response, "status", 0)) < 300


class AlertDispatcher:
    """把告警分发到多个渠道（每个渠道异常独立捕获，互不影响）。"""

    def __init__(self, channels: list[AlertChannel] | None = None) -> None:
        self.channels: list[AlertChannel] = list(channels or [])
        self.history: list[tuple[Alert, dict[str, bool]]] = []

    def dispatch(self, alert: Alert) -> dict[str, bool]:
        results: dict[str, bool] = {}
        for channel in self.channels:
            try:
                results[channel.name] = bool(channel.send(alert))
            except Exception:  # noqa: BLE001 - 任一渠道失败不影响其它渠道/业务
                results[channel.name] = False
        self.history.append((alert, results))
        return results

    def dispatch_all(self, alerts: list[Alert]) -> int:
        for alert in alerts:
            self.dispatch(alert)
        return len(alerts)


def build_channels(settings: Any = None) -> list[AlertChannel]:
    """按 ``ALERT_CHANNELS`` 构建渠道列表。"""
    raw = str(_get_setting(settings, "alert_channels", "log") or "log")
    names = {x.strip().lower() for x in raw.replace(";", ",").split(",") if x.strip()}
    channels: list[AlertChannel] = []
    if "none" in names:
        return channels
    if "log" in names or not names:
        channels.append(LogAlertChannel())
    if "webhook" in names:
        url = _get_setting(settings, "alert_webhook_url", None)
        if url:
            timeout = float(_get_setting(settings, "alert_webhook_timeout_seconds", 2.0) or 2.0)
            channels.append(WebhookAlertChannel(str(url), timeout=timeout))
        else:
            logger.warning("alert channel 'webhook' selected but ALERT_WEBHOOK_URL is empty; skipped")
    return channels


def build_dispatcher(settings: Any = None) -> AlertDispatcher:
    return AlertDispatcher(build_channels(settings))


# --------------------------------------------------------------------------- #
# 规则评估（纯函数）
# --------------------------------------------------------------------------- #
def evaluate_alerts(signals: dict[str, Any], settings: Any = None) -> list[Alert]:
    """根据采集信号评估所有告警规则，返回命中的告警列表。

    ``signals`` 结构（缺省视为空）::

        {
          "http":  {"total": int, "server_error": int, "client_error": int},
          "dependencies": {"db": "ok|down|unknown", "redis": ..., "worker": ...,
                            "beat": ..., "llm_provider": ...},
          "celery": {"queue_lengths": {"default": int, ...}},
          "sync":  {"failure_count": int, "last_success_age_seconds": float|None},
          "llm":   {"total": int, "failure": int, "quota_denied": int},
          "backup": {"last_status": "ok|failed|None"},
        }
    """
    alerts: list[Alert] = []
    signals = signals or {}

    # --- HTTP 5xx 比例 ---
    http = signals.get("http") or {}
    total = int(http.get("total", 0) or 0)
    server_error = int(http.get("server_error", 0) or 0)
    min_req = int(_get_setting(settings, "alert_http_5xx_rate_min_requests", 20) or 0)
    rate_thr = float(_get_setting(settings, "alert_http_5xx_rate_threshold", 0.05) or 0.05)
    if total >= max(1, min_req) and total > 0:
        rate = server_error / total
        if rate >= rate_thr:
            alerts.append(
                Alert(
                    event="http_5xx_rate_high",
                    severity="error",
                    message=f"HTTP 5xx 比例过高：{rate:.2%}（{server_error}/{total}）",
                    detail={"5xx": server_error, "total": total, "rate": round(rate, 4),
                            "threshold": rate_thr},
                )
            )

    # --- 依赖不可用 ---
    deps = signals.get("dependencies") or {}
    if deps.get("redis") == "down":
        alerts.append(Alert("redis_down", "critical", "Redis 不可用（限流/锁/配额/缓存受影响）"))
    if deps.get("db") == "down":
        alerts.append(Alert("mysql_down", "critical", "MySQL 不可用（业务读写受影响）"))
    if bool(_get_setting(settings, "alert_worker_missing_enabled", True)) and deps.get("worker") == "down":
        alerts.append(Alert("celery_worker_missing", "error", "未发现活跃 Celery Worker（后台任务无法消费）"))
    if deps.get("beat") == "down":
        alerts.append(Alert("beat_missing", "error", "Celery Beat 心跳缺失（周期调度可能停摆）"))
    if deps.get("llm_provider") == "down":
        alerts.append(Alert("llm_provider_down", "warning", "LLM Provider 不可用（AI 功能降级）"))

    # --- Celery 队列积压 ---
    celery = signals.get("celery") or {}
    backlog_thr = int(_get_setting(settings, "alert_celery_queue_backlog_threshold", 100) or 100)
    for queue, length in (celery.get("queue_lengths") or {}).items():
        try:
            value = int(length)
        except (TypeError, ValueError):
            continue
        if value >= backlog_thr:
            alerts.append(
                Alert(
                    event="celery_queue_backlog",
                    severity="warning",
                    message=f"Celery 队列积压：{queue}={value}（阈值 {backlog_thr}）",
                    detail={"queue": str(queue), "length": value, "threshold": backlog_thr},
                )
            )

    # --- 同步失败 / 陈旧 ---
    sync = signals.get("sync") or {}
    sync_fail_thr = int(_get_setting(settings, "alert_sync_failure_threshold", 1) or 1)
    failure_count = int(sync.get("failure_count", 0) or 0)
    if sync_fail_thr > 0 and failure_count >= sync_fail_thr:
        alerts.append(
            Alert(
                event="sync_failure",
                severity="warning",
                message=f"同步任务失败数达到阈值：{failure_count}（阈值 {sync_fail_thr}）",
                detail={"failure_count": failure_count, "threshold": sync_fail_thr},
            )
        )
    age = sync.get("last_success_age_seconds")
    stale_thr = int(_get_setting(settings, "alert_sync_staleness_seconds", 21600) or 21600)
    if age is not None:
        try:
            age_value = float(age)
        except (TypeError, ValueError):
            age_value = 0.0
        if age_value >= stale_thr:
            alerts.append(
                Alert(
                    event="sync_stale",
                    severity="warning",
                    message=f"同步数据陈旧：距上次成功 {int(age_value)}s（阈值 {stale_thr}s）",
                    detail={"age_seconds": int(age_value), "threshold": stale_thr},
                )
            )

    # --- LLM 失败率 / 配额拒绝 ---
    llm = signals.get("llm") or {}
    llm_total = int(llm.get("total", 0) or 0)
    llm_fail = int(llm.get("failure", 0) or 0)
    llm_min = int(_get_setting(settings, "alert_llm_failure_min_requests", 5) or 0)
    llm_thr = float(_get_setting(settings, "alert_llm_failure_rate_threshold", 0.2) or 0.2)
    if llm_total >= max(1, llm_min) and llm_total > 0:
        rate = llm_fail / llm_total
        if rate >= llm_thr:
            alerts.append(
                Alert(
                    event="llm_failure_rate_high",
                    severity="warning",
                    message=f"LLM 失败率过高：{rate:.2%}（{llm_fail}/{llm_total}）",
                    detail={"failure": llm_fail, "total": llm_total, "rate": round(rate, 4),
                            "threshold": llm_thr},
                )
            )
    quota_thr = int(_get_setting(settings, "alert_llm_quota_denied_threshold", 1) or 1)
    quota_denied = int(llm.get("quota_denied", 0) or 0)
    if quota_thr > 0 and quota_denied >= quota_thr:
        alerts.append(
            Alert(
                event="llm_quota_exceeded",
                severity="warning",
                message=f"LLM 配额/预算拒绝次数达到阈值：{quota_denied}（阈值 {quota_thr}）",
                detail={"quota_denied": quota_denied, "threshold": quota_thr},
            )
        )

    # --- 备份失败 ---
    backup = signals.get("backup") or {}
    if bool(_get_setting(settings, "alert_backup_failure_enabled", True)) and backup.get("last_status") == "failed":
        alerts.append(
            Alert(
                event="backup_failure",
                severity="critical",
                message="最近一次数据库备份失败",
                detail={"backup_id": backup.get("backup_id")},
            )
        )

    return alerts


# --------------------------------------------------------------------------- #
# 采集 + 执行
# --------------------------------------------------------------------------- #
def _dependency_states() -> dict[str, str]:
    """运行依赖检查得到 {dep: status}（best-effort；异常降级为 unknown）。"""
    states: dict[str, str] = {}
    try:
        from app.services import health as health_mod

        report = health_mod.run_dependency_checks()
        states = {name: c.status for name, c in report.checks.items()}
    except Exception:  # noqa: BLE001
        pass
    return states


def collect_signals(
    *,
    dependencies: dict[str, str] | None = None,
    sync: dict[str, Any] | None = None,
    backup: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从指标注册表 + 依赖检查组装告警信号。"""
    try:
        from app.core import metrics as metrics_mod

        snap = metrics_mod.json_snapshot()
        queue_lengths = {
            labels.get("queue"): value
            for labels, value in metrics_mod.get_registry().get_labeled("celery_queue_length")
            if isinstance(value, (int, float))
        }
    except Exception:  # noqa: BLE001
        snap = {"http": {}, "llm": {}, "celery": {}}
        queue_lengths = {}
    return {
        "http": snap.get("http", {}),
        "dependencies": dependencies if dependencies is not None else _dependency_states(),
        "celery": {"queue_lengths": queue_lengths},
        "sync": sync or {},
        "llm": snap.get("llm", {}),
        "backup": backup or {},
    }


def run_alert_cycle(
    signals: dict[str, Any] | None = None,
    *,
    dispatcher: AlertDispatcher | None = None,
    settings: Any = None,
) -> list[Alert]:
    """评估并分发告警；返回命中的告警列表（供外部监控/巡检周期调用）。"""
    resolved = signals if signals is not None else collect_signals()
    alerts = evaluate_alerts(resolved, settings=settings)
    disp = dispatcher or build_dispatcher(settings=settings)
    disp.dispatch_all(alerts)
    return alerts


__all__ = [
    "Alert",
    "AlertChannel",
    "LogAlertChannel",
    "RecordingAlertChannel",
    "WebhookAlertChannel",
    "AlertDispatcher",
    "build_channels",
    "build_dispatcher",
    "evaluate_alerts",
    "collect_signals",
    "run_alert_cycle",
]
