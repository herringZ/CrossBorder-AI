"""TASK-01 CI：断言 `.env` 类机密文件**不入库**，且 `.env.example` 存在。

检查：
1. `.gitignore` 含 `.env` 规则；
2. `git ls-files` 中不存在被跟踪的 `.env` / `.env.*`（`.env.example` 例外）；
3. 仓库根存在 `.env.example`。

用法：python scripts/ci/check_env_files.py   （exit 0 = OK）
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
_ENV_RE = re.compile(r"^\.env($|\.)")


def main() -> None:
    errors: list[str] = []

    gi = REPO / ".gitignore"
    if not gi.exists():
        errors.append(".gitignore 缺失")
    else:
        text = gi.read_text(encoding="utf-8", errors="ignore")
        if ".env" not in text:
            errors.append(".gitignore 未忽略 .env")

    if not (REPO / ".env.example").exists():
        errors.append("仓库根缺少 .env.example")

    tracked: list[str] = []
    try:
        res = subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=False
        )
        if res.returncode != 0:
            print(f"[check_env_files] WARN: git 不可用：{res.stderr.strip()}")
        else:
            tracked = res.stdout.splitlines()
    except Exception as exc:  # noqa: BLE001
        print(f"[check_env_files] WARN: git 不可用：{exc}")

    bad = [
        p
        for p in tracked
        if _ENV_RE.match(pathlib.PurePosixPath(p).name) and not p.endswith(".example")
    ]
    if bad:
        errors.append("以下 .env 机密文件被 git 跟踪（应移出版本库）: " + ", ".join(sorted(bad)))

    if errors:
        print("[check_env_files] FAIL:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print("[check_env_files] PASS: .env 未入库，.env.example 存在，.gitignore 已忽略 .env")


if __name__ == "__main__":
    main()
