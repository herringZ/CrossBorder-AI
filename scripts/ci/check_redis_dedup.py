"""CI: 模拟多实例 Redis 对同一 OAuth authorization code 的去重（SET NX）。

两个独立 Redis 连接模拟多实例并发消费同一 code：仅第一个应成功占用，第二个必须失败。
"""
from __future__ import annotations

import os
import sys
import uuid

import redis as redis_lib


def main() -> None:
    url = os.environ.get("REDIS_URL", "")
    if not url:
        sys.exit("[check_redis_dedup] REDIS_URL missing")

    key = f"oauth:code:ci:{uuid.uuid4().hex}"
    c1 = redis_lib.Redis.from_url(url)
    c2 = redis_lib.Redis.from_url(url)  # 另一“实例”连接
    try:
        first = c1.set(key, "1", nx=True, ex=120)
        second = c2.set(key, "1", nx=True, ex=120)
        print(f"[check_redis_dedup] first={first!r} second={second!r}")
        if not first:
            sys.exit("[check_redis_dedup] FAIL: first SET NX should succeed")
        if second not in (None, False):
            sys.exit("[check_redis_dedup] FAIL: second SET NX should fail (dedup)")
        print("[check_redis_dedup] OK: OAuth code consumed once across instances")
    finally:
        c1.delete(key)


if __name__ == "__main__":
    main()
