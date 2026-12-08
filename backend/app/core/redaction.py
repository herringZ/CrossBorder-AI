"""日志脱敏与密钥泄漏扫描。

- ``SecretRedactionFilter``：把日志消息中出现的密钥明文替换为 ``***REDACTED***``。
- ``install_secret_redaction``：把过滤器挂到 root 的所有 handler 上。
- ``known_secret_values``：从 Settings 收集需要脱敏的密钥值（仅内存使用，不输出）。
- ``scan_for_secrets``：泄漏扫描辅助（测试/自检用），返回命中的密钥（不含值本身）。
"""
from __future__ import annotations

import logging
from collections.abc import Iterable

from app.core.config import Settings, get_settings

REDACTED = "***REDACTED***"


class SecretRedactionFilter(logging.Filter):
    """把日志文本中的密钥明文替换为 REDACTED。"""

    def __init__(self, secrets: Iterable[str]) -> None:
        super().__init__()
        self._secrets = [s for s in secrets if s]

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret and secret in text:
                text = text.replace(secret, REDACTED)
        return text

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - 格式化异常不阻断日志
            return True
        redacted = self._redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def known_secret_values(settings: Settings | None = None) -> list[str]:
    """收集需要脱敏的密钥明文（只在内存中使用，绝不打印）。"""
    settings = settings or get_settings()
    values: list[str] = []
    for field in (
        "credential_encryption_key",
        "license_code_pepper",
        "auth_jwt_secret",
        "pairing_code_pepper",
        "device_credential_pepper",
        # P2.9-05 L1：新增 Secret 纳入脱敏白名单（身份令牌 pepper / Shopee 平台应用 key）。
        "auth_token_pepper",
        "shopee_partner_key",
        # P2.10-01：LLM API Key（绝不进日志/Prompt/MCP）。
        "llm_api_key",
    ):
        value = getattr(settings, field, None)
        if value:
            values.append(str(value))
    raw_old = getattr(settings, "credential_encryption_old_keys", None) or ""
    values.extend(p.strip() for p in raw_old.split(",") if p.strip())
    return values


def install_secret_redaction(
    logger: logging.Logger | None = None, settings: Settings | None = None
) -> None:
    """把脱敏过滤器挂到 root（或指定 logger）的每个 handler。"""
    target = logger or logging.getLogger()
    secrets = known_secret_values(settings)
    flt = SecretRedactionFilter(secrets)
    for handler in target.handlers:
        # 避免重复叠加同一过滤器
        handler.filters = [
            f for f in handler.filters if not isinstance(f, SecretRedactionFilter)
        ]
        handler.addFilter(flt)


def scan_for_secrets(text: str, secrets: Iterable[str]) -> list[str]:
    """返回出现在 text 中的密钥（用于泄漏扫描断言；不回显值）。"""
    return [s for s in secrets if s and s in text]
