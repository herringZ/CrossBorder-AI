"""真实中间件联调测试（默认跳过）。

启用条件：设置环境变量 CB_RUN_INTEGRATION=1，且可在当前环境访问
DATABASE_URL / REDIS_URL（例如 docker compose 起来的容器网络内或本地端口映射）。

运行示例：
    # 在 docker compose 的 backend 容器内
    CB_RUN_INTEGRATION=1 pytest tests/test_integration_infra.py -v
    # 或本地已映射端口 + 指向 localhost 的 DATABASE_URL/REDIS_URL
    $env:CB_RUN_INTEGRATION="1"; pytest tests/test_integration_infra.py -v
"""
from __future__ import annotations

import os

import pytest

from app.services import health as health_mod

pytestmark = pytest.mark.skipif(
    os.getenv("CB_RUN_INTEGRATION") != "1",
    reason="需显式开启 CB_RUN_INTEGRATION=1 且具备真实 MySQL/Redis/Worker",
)


def test_db_reachable() -> None:
    result = health_mod.check_db()
    assert result.status == "ok", result.detail


def test_redis_reachable() -> None:
    result = health_mod.check_redis()
    assert result.status == "ok", result.detail


def test_worker_reachable() -> None:
    result = health_mod.check_worker()
    assert result.status == "ok", result.detail
