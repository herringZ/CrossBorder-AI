"""CI: 等待真实 MySQL 8 就绪（解析 DATABASE_URL）。失败非零退出。

用法：python scripts/ci/wait_mysql.py
环境：DATABASE_URL=mysql+pymysql://user:pass@host:port/db?charset=utf8mb4
"""
from __future__ import annotations

import os
import sys
import time

from sqlalchemy import create_engine, text


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        print("[wait_mysql] DATABASE_URL missing", file=sys.stderr)
        sys.exit(2)
    engine = create_engine(url)
    if engine.dialect.name != "mysql":
        print(f"[wait_mysql] DATABASE_URL must be MySQL, got {engine.dialect.name}", file=sys.stderr)
        sys.exit(2)
    deadline = time.time() + 120
    while True:
        try:
            with engine.connect() as conn:
                version = conn.execute(text("SELECT VERSION()")).scalar()
            print(f"[wait_mysql] MySQL ready: {version}")
            return
        except Exception as exc:  # noqa: BLE001
            if time.time() > deadline:
                print(f"[wait_mysql] MySQL not ready after 120s: {exc}", file=sys.stderr)
                sys.exit(1)
            print(f"[wait_mysql] waiting: {exc}")
            time.sleep(3)


if __name__ == "__main__":
    main()
