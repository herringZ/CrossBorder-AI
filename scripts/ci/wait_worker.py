"""CI: 等待 Celery worker 上线（inspect ping 返回非空）。"""
from __future__ import annotations

import sys
import time

from app.celery_app import celery_app


def main() -> None:
    deadline = time.time() + 120
    while time.time() < deadline:
        try:
            pong = celery_app.control.inspect(timeout=3).ping()
            if pong:
                print(f"[wait_worker] workers online: {sorted(pong.keys())}")
                return
        except Exception as exc:  # noqa: BLE001
            print(f"[wait_worker] waiting: {exc}")
        time.sleep(3)
    print("[wait_worker] no worker online after 120s", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
