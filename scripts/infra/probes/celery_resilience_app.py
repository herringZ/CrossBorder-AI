"""P2.8-05 Celery 韧性探针 app：并发（多 worker）/重启/断连恢复。

任务：
  resilience.echo  —— 睡眠 0.4s 返回 pid/hostname/task_id（拉长处理时间以便多 worker 分摊）。
  resilience.ping  —— 立即返回 pong + pid/hostname。

broker/backend 取 CELERY_BROKER_URL / CELERY_RESULT_BACKEND 环境变量。
短超时 + 不重试发布，便于“断连即报错”的 fail-fast 断言。
"""
from __future__ import annotations

import os
import socket
import time

from celery import Celery

broker = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6380/0")
backend = os.environ.get("CELERY_RESULT_BACKEND", broker)

app = Celery("resilience_probe", broker=broker, backend=backend)
app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    broker_connection_retry_on_startup=False,
    task_publish_retry=False,
    broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 2},
)


@app.task(name="resilience.echo", bind=True)
def echo(self) -> dict:  # noqa: ANN001
    time.sleep(0.4)
    return {"ok": True, "pid": os.getpid(), "hostname": socket.gethostname(), "task_id": self.request.id}


@app.task(name="resilience.ping")
def ping() -> dict:
    return {"pong": True, "pid": os.getpid(), "hostname": socket.gethostname()}
