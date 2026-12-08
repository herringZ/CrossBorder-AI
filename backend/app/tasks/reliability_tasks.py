"""Celery 可靠性任务与信号钩子（P2.11-05）。

- ``reliability_probe``：无副作用探针任务（幂等），供真实 Worker/Beat 环境做「调度+消费链路」
  存活探针与故障演练；不读写业务库、不产生业务副作用。
- ``install_reliability_hooks``：挂载 ``task_prerun/task_postrun/task_failure/task_retry/
  task_revoked`` 信号，横向记录结构化日志与失败记录（内存 + 可选 JSONL）。
  **不侵入任何业务任务实现**（不改业务逻辑）。

注意：本模块在 celery_app.py 末尾被导入（此时 ``celery_app`` 已创建），用于注册任务与挂载信号。
"""
from __future__ import annotations

import os
import socket
import threading
import time
from typing import Any

from app.celery_app import celery_app
from app.tasks.reliability import FailureRecord, FailureRecorder, emit_task_log

# 失败记录器单例：默认仅内存；设 CELERY_FAILURE_LOG 后追加写入 JSONL（生产持久卷）。
_failure_recorder = FailureRecorder(path=os.environ.get("CELERY_FAILURE_LOG") or None)

# 记录每个 task 的开始时间，用于计算执行耗时（进程内、线程安全）。
_task_started_at: dict[str, float] = {}
_task_started_lock = threading.Lock()


def get_failure_recorder() -> FailureRecorder:
    """返回进程级失败记录器（供测试/诊断/只读查询）。"""
    return _failure_recorder


@celery_app.task(name="app.tasks.reliability_probe", bind=True, max_retries=3)
def reliability_probe(self, marker: str = "ok") -> dict:  # noqa: ANN001
    """无副作用探针：返回 worker 主机/进程痕迹。幂等，可安全重复执行。"""
    return {
        "marker": marker,
        "task_id": self.request.id,
        "hostname": socket.gethostname(),
        "pid": os.getpid(),
        "retries": int(self.request.retries or 0),
        "queue": (self.request.delivery_info or {}).get("routing_key"),
    }


def _queue_of(task: Any) -> str | None:
    try:
        return (task.request.delivery_info or {}).get("routing_key")
    except Exception:  # noqa: BLE001
        return None


def _on_task_prerun(sender: Any = None, task_id: str | None = None, task: Any = None,
                    args: Any = None, kwargs: Any = None, **_: Any) -> None:
    if task_id:
        with _task_started_lock:
            _task_started_at[task_id] = time.monotonic()
    emit_task_log(
        "task.started",
        task_name=getattr(task, "name", None),
        task_id=task_id,
        queue=_queue_of(task),
        retries=int(getattr(task.request, "retries", 0) or 0),
    )


def _on_task_postrun(sender: Any = None, task_id: str | None = None, task: Any = None,
                     state: str | None = None, **_: Any) -> None:
    duration = None
    if task_id:
        with _task_started_lock:
            started = _task_started_at.pop(task_id, None)
        if started is not None:
            duration = round(time.monotonic() - started, 3)
    emit_task_log(
        "task.finished",
        task_name=getattr(task, "name", None),
        task_id=task_id,
        queue=_queue_of(task),
        state=state,
        duration_seconds=duration,
    )


def _on_task_failure(sender: Any = None, task_id: str | None = None, exception: Any = None,
                     args: Any = None, kwargs: Any = None, **_: Any) -> None:
    name = getattr(sender, "name", None)
    record = FailureRecord(
        task_name=name or "<unknown>",
        task_id=task_id,
        state="FAILURE",
        exception_type=type(exception).__name__ if exception else None,
        exception_message=str(exception) if exception is not None else None,
        queue=_queue_of(sender),
        hostname=socket.gethostname(),
        pid=os.getpid(),
        retries=int(getattr(getattr(sender, "request", None), "retries", 0) or 0),
        args_repr=repr(args)[:1000] if args is not None else None,
        kwargs_repr=repr(kwargs)[:1000] if kwargs is not None else None,
    )
    _failure_recorder.record(record)
    emit_task_log(
        "task.failed",
        level="error",
        task_name=name,
        task_id=task_id,
        queue=_queue_of(sender),
        exception_type=record.exception_type,
        retries=record.retries,
    )


def _on_task_retry(request: Any = None, reason: Any = None, einfo: Any = None, **_: Any) -> None:
    emit_task_log(
        "task.retry",
        level="warning",
        task_name=getattr(request, "task", None),
        task_id=getattr(request, "id", None),
        retries=int(getattr(request, "retries", 0) or 0),
        reason=str(reason) if reason is not None else None,
    )


def _on_task_revoked(request: Any = None, terminated: Any = None, signum: Any = None,
                     expired: Any = None, **_: Any) -> None:
    record = FailureRecord(
        task_name=getattr(request, "task", None) or "<unknown>",
        task_id=getattr(request, "id", None),
        state="REVOKED",
        exception_type="Revoked",
        exception_message=(
            f"terminated={terminated} signum={signum} expired={expired}"
        ),
        hostname=socket.gethostname(),
        pid=os.getpid(),
        retries=int(getattr(request, "retries", 0) or 0),
    )
    _failure_recorder.record(record)
    emit_task_log(
        "task.revoked",
        level="warning",
        task_name=record.task_name,
        task_id=record.task_id,
        terminated=terminated,
        signum=signum,
        expired=expired,
    )


_SIGNAL_HANDLERS = {
    "task_prerun": _on_task_prerun,
    "task_postrun": _on_task_postrun,
    "task_failure": _on_task_failure,
    "task_retry": _on_task_retry,
    "task_revoked": _on_task_revoked,
}


def install_reliability_hooks(app: Any = None) -> bool:
    """把可靠性信号连接到 Celery app（幂等：重复调用不会重复挂载）。

    注意：Celery 的 ``task_*`` 信号 ``sender`` 是 **Task 实例**（非 app），因此这里**不按 sender
    过滤**，而是全局挂载（``dispatch_uid`` 去重）。单进程仅一个 app，跨 app 记录无副作用。

    返回 True 表示本次完成挂载，False 表示此前已挂载。
    """
    app = app or celery_app
    if getattr(app, "_reliability_hooks_installed", False):
        return False
    from celery import signals

    for name, handler in _SIGNAL_HANDLERS.items():
        getattr(signals, name).connect(
            handler, weak=False, dispatch_uid=f"p211.celery.reliability.{name}"
        )
    app._reliability_hooks_installed = True  # type: ignore[attr-defined]
    return True


__all__ = [
    "reliability_probe",
    "get_failure_recorder",
    "install_reliability_hooks",
]
