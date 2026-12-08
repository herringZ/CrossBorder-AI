"""运维 CLI 子包。

提供无需数据库/Redis 连接的**配置自检**入口：

    python -m app.cli.check_config          # 人读表格，失败退出码非 0
    python -m app.cli.check_config --json   # 机器可读 JSON

设计原则：
- **绝不打印任何密钥明文**（只报告字段名与是否已配置）。
- 生产（APP_ENV=production/prod）额外执行 fail-closed 安全约束：
  禁 Mock LLM Provider / Mock Shopee 客户端、禁进程内限流/锁/吊销、
  禁弱 JWT / 默认加密密钥、CORS 白名单、DEBUG 必须关闭等。
"""
from __future__ import annotations

__all__ = ["check_config"]
