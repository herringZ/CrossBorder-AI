"""静态校验 GitHub Actions 工作流（无需运行 CI）。

校验：YAML 可解析；存在 mysql/redis services；步骤覆盖各必需断言；使用 secrets 注入密钥。
用法：python scripts/ci/validate_workflow.py
"""
from __future__ import annotations

import pathlib
import sys

import yaml

WORKFLOW = pathlib.Path(".github/workflows/infra-integration.yml")


def main() -> None:
    if not WORKFLOW.exists():
        sys.exit(f"[validate_workflow] not found: {WORKFLOW}")
    raw = WORKFLOW.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        sys.exit("[validate_workflow] YAML root is not a mapping")

    # PyYAML 1.1 会把 `on` 解析为布尔 True
    triggers = data.get("on", data.get(True))
    jobs = data.get("jobs") or {}
    job = jobs.get("infra")
    if not job:
        sys.exit("[validate_workflow] missing jobs.infra")

    services = job.get("services") or {}
    if "mysql" not in services or "redis" not in services:
        sys.exit(f"[validate_workflow] services must include mysql & redis, got {list(services)}")

    steps = job.get("steps") or []
    blob = "\n".join(
        f"{s.get('name','')}\n{s.get('run','')}" for s in steps
    ).lower()

    required = {
        "alembic upgrade head": "upgrade head",
        "real mysql (verify, no sqlite)": "verify_mysql_tables",
        "backend /health/live": "health/live",
        "redis-cli ping": "redis-cli",
        "celery real async task": "run_celery_task",
        "celery beat scheduler": "check_celery_beat",
        "token encryption at rest": "check_encryption",
        "redis setnx dedup": "check_redis_dedup",
        "multi-tenant pytest": "test_tenant_isolation",
        "fail-closed startup": "assert_failclosed",
    }
    missing = [name for name, needle in required.items() if needle not in blob]
    if missing:
        sys.exit(f"[validate_workflow] missing checks: {missing}")

    for secret in (
        "CI_CREDENTIAL_ENCRYPTION_KEY",
        "CI_LICENSE_CODE_PEPPER",
        "CI_AUTH_JWT_SECRET",
    ):
        if secret not in raw:
            sys.exit(f"[validate_workflow] missing secret reference: {secret}")

    print("[validate_workflow] OK")
    print(f"  triggers={triggers}")
    print(f"  services={list(services.keys())}")
    print(f"  steps={len(steps)}")
    print("  checks=alembic(real mysql)/health/redis-cli/celery/beat/encryption/dedup/tenant/fail-closed")


if __name__ == "__main__":
    main()
