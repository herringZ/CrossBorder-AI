"""CI: 等待 MySQL / Redis 就绪（真实服务）。失败非零退出。"""
from __future__ import annotations

import os
import sys
import time

import redis as redis_lib
from sqlalchemy import create_engine, text


def wait(name: str, fn, timeout: int = 180) -> None:
    start = time.time()
    while time.time() - start < timeout:
        try:
            fn()
            print(f"[wait_services] {name} OK")
            return
        except Exception as exc:  # noqa: BLE001
            print(f"[wait_services] waiting {name}: {exc}")
            time.sleep(3)
    print(f"[wait_services] {name} NOT ready after {timeout}s", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    db_url = os.environ.get("DATABASE_URL", "")
    redis_url = os.environ.get("REDIS_URL", "")
    if not db_url or not redis_url:
        print("[wait_services] DATABASE_URL / REDIS_URL missing", file=sys.stderr)
        sys.exit(2)

    engine = create_engine(db_url)
    if engine.dialect.name != "mysql":
        print(f"[wait_services] DATABASE_URL must be MySQL, got {engine.dialect.name}", file=sys.stderr)
        sys.exit(2)

    def _mysql() -> None:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            version = conn.execute(text("SELECT VERSION()")).scalar()
        print(f"[wait_services] MySQL version: {version}")

    def _redis() -> None:
        redis_lib.Redis.from_url(redis_url).ping()

    wait("mysql", _mysql)
    wait("redis", _redis)


if __name__ == "__main__":
    main()
