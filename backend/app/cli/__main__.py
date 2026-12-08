"""`python -m app.cli` 入口：默认执行配置自检。"""
from __future__ import annotations

from app.cli.check_config import main

if __name__ == "__main__":
    raise SystemExit(main())
