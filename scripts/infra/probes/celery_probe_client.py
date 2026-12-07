"""Client for celery_probe_app: triggers real async tasks through the Redis broker.

Asserts:
  - ping returns pong
  - flaky succeeds after retries (retries == 2)  -> retry works
  - idem run twice on same job_id: first True, second False -> idempotency works
Exit 0 = PASS.
"""
from __future__ import annotations

import sys
import time

from celery_probe_app import flaky, idem, ping


def wait_for_worker(timeout: int = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if ping.delay().get(timeout=5).get("pong"):
                return
        except Exception:  # noqa: BLE001
            time.sleep(2)
    sys.exit("[celery_probe_client] worker not reachable")


def main() -> None:
    wait_for_worker()

    rp = ping.delay().get(timeout=30)
    assert rp.get("pong") is True, rp
    print("[celery_probe_client] ping OK")

    rf = flaky.delay().get(timeout=60)
    assert rf.get("ok") is True and rf.get("retries") == 2, rf
    print(f"[celery_probe_client] retry OK (succeeded after {rf['retries']} retries)")

    a = idem.delay("job-A").get(timeout=30)
    b = idem.delay("job-A").get(timeout=30)
    assert a.get("first") is True, a
    assert b.get("first") is False, b
    print("[celery_probe_client] idempotency OK (first=True, duplicate=False)")

    print("[celery_probe_client] RESULT: PASS")


if __name__ == "__main__":
    main()
