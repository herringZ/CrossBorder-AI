"""CI: 通过 broker 提交真实 Celery 任务并断言结果（端到端，非同步直调）。"""
from __future__ import annotations

import sys

from app.celery_app import ping_task


def main() -> None:
    async_result = ping_task.delay()
    result = async_result.get(timeout=60)
    print(f"[run_celery_task] task_id={async_result.id} result={result}")
    if not (isinstance(result, dict) and result.get("pong") is True):
        print("[run_celery_task] unexpected result", file=sys.stderr)
        sys.exit(1)
    print("[run_celery_task] OK: worker executed real async task")


if __name__ == "__main__":
    main()
