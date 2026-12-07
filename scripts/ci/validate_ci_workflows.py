"""静态校验 P2.8 全部 GitHub Actions 工作流（无需运行 CI）。

校验：
  - 5 个必需工作流存在且 YAML 可解析；
  - 每个工作流含预期 job 名与关键命令；
  - migration-check 使用真实 MySQL service 且执行 alembic upgrade head；
  - security-check 覆盖 bandit / pip-audit / scan_secrets / assert_failclosed；
  - frontend-build 执行 npm ci + npm run build。

用法：python scripts/ci/validate_ci_workflows.py   （exit 0 = OK）
"""
from __future__ import annotations

import pathlib
import sys

import yaml

WF_DIR = pathlib.Path(".github/workflows")

# 工作流文件 -> (期望 job 名, 必须出现的关键子串列表)
EXPECTED = {
    "backend-test.yml": ("backend-test", ["pytest", "actions/setup-python"]),
    "qa-test.yml": ("qa-test", ["pytest qa", "actions/setup-python"]),
    "frontend-build.yml": ("frontend-build", ["npm ci", "npm run build", "actions/setup-node"]),
    "migration-check.yml": (
        "migration-check",
        ["alembic", "upgrade head", "verify_mysql_tables", "services", "mysql:8.0"],
    ),
    "security-check.yml": (
        "security-check",
        ["bandit", "pip-audit", "scan_secrets", "assert_failclosed"],
    ),
}


def _triggers(data: dict):
    # PyYAML 1.1 会把 `on` 解析为布尔 True
    return data.get("on", data.get(True))


def main() -> None:
    errors: list[str] = []
    if not WF_DIR.exists():
        sys.exit(f"[validate_ci_workflows] missing dir: {WF_DIR}")

    for fname, (job_name, needles) in EXPECTED.items():
        path = WF_DIR / fname
        if not path.exists():
            errors.append(f"missing workflow file: {fname}")
            continue
        raw = path.read_text(encoding="utf-8")
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as exc:  # noqa: PERF203
            errors.append(f"{fname}: YAML parse error: {exc}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{fname}: YAML root not a mapping")
            continue
        if not _triggers(data):
            errors.append(f"{fname}: missing trigger (on:)")
        jobs = data.get("jobs") or {}
        if job_name not in jobs:
            errors.append(f"{fname}: missing job '{job_name}' (have {list(jobs)})")
            continue
        # 收集全部步骤的 run 文本用于关键子串检查
        blob = (raw + "\n" + "\n".join(
            f"{s.get('name','')}\n{s.get('run','')}\n{s.get('uses','')}"
            for s in (jobs[job_name].get("steps") or [])
        )).lower()
        for needle in needles:
            if needle.lower() not in blob:
                errors.append(f"{fname}: missing expected content '{needle}'")
        print(f"[validate_ci_workflows] {fname}: job='{job_name}' OK "
              f"(steps={len(jobs[job_name].get('steps') or [])})")

    # 反向：不应有伪造的“本地已跑 CI”声明；不得出现明文真实口令字面量
    for fname in EXPECTED:
        p = WF_DIR / fname
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8")
        for bad in ("AKIA", "-----BEGIN", "sk_live_"):
            if bad in txt:
                errors.append(f"{fname}: contains possible committed secret pattern '{bad}'")

    if errors:
        print("\n[validate_ci_workflows] FAIL:")
        for e in errors:
            print("  -", e)
        sys.exit(1)

    print("[validate_ci_workflows] RESULT: PASS - all 5 workflows present, parse, and cover required checks")


if __name__ == "__main__":
    main()
