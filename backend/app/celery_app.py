"""Celery 应用与测试任务。

启动 worker：
    celery -A app.celery_app.celery_app worker --loglevel=info
"""
from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

_settings = get_settings()

celery_app = Celery(
    "crossborder",
    broker=_settings.broker_url,
    backend=_settings.result_backend,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=600,
    task_soft_time_limit=540,
    result_expires=3600,
    broker_connection_retry_on_startup=True,
)

# 定时任务（Celery Beat）。真实运行需启用 beat + worker（本机无 Redis/Worker，NOT VERIFIED）。
celery_app.conf.beat_schedule = {
    "pii-cleanup-daily": {
        "task": "app.tasks.pii_cleanup",
        "schedule": crontab(hour=3, minute=0),
    },
    "token-refresh": {
        "task": "app.tasks.token_refresh",
        "schedule": crontab(minute="*/30"),
    },
    "sync-scan": {
        "task": "app.tasks.run_due_syncs",
        "schedule": crontab(minute="*"),
    },
    # P2.10-08：每 15 分钟扫描各租户报告调度（服务内按各自时区判断是否到点+本周期是否已生成）。
    "operation-reports-scan": {
        "task": "app.tasks.generate_scheduled_operation_reports",
        "schedule": crontab(minute="*/15"),
    },
}


@celery_app.task(name="app.tasks.ping", bind=True, max_retries=0)
def ping_task(self) -> dict:  # noqa: ANN001
    """阶段 0 最小测试任务：返回 pong 与 worker 主机的运行痕迹。

    用于验证「Celery Worker 可以执行测试任务」这一阶段 0 完成标准。
    """
    import os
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
