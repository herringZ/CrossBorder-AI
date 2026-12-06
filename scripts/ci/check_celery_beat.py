"""CI: 验证 Celery Beat 调度器配置与启动。

- 断言 beat_schedule 含 `pii-cleanup-daily`（task=app.tasks.pii_cleanup，crontab 03:00）；
- 可选 `--log`：断言 beat 进程已启动（日志含 `beat: Starting`）。
"""
from __future__ import annotations

import argparse
import pathlib
import sys

from celery.schedules import crontab

from app.celery_app import celery_app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default=None, help="celery beat log file to assert startup")
    args = parser.parse_args()

    entry = celery_app.conf.beat_schedule.get("pii-cleanup-daily")
    if not entry:
        sys.exit("[check_celery_beat] missing beat_schedule entry 'pii-cleanup-daily'")
    if entry.get("task") != "app.tasks.pii_cleanup":
        sys.exit(f"[check_celery_beat] unexpected task: {entry.get('task')!r}")

    sched = entry.get("schedule")
    if not isinstance(sched, crontab):
        sys.exit(f"[check_celery_beat] schedule is not crontab: {type(sched)!r}")
    if 3 not in sched.hour or 0 not in sched.minute:
        sys.exit("[check_celery_beat] unexpected crontab time (expect 03:00)")
    print("[check_celery_beat] schedule OK: pii-cleanup-daily @ 03:00 (task app.tasks.pii_cleanup)")

    if args.log:
        log_path = pathlib.Path(args.log)
        if not log_path.exists():
            sys.exit(f"[check_celery_beat] log not found: {log_path}")
        text = log_path.read_text(encoding="utf-8", errors="ignore").lower()
        if "beat: starting" not in text:
            print(text)
            sys.exit("[check_celery_beat] FAIL: beat start marker not found in log")
        print("[check_celery_beat] OK: beat process started (log marker found)")


if __name__ == "__main__":
    main()
