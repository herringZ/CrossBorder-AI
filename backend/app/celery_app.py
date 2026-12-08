"""Celery 应用：生产级可靠性与队列配置（P2.11-05）。

启动：
    # 独立 Worker（消费全部已定义队列：default/sync/reports/maintenance）
    celery -A app.celery_app.celery_app worker --loglevel=info
    # 独立 Beat（周期调度）
    celery -A app.celery_app.celery_app beat --loglevel=info --pidfile=/tmp/celerybeat.pid

可靠性设计（详见 docs/P2.11_CELERY_VALIDATION.md）：
- broker / result backend：默认复用 Redis（``settings.broker_url`` / ``settings.result_backend``）；
  broker 与 result 建议使用**不同 DB**（见 docker-compose：broker=db0, result=db1）。
- 队列路由：default / sync / reports / maintenance 四个队列；Worker 不传 ``-Q`` 时
  Celery 会消费 ``task_queues`` 中定义的全部队列（已实测）。
- 软/硬超时：``task_time_limit`` > ``task_soft_time_limit``；``visibility_timeout`` 必须
  **大于** 最长任务硬超时，否则长任务会被 broker 重复投递（本模块启动期强制校正）。
- ``acks_late=True`` + ``reject_on_worker_lost=True``：仅在任务**幂等**时开启（进程崩溃
  后消息可重投、不丢）。非幂等任务（如单份报告 regenerate，version 递增）在
  ``task_annotations`` 中显式 ``acks_late=False``，避免重复副作用（先幂等再确认策略）。
- 重试上限 / 指数退避：``task_default_max_retries`` / ``task_default_retry_delay`` 兜底；
  需要重试的任务用 ``autoretry_for`` + ``retry_backoff``/``retry_jitter`` 或
  ``compute_retry_countdown`` 计算指数退避（见 app.tasks.reliability）。
- 时间统一 ``Asia/Shanghai``（``enable_utc=True``，存储 UTC，日历按本地时区；日报/周报
  的真实"各租户本地时区"由 ``OperationReportsService`` 在服务层按 org 时区判定）。

真实运行需 Redis broker + Worker + Beat；本机无 Redis/Docker 时**真实链路 NOT VERIFIED**
（本文件仅提供可运行配置 + 脚本 + 日志方案）。
"""
from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab
from kombu import Queue

from app.core.config import get_settings

_settings = get_settings()


def _env_str(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# 可靠性参数（均可由环境变量覆盖；集中暴露便于审计与测试）
# ---------------------------------------------------------------------------
TASK_TIME_LIMIT = _env_int("CELERY_TASK_TIME_LIMIT", 600)               # 硬超时（秒）
TASK_SOFT_TIME_LIMIT = _env_int("CELERY_TASK_SOFT_TIME_LIMIT", max(1, TASK_TIME_LIMIT - 60))
# visibility_timeout 必须 > 最长任务硬超时 + 余量，否则未 ack 的长任务会被重复投递。
_visibility_floor = TASK_TIME_LIMIT + 300
VISIBILITY_TIMEOUT = _env_int("CELERY_VISIBILITY_TIMEOUT", max(3600, _visibility_floor))
WORKER_PREFETCH_MULTIPLIER = _env_int("CELERY_WORKER_PREFETCH_MULTIPLIER", 1)
WORKER_CONCURRENCY = _env_int("CELERY_WORKER_CONCURRENCY", 0)           # 0 = 由 Celery 按 CPU 决定
WORKER_MAX_TASKS_PER_CHILD = _env_int("CELERY_WORKER_MAX_TASKS_PER_CHILD", 200)
WORKER_MAX_MEMORY_PER_CHILD_KB = _env_int("CELERY_WORKER_MAX_MEMORY_PER_CHILD_KB", 200_000)
RESULT_EXPIRES_SECONDS = _env_int("CELERY_RESULT_EXPIRES", 86_400)
BROKER_CONNECT_TIMEOUT = _env_int("CELERY_BROKER_CONNECT_TIMEOUT", 4)
BROKER_SOCKET_TIMEOUT = _env_int("CELERY_BROKER_SOCKET_TIMEOUT", 120)
REDIS_MAX_CONNECTIONS = _env_int("CELERY_REDIS_MAX_CONNECTIONS", 50)
ACKS_LATE = _env_bool("CELERY_ACKS_LATE", True)
REJECT_ON_WORKER_LOST = _env_bool("CELERY_REJECT_ON_WORKER_LOST", True)
DEFAULT_MAX_RETRIES = _env_int("CELERY_DEFAULT_MAX_RETRIES", 3)
DEFAULT_RETRY_DELAY = _env_int("CELERY_DEFAULT_RETRY_DELAY", 60)
REPORT_MAX_RETRIES = _env_int("CELERY_REPORT_MAX_RETRIES", 2)
REPORT_RETRY_BACKOFF_BASE = _env_int("CELERY_REPORT_RETRY_BACKOFF_BASE", 60)
REPORT_RETRY_BACKOFF_MAX = _env_int("CELERY_REPORT_RETRY_BACKOFF_MAX", 1_800)

if TASK_SOFT_TIME_LIMIT >= TASK_TIME_LIMIT:  # 防御：软超时必须严格小于硬超时
    TASK_SOFT_TIME_LIMIT = max(1, TASK_TIME_LIMIT - 1)
if VISIBILITY_TIMEOUT <= TASK_TIME_LIMIT:  # 防御：不可因误配导致重复投递
    VISIBILITY_TIMEOUT = TASK_TIME_LIMIT + 300

# ---------------------------------------------------------------------------
# 队列与路由
# ---------------------------------------------------------------------------
DEFAULT_QUEUE = "default"
SYNC_QUEUE = "sync"
REPORTS_QUEUE = "reports"
MAINTENANCE_QUEUE = "maintenance"

TASK_QUEUES = (
    Queue(DEFAULT_QUEUE),
    Queue(SYNC_QUEUE),
    Queue(REPORTS_QUEUE),
    Queue(MAINTENANCE_QUEUE),
)

TASK_ROUTES = {
    # 同步：按 job_id 执行 / Beat 扫描到期同步（长任务，独立队列便于单独扩容）
    "app.tasks.run_catalog_sync": {"queue": SYNC_QUEUE},
    "app.tasks.run_due_syncs": {"queue": SYNC_QUEUE},
    # 报告：日报/周报扫描 + 单份生成（CPU/IO 中等）
    "app.tasks.generate_scheduled_operation_reports": {"queue": REPORTS_QUEUE},
    "app.tasks.generate_single_operation_report": {"queue": REPORTS_QUEUE},
    # 维护：PII 清理 / Token 刷新（低频、谨慎、可能需要禁用）
    "app.tasks.pii_cleanup": {"queue": MAINTENANCE_QUEUE},
    "app.tasks.token_refresh": {"queue": MAINTENANCE_QUEUE},
    # 探针/其它未知任务默认队列
    "app.tasks.ping": {"queue": DEFAULT_QUEUE},
    "app.tasks.reliability_probe": {"queue": DEFAULT_QUEUE},
}

# 任务级覆盖：**先幂等再确认**
# - generate_single_operation_report -> regenerate 每次 version 递增（非幂等），
#   进程崩溃后若重投会导致重复生成，故 acks_late=False（先 ack 再执行，至多一次）。
# - 其余任务均已具备幂等（周期唯一键 / 状态机 / 去标识化跳过），沿用全局 acks_late。
TASK_ANNOTATIONS = {
    "app.tasks.generate_single_operation_report": {
        "acks_late": False,
        "max_retries": REPORT_MAX_RETRIES,
    },
    # 探针任务：演示幂等任务的指数退避（autoretry + backoff + jitter）。
    "app.tasks.reliability_probe": {
        "autoretry_for": (Exception,),
        "retry_backoff": True,
        "retry_backoff_max": 300,
        "retry_jitter": True,
    },
}

celery_app = Celery(
    "crossborder",
    broker=_settings.broker_url,
    backend=_settings.result_backend,
)

celery_app.conf.update(
    # --- 序列化（安全：仅 JSON，禁 pickle/yaml，防反序列化执行）---
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    # --- 时间与时区（存储 UTC，调度按 Asia/Shanghai）---
    timezone="Asia/Shanghai",
    enable_utc=True,
    # --- 队列与路由 ---
    task_default_queue=DEFAULT_QUEUE,
    task_queues=TASK_QUEUES,
    task_routes=TASK_ROUTES,
    task_annotations=TASK_ANNOTATIONS,
    # --- 可靠性：晚确认 + 工作进程丢失重投（幂等前提下）---
    task_acks_late=ACKS_LATE,
    task_reject_on_worker_lost=REJECT_ON_WORKER_LOST,
    task_acks_on_failure_or_timeout=True,
    worker_prefetch_multiplier=WORKER_PREFETCH_MULTIPLIER,
    # --- 超时（软 < 硬；硬 < visibility_timeout）---
    task_time_limit=TASK_TIME_LIMIT,
    task_soft_time_limit=TASK_SOFT_TIME_LIMIT,
    # --- 重试上限 / 默认退避（任务可覆盖）---
    task_default_max_retries=DEFAULT_MAX_RETRIES,
    task_default_retry_delay=DEFAULT_RETRY_DELAY,
    # --- broker / result 传输层 ---
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "visibility_timeout": VISIBILITY_TIMEOUT,
        "socket_timeout": BROKER_SOCKET_TIMEOUT,
        "socket_connect_timeout": BROKER_CONNECT_TIMEOUT,
        "retry_on_timeout": True,
        "health_check_interval": 25,
        "max_connections": REDIS_MAX_CONNECTIONS,
    },
    result_backend_transport_options={
        "visibility_timeout": VISIBILITY_TIMEOUT,
        "retry_policy": {"max_retries": 3},
    },
    redis_max_connections=REDIS_MAX_CONNECTIONS,
    broker_connection_max_retries=_env_int("CELERY_BROKER_CONNECTION_MAX_RETRIES", 100),
    # --- 结果 / 状态可查 ---
    task_track_started=True,
    result_expires=RESULT_EXPIRES_SECONDS,
    result_extended=True,  # 结果中附带 args/kwargs/worker/queue 便于排障（不含敏感明文由日志脱敏兜底）
    # --- 事件（供监控 / Flower / 指标采集）---
    task_send_sent_event=True,
    worker_send_task_events=True,
    # --- Worker 生命周期（配合 --max-tasks-per-child 防内存泄漏）---
    worker_max_tasks_per_child=WORKER_MAX_TASKS_PER_CHILD,
    worker_max_memory_per_child=WORKER_MAX_MEMORY_PER_CHILD_KB,
    # --- 日志：不劫持根 logger，交由 core.logging / JSON 结构化日志 ---
    worker_hijack_root_logger=False,
    worker_redirect_stdouts=False,
    # --- 任务自动发现（worker 无需额外 -A imports）---
    imports=(
        "app.tasks.pii_cleanup",
        "app.tasks.token_refresh",
        "app.tasks.catalog_sync",
        "app.tasks.sync_scheduler",
        "app.tasks.operation_reports",
        "app.tasks.reliability_tasks",
    ),
)

if WORKER_CONCURRENCY and WORKER_CONCURRENCY > 0:
    celery_app.conf.worker_concurrency = WORKER_CONCURRENCY

# 定时任务（Celery Beat）。真实运行需启用 beat + worker（本机无 Redis/Worker，NOT VERIFIED）。
# expires 防止 Beat 停机后积压的历史周期任务在恢复瞬间雪崩式补跑（错过即过期）。
celery_app.conf.beat_schedule = {
    "pii-cleanup-daily": {
        "task": "app.tasks.pii_cleanup",
        "schedule": crontab(hour=3, minute=0),
        "options": {"queue": MAINTENANCE_QUEUE, "expires": 3600},
    },
    "token-refresh": {
        "task": "app.tasks.token_refresh",
        "schedule": crontab(minute="*/30"),
        "options": {"queue": MAINTENANCE_QUEUE, "expires": 1500},
    },
    "sync-scan": {
        "task": "app.tasks.run_due_syncs",
        "schedule": crontab(minute="*"),
        "options": {"queue": SYNC_QUEUE, "expires": 55},
    },
    # P2.10-08：每 15 分钟扫描各租户报告调度（服务内按各自时区判断是否到点+本周期是否已生成）。
    "operation-reports-scan": {
        "task": "app.tasks.generate_scheduled_operation_reports",
        "schedule": crontab(minute="*/15"),
        "options": {"queue": REPORTS_QUEUE, "expires": 840},
    },
    # 可靠性探针（每 5 分钟）：真实 Worker+Beat 环境下用于外部监控/演练确认调度与消费链路存活。
    # 幂等、无副作用、默认走 default 队列；可用 CELERY_PROBE_ENABLED=false 关闭。
    **(
        {
            "reliability-probe": {
                "task": "app.tasks.reliability_probe",
                "schedule": crontab(minute="*/5"),
                "options": {"queue": DEFAULT_QUEUE, "expires": 240},
            }
        }
        if _env_bool("CELERY_PROBE_ENABLED", True)
        else {}
    ),
}


@celery_app.task(name="app.tasks.ping", bind=True, max_retries=0)
def ping_task(self) -> dict:  # noqa: ANN001
    """阶段 0 最小测试任务：返回 pong 与 worker 主机的运行痕迹。

    用于验证「Celery Worker 可以执行测试任务」这一阶段 0 完成标准。
    """
    import socket

    return {
        "pong": True,
        "task_id": self.request.id,
        "hostname": socket.gethostname(),
        "pid": os.getpid(),
    }


# 注册 PII 清理 / Token 刷新 / 商品订单库存同步任务与 beat（导入即注册到 celery_app）
from app.tasks import pii_cleanup  # noqa: E402,F401
from app.tasks import token_refresh  # noqa: E402,F401
from app.tasks import catalog_sync  # noqa: E402,F401
from app.tasks import sync_scheduler  # noqa: E402,F401
from app.tasks import operation_reports  # noqa: E402,F401
from app.tasks import reliability_tasks  # noqa: E402,F401
from app.tasks.reliability_tasks import install_reliability_hooks  # noqa: E402

# 挂载横向可靠性钩子（前置/后置结构化日志、失败/重试/撤销记录）；幂等，不侵入任务逻辑。
install_reliability_hooks(celery_app)
