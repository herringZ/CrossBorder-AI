"""P2.11-07 进程内指标注册表（无第三方依赖；Prometheus 文本 + JSON）。

设计目标（TASK-07 指标）：
- **零外部依赖**：本机/生产均未强制依赖 ``prometheus_client``，自行实现 Counter / Gauge /
  Histogram 三类指标与 Prometheus exposition 文本渲染（``text/plain; version=0.0.4``）。
- **线程安全**：所有读写均加锁；供多线程 ASGI / Celery 进程内并发更新。
- **旁路**：任何指标记录异常都被吞掉，绝不影响业务主流程。
- **低基数**：HTTP 路径使用**路由模板**（如 ``/stores/{store_id}``）而非真实路径，
  状态使用**状态类**（2xx/3xx/4xx/5xx）而非精确码，避免标签基数爆炸。

覆盖的指标族：
- HTTP：``http_requests_total`` / ``http_request_duration_seconds`` / ``http_requests_in_flight`` /
  ``http_responses_total``（按 status_class）。
- Redis：``dependency_up{dependency="redis"}`` + 限流命中（由 ``app.services.rate_limit`` 快照导出）。
- Celery：``celery_tasks_total`` / ``celery_task_duration_seconds`` / ``celery_task_retries_total`` /
  ``celery_tasks_in_flight`` / ``celery_long_running_tasks_total`` / ``celery_queue_length``。
- LLM：``llm_requests_total`` / ``llm_request_duration_seconds`` / ``llm_tokens_total`` /
  ``llm_cost_usd_total`` / ``llm_failures_total`` / ``llm_quota_denied_total`` / ``llm_provider_up``。
- 业务：``sync_runs_total`` / ``sync_freshness_seconds`` / ``sync_last_success_timestamp_seconds`` /
  ``backup_runs_total`` / ``backup_last_status``。

真实 Redis/Celery/MySQL 链路 = NOT VERIFIED（本机无中间件）；此模块只提供**可运行的采集与渲染**，
并以单测覆盖渲染格式与信号接线逻辑。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

COUNTER = "counter"
GAUGE = "gauge"
HISTOGRAM = "histogram"

#: 默认 histogram 桶（HTTP/LLM 延迟秒级；可显式覆盖）。
DEFAULT_BUCKETS: tuple[float, ...] = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0,
)


def _status_class(status_code: int) -> str:
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return "unknown"
    if 200 <= code < 300:
        return "2xx"
    if 300 <= code < 400:
        return "3xx"
    if 400 <= code < 500:
        return "4xx"
    if 500 <= code < 600:
        return "5xx"
    return "unknown"


class MetricsRegistry:
    """线程安全的指标注册表（Counter/Gauge/Histogram）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # name -> {"type", "help", "labelnames": tuple, "series": {labels_tuple: value},
        #          "buckets": tuple (histogram only)}
        self._families: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    @staticmethod
    def _key(labels: dict[str, Any] | None) -> tuple[tuple[str, str], ...]:
        if not labels:
            return ()
        return tuple(sorted((str(k), str(v)) for k, v in labels.items()))

    def _ensure(
        self, name: str, mtype: str, help_text: str | None, labelnames: list[str] | tuple[str, ...]
    ) -> dict[str, Any]:
        fam = self._families.get(name)
        if fam is None:
            fam = {
                "type": mtype,
                "help": (help_text or name).replace("\n", " "),
                "labelnames": tuple(labelnames),
                "series": {},
            }
            self._families[name] = fam
        return fam

    # ------------------------------------------------------------------ #
    # 写入
    # ------------------------------------------------------------------ #
    def inc(
        self,
        name: str,
        labels: dict[str, Any] | None = None,
        amount: float = 1.0,
        *,
        help: str | None = None,
        labelnames: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        try:
            labels = labels or {}
            with self._lock:
                fam = self._ensure(name, COUNTER, help, labelnames or sorted(labels))
                k = self._key(labels)
                fam["series"][k] = float(fam["series"].get(k, 0.0)) + float(amount)
        except Exception:  # noqa: BLE001 - 指标旁路
            pass

    def set_gauge(
        self,
        name: str,
        value: float,
        labels: dict[str, Any] | None = None,
        *,
        help: str | None = None,
        labelnames: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        try:
            labels = labels or {}
            with self._lock:
                fam = self._ensure(name, GAUGE, help, labelnames or sorted(labels))
                fam["series"][self._key(labels)] = float(value)
        except Exception:  # noqa: BLE001
            pass

    def add_gauge(
        self,
        name: str,
        amount: float,
        labels: dict[str, Any] | None = None,
        *,
        help: str | None = None,
        labelnames: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        try:
            labels = labels or {}
            with self._lock:
                fam = self._ensure(name, GAUGE, help, labelnames or sorted(labels))
                k = self._key(labels)
                fam["series"][k] = float(fam["series"].get(k, 0.0)) + float(amount)
        except Exception:  # noqa: BLE001
            pass

    def observe(
        self,
        name: str,
        value: float,
        labels: dict[str, Any] | None = None,
        *,
        buckets: tuple[float, ...] | None = None,
        help: str | None = None,
        labelnames: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        try:
            labels = labels or {}
            with self._lock:
                fam = self._ensure(name, HISTOGRAM, help, labelnames or sorted(labels))
                if "buckets" not in fam:
                    fam["buckets"] = tuple(sorted(buckets or DEFAULT_BUCKETS))
                key = self._key(labels)
                series = fam["series"].get(key)
                if series is None:
                    series = {
                        "counts": [0] * len(fam["buckets"]),
                        "sum": 0.0,
                        "count": 0,
                    }
                    fam["series"][key] = series
                v = float(value)
                for idx, bound in enumerate(fam["buckets"]):
                    if v <= bound:
                        series["counts"][idx] += 1
                series["sum"] += v
                series["count"] += 1
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # 读取
    # ------------------------------------------------------------------ #
    def get_labeled(self, name: str) -> list[tuple[dict[str, str], Any]]:
        with self._lock:
            fam = self._families.get(name)
            if not fam:
                return []
            return [
                ({k: v for k, v in key}, value)
                for key, value in fam["series"].items()
            ]

    def sum_where(self, name: str, **match: Any) -> float:
        """对指定指标族按标签过滤求和（counter/gauge 数值型）。"""
        total = 0.0
        for labels, value in self.get_labeled(name):
            if all(str(labels.get(k)) == str(v) for k, v in match.items()):
                if isinstance(value, (int, float)):
                    total += float(value)
        return total

    def get_value(self, name: str, **match: Any) -> float | None:
        for labels, value in self.get_labeled(name):
            if all(str(labels.get(k)) == str(v) for k, v in match.items()):
                return float(value) if isinstance(value, (int, float)) else None
        return None

    def snapshot(self) -> dict[str, Any]:
        """结构化快照（供告警规则/JSON 输出）。"""
        with self._lock:
            families: dict[str, Any] = {}
            for name, fam in self._families.items():
                if fam["type"] == HISTOGRAM:
                    series = {
                        key: {
                            "count": v["count"],
                            "sum": v["sum"],
                            "buckets": dict(
                                (str(b), c) for b, c in zip(fam["buckets"], v["counts"])
                            ),
                        }
                        for key, v in fam["series"].items()
                    }
                else:
                    series = {key: v for key, v in fam["series"].items()}
                families[name] = {
                    "type": fam["type"],
                    "help": fam["help"],
                    "labelnames": list(fam["labelnames"]),
                    "series": series,
                }
        return {
            "families": families,
            "http": {
                "total": self.sum_where("http_requests_total"),
                "server_error": self.sum_where("http_requests_total", status_class="5xx"),
                "client_error": self.sum_where("http_requests_total", status_class="4xx"),
                "success": self.sum_where("http_requests_total", status_class="2xx"),
                "in_flight": self.get_value("http_requests_in_flight") or 0.0,
            },
            "celery": {
                "tasks_success": self.sum_where("celery_tasks_total", status="success"),
                "tasks_failure": self.sum_where("celery_tasks_total", status="failure"),
                "tasks_retry": self.sum_where("celery_tasks_total", status="retry"),
                "in_flight": self.get_value("celery_tasks_in_flight") or 0.0,
            },
            "llm": {
                "total": self.sum_where("llm_requests_total"),
                "failure": self.sum_where("llm_requests_total", status="failure")
                + self.sum_where("llm_requests_total", status="error"),
                "quota_denied": self.sum_where("llm_quota_denied_total"),
                "cost_usd": self.sum_where("llm_cost_usd_total"),
            },
        }

    def reset(self) -> None:
        with self._lock:
            self._families.clear()

    # ------------------------------------------------------------------ #
    # 渲染（Prometheus 文本）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _esc(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')

    @classmethod
    def _label_str(cls, key: tuple[tuple[str, str], ...], extra: tuple[str, str] | None = None) -> str:
        parts = [f'{k}="{cls._esc(v)}"' for k, v in key]
        if extra is not None:
            parts.append(f'{extra[0]}="{cls._esc(extra[1])}"')
        return "{" + ",".join(parts) + "}" if parts else ""

    @staticmethod
    def _num(value: Any) -> str:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return "0"
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.9g}"

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            families = {name: fam for name, fam in sorted(self._families.items())}
        for name, fam in families.items():
            lines.append(f"# HELP {name} {fam['help']}")
            lines.append(f"# TYPE {name} {fam['type']}")
            if fam["type"] == HISTOGRAM:
                buckets = fam["buckets"]
                for key, series in fam["series"].items():
                    for bound, count in zip(buckets, series["counts"]):
                        label = self._label_str(key, ("le", self._num(bound)))
                        lines.append(f"{name}_bucket{label} {int(count)}")
                    inf = self._label_str(key, ("le", "+Inf"))
                    lines.append(f"{name}_bucket{inf} {int(series['count'])}")
                    lbl = self._label_str(key)
                    lines.append(f"{name}_sum{lbl} {self._num(series['sum'])}")
                    lines.append(f"{name}_count{lbl} {int(series['count'])}")
            else:
                for key, value in fam["series"].items():
                    lbl = self._label_str(key)
                    lines.append(f"{name}{lbl} {self._num(value)}")
        return "\n".join(lines) + ("\n" if lines else "")


# 进程级单例
_registry = MetricsRegistry()


def get_registry() -> MetricsRegistry:
    return _registry


def reset_metrics() -> None:
    """清空指标（测试用）。"""
    _registry.reset()


# --------------------------------------------------------------------------- #
# 便捷记录函数（供中间件 / 服务层调用）
# --------------------------------------------------------------------------- #
def record_http_request(
    method: str, path: str, status_code: int, duration_seconds: float
) -> None:
    labels = {"method": str(method).upper(), "path": str(path), "status_class": _status_class(status_code)}
    _registry.inc(
        "http_requests_total",
        labels,
        help="HTTP 请求总数（按方法/路由模板/状态类）",
        labelnames=["method", "path", "status_class"],
    )
    _registry.observe(
        "http_request_duration_seconds",
        float(duration_seconds),
        {"method": str(method).upper(), "path": str(path)},
        help="HTTP 请求耗时（秒）",
        labelnames=["method", "path"],
    )


def http_in_flight_add(amount: float) -> None:
    _registry.add_gauge(
        "http_requests_in_flight", amount, help="当前进行中的 HTTP 请求数"
    )


def set_dependency_up(dependency: str, up: bool) -> None:
    _registry.set_gauge(
        "dependency_up",
        1.0 if up else 0.0,
        {"dependency": str(dependency)},
        help="依赖可用性（1=up/0=down）",
        labelnames=["dependency"],
    )


def record_celery_task(queue: str, task: str, status: str, duration_seconds: float) -> None:
    labels = {"queue": str(queue or "default"), "task": str(task or "unknown"), "status": str(status)}
    _registry.inc(
        "celery_tasks_total",
        labels,
        help="Celery 任务执行总数（按队列/任务/状态）",
        labelnames=["queue", "task", "status"],
    )
    _registry.observe(
        "celery_task_duration_seconds",
        float(duration_seconds),
        {"queue": str(queue or "default"), "task": str(task or "unknown")},
        help="Celery 任务耗时（秒）",
        labelnames=["queue", "task"],
    )


def record_celery_retry(queue: str, task: str) -> None:
    _registry.inc(
        "celery_task_retries_total",
        {"queue": str(queue or "default"), "task": str(task or "unknown")},
        help="Celery 任务重试总次数",
        labelnames=["queue", "task"],
    )


def record_celery_long_running(queue: str, task: str) -> None:
    _registry.inc(
        "celery_long_running_tasks_total",
        {"queue": str(queue or "default"), "task": str(task or "unknown")},
        help="超过长任务阈值的 Celery 任务数",
        labelnames=["queue", "task"],
    )


def set_celery_queue_length(queue: str, length: int) -> None:
    _registry.set_gauge(
        "celery_queue_length",
        float(length),
        {"queue": str(queue or "default")},
        help="Celery 队列积压长度",
        labelnames=["queue"],
    )


def record_llm_call(
    *,
    provider: str,
    model: str,
    status: str,
    latency_ms: float = 0.0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float = 0.0,
    usage_source: str = "provider",
    error_code: str | None = None,
) -> None:
    provider = str(provider or "unknown")
    model = str(model or "unknown")
    status = "success" if str(status).lower() in ("success", "ok") else str(status or "error")
    _registry.inc(
        "llm_requests_total",
        {"provider": provider, "model": model, "status": status},
        help="LLM 调用总数（按 provider/model/状态）",
        labelnames=["provider", "model", "status"],
    )
    _registry.observe(
        "llm_request_duration_seconds",
        float(latency_ms or 0.0) / 1000.0,
        {"provider": provider, "model": model},
        help="LLM 调用耗时（秒）",
        labelnames=["provider", "model"],
    )
    _registry.inc(
        "llm_tokens_total",
        {"provider": provider, "kind": "prompt"},
        float(prompt_tokens or 0),
        help="LLM token 用量（按 provider/kind）",
        labelnames=["provider", "kind"],
    )
    _registry.inc(
        "llm_tokens_total",
        {"provider": provider, "kind": "completion"},
        float(completion_tokens or 0),
        help="LLM token 用量（按 provider/kind）",
        labelnames=["provider", "kind"],
    )
    _registry.inc(
        "llm_cost_usd_total",
        {"provider": provider},
        float(cost_usd or 0.0),
        help="LLM 累计成本（美元）",
        labelnames=["provider"],
    )
    if status != "success":
        _registry.inc(
            "llm_failures_total",
            {"provider": provider, "error_code": str(error_code or "error")},
            help="LLM 失败总数（按 provider/错误码）",
            labelnames=["provider", "error_code"],
        )
    _registry.set_gauge(
        "llm_usage_source_last",
        {"source": str(usage_source or "none")},
        1.0,
        help="最近一次 LLM 用量来源标记（info 型 gauge，恒为 1）",
        labelnames=["source"],
    )


def record_llm_quota_denied(provider: str) -> None:
    _registry.inc(
        "llm_quota_denied_total",
        {"provider": str(provider or "unknown")},
        help="LLM 因配额/预算被拒绝的次数",
        labelnames=["provider"],
    )


def set_llm_provider_up(provider: str, up: bool) -> None:
    _registry.set_gauge(
        "llm_provider_up",
        1.0 if up else 0.0,
        {"provider": str(provider or "unknown")},
        help="LLM provider 可用性（1=up/0=down）",
        labelnames=["provider"],
    )


def record_sync_run(status: str) -> None:
    _registry.inc(
        "sync_runs_total",
        {"status": str(status or "unknown")},
        help="同步任务执行总数（按状态）",
        labelnames=["status"],
    )


def set_sync_freshness(seconds: float | None, scope: str = "all") -> None:
    if seconds is None:
        return
    now = time.time()
    _registry.set_gauge(
        "sync_freshness_seconds",
        float(seconds),
        {"scope": str(scope)},
        help="距最近一次成功同步的秒数（业务数据新鲜度）",
        labelnames=["scope"],
    )
    _registry.set_gauge(
        "sync_last_success_timestamp_seconds",
        now - float(seconds),
        {"scope": str(scope)},
        help="最近一次成功同步的 Unix 时间戳",
        labelnames=["scope"],
    )


def record_backup_result(success: bool, backup_id: str | None = None) -> None:
    status = "success" if success else "failure"
    _registry.inc(
        "backup_runs_total",
        {"status": status},
        help="备份执行总数（按状态）",
        labelnames=["status"],
    )
    _registry.set_gauge(
        "backup_last_status",
        1.0 if success else 0.0,
        help="最近一次备份结果（1=成功/0=失败）",
    )


# --------------------------------------------------------------------------- #
# Celery 信号接线（进程内记录任务指标）
# --------------------------------------------------------------------------- #
_CELERY_REGISTERED = False
_TASK_START: dict[str, float] = {}
_TASK_RECORDED: set[str] = set()


def _task_meta(task: Any, sender: Any = None) -> tuple[str, str]:
    name = getattr(task, "name", None) or getattr(sender, "name", None) or "unknown"
    queue = "default"
    try:
        request = getattr(task, "request", None)
        delivery = getattr(request, "delivery_info", None) or {}
        if isinstance(delivery, dict):
            queue = delivery.get("routing_key") or delivery.get("queue") or "default"
    except Exception:  # noqa: BLE001
        queue = "default"
    return str(name), str(queue)


def _long_task_threshold() -> float:
    try:
        from app.core.config import get_settings

        return float(getattr(get_settings(), "alert_celery_long_task_seconds", 300) or 300)
    except Exception:  # noqa: BLE001
        return 300.0


def register_celery_metrics() -> bool:
    """把 Celery 任务信号接入指标（幂等）。返回是否已接线。

    在 Web 进程由 :func:`app.core.observability.install_observability` 调用；Worker 进程需在
    启动时显式调用（真实 worker 采集 = NOT VERIFIED，需 Redis/Docker 环境）。
    """
    global _CELERY_REGISTERED
    if _CELERY_REGISTERED:
        return True
    try:
        from celery import signals
    except Exception:  # noqa: BLE001 - 无 celery 环境时静默跳过
        return False

    def _on_prerun(sender=None, task_id=None, task=None, **_kwargs) -> None:  # noqa: ANN001
        try:
            if task_id:
                _TASK_START[str(task_id)] = time.monotonic()
            _registry.add_gauge("celery_tasks_in_flight", 1, help="当前执行中的 Celery 任务数")
        except Exception:  # noqa: BLE001
            pass

    def _on_postrun(sender=None, task_id=None, task=None, state=None, **_kwargs) -> None:  # noqa: ANN001
        try:
            name, queue = _task_meta(task, sender)
            tid = str(task_id) if task_id else None
            start = _TASK_START.pop(tid, None) if tid else None
            duration = (time.monotonic() - start) if start is not None else 0.0
            raw_state = str(state or "unknown").upper()
            if raw_state == "SUCCESS":
                status = "success"
            elif raw_state == "FAILURE":
                status = "failure"
            elif raw_state in ("RETRY", "REVOKED"):
                status = raw_state.lower()
            else:
                status = raw_state.lower()
            # 去重：failure 可能同时由 task_failure 触发
            if tid and tid in _TASK_RECORDED and status == "failure":
                pass
            else:
                record_celery_task(queue, name, status, duration)
                if tid:
                    _TASK_RECORDED.add(tid)
            if duration > _long_task_threshold():
                record_celery_long_running(queue, name)
            _registry.add_gauge("celery_tasks_in_flight", -1, help="当前执行中的 Celery 任务数")
        except Exception:  # noqa: BLE001
            pass

    def _on_retry(sender=None, task=None, **_kwargs) -> None:  # noqa: ANN001
        try:
            name, queue = _task_meta(task, sender)
            record_celery_retry(queue, name)
        except Exception:  # noqa: BLE001
            pass

    def _on_failure(sender=None, task_id=None, task=None, **_kwargs) -> None:  # noqa: ANN001
        try:
            tid = str(task_id) if task_id else None
            if tid and tid in _TASK_RECORDED:
                return
            name, queue = _task_meta(task, sender)
            record_celery_task(queue, name, "failure", 0.0)
            if tid:
                _TASK_RECORDED.add(tid)
        except Exception:  # noqa: BLE001
            pass

    signals.task_prerun.connect(_on_prerun, weak=False, dispatch_uid="cb_metrics_prerun")
    signals.task_postrun.connect(_on_postrun, weak=False, dispatch_uid="cb_metrics_postrun")
    signals.task_retry.connect(_on_retry, weak=False, dispatch_uid="cb_metrics_retry")
    signals.task_failure.connect(_on_failure, weak=False, dispatch_uid="cb_metrics_failure")
    _CELERY_REGISTERED = True
    return True


# --------------------------------------------------------------------------- #
# 渲染入口（含限流快照）
# --------------------------------------------------------------------------- #
def _rate_limit_lines() -> list[str]:
    """把 ``app.services.rate_limit`` 的命中快照渲染为 Prometheus 文本（懒引用，失败降级）。"""
    lines: list[str] = []
    try:
        from app.services.rate_limit import get_rate_limit_metrics

        snap = get_rate_limit_metrics().snapshot()
    except Exception:  # noqa: BLE001
        return lines
    lines.append("# HELP rate_limit_events_total 限流命中/拒绝/降级总数（按分级/作用域/结果）")
    lines.append("# TYPE rate_limit_events_total counter")
    by_tier = snap.get("by_tier", {}) or {}
    for tier, row in sorted(by_tier.items()):
        for outcome in ("allowed", "denied", "degraded"):
            val = int(row.get(outcome, 0))
            lines.append(
                f'rate_limit_events_total{{tier="{MetricsRegistry._esc(tier)}",outcome="{outcome}"}} {val}'
            )
    lines.append("# HELP rate_limit_denied_total 限流被拒绝总数")
    lines.append("# TYPE rate_limit_denied_total counter")
    lines.append(f"rate_limit_denied_total {int(snap.get('denied_total', 0))}")
    lines.append("# HELP rate_limit_allowed_total 限流放行总数")
    lines.append("# TYPE rate_limit_allowed_total counter")
    lines.append(f"rate_limit_allowed_total {int(snap.get('allowed_total', 0))}")
    lines.append("# HELP rate_limit_degraded_total 限流降级总数")
    lines.append("# TYPE rate_limit_degraded_total counter")
    lines.append(f"rate_limit_degraded_total {int(snap.get('degraded_total', 0))}")
    return lines


def prometheus_text(*, include_rate_limit: bool = True) -> str:
    body = _registry.render_prometheus()
    if include_rate_limit:
        extra = "\n".join(_rate_limit_lines())
        if extra:
            body = (body + ("\n" if body and not body.endswith("\n") else "") + extra + "\n")
    return body


def json_snapshot() -> dict[str, Any]:
    return _registry.snapshot()


__all__ = [
    "COUNTER",
    "GAUGE",
    "HISTOGRAM",
    "DEFAULT_BUCKETS",
    "MetricsRegistry",
    "get_registry",
    "reset_metrics",
    "record_http_request",
    "http_in_flight_add",
    "set_dependency_up",
    "record_celery_task",
    "record_celery_retry",
    "record_celery_long_running",
    "set_celery_queue_length",
    "register_celery_metrics",
    "record_llm_call",
    "record_llm_quota_denied",
    "set_llm_provider_up",
    "record_sync_run",
    "set_sync_freshness",
    "record_backup_result",
    "prometheus_text",
    "json_snapshot",
]
