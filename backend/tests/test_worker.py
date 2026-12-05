"""Celery 测试任务单元测试（同步直调，无需 broker）。"""
from __future__ import annotations

from app.celery_app import ping_task


def test_ping_task_returns_pong() -> None:
    result = ping_task.apply().get()
    assert result["pong"] is True
    assert "hostname" in result
    assert "pid" in result


def test_celery_config_wired() -> None:
    from app.celery_app import celery_app

    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.timezone == "Asia/Shanghai"
    # 关键任务已注册
    assert "app.tasks.ping" in celery_app.tasks
