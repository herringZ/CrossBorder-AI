"""启动期安全配置校验（fail-closed）。

在进程启动时校验关键密钥是否配置齐全；缺失即抛出 ``SecurityConfigError`` 拒绝启动。
与 CREDENTIAL_ENCRYPTION_KEY / LICENSE_CODE_PEPPER / AUTH_JWT_SECRET 一致。
**本模块绝不打印/记录密钥明文，只报告缺失的“环境变量名”。**
"""
from __future__ import annotations

import logging

from app.core.config import Settings

logger = logging.getLogger(__name__)


class SecurityConfigError(RuntimeError):
    """安全配置缺失/不合规，拒绝启动。"""


# 字段名 -> 环境变量名（用于错误提示，绝不含值）
_SECRET_FIELDS = {
    "credential_encryption_key": "CREDENTIAL_ENCRYPTION_KEY",
    "license_code_pepper": "LICENSE_CODE_PEPPER",
    "auth_jwt_secret": "AUTH_JWT_SECRET",
    # P2.7-001 多租户身份：设备配对/设备凭证 HMAC pepper（缺失即 fail-closed）
    "pairing_code_pepper": "PAIRING_CODE_PEPPER",
    "device_credential_pepper": "DEVICE_CREDENTIAL_PEPPER",
}

# 生产环境禁止使用的占位值片段（小写匹配）。
_PLACEHOLDER_HINTS = ("change-me", "changeme", "placeholder", "example", "your-")


def _is_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    return any(hint in lowered for hint in _PLACEHOLDER_HINTS)


def required_secret_fields(settings: Settings) -> list[str]:
    """按当前功能开关计算必需的密钥字段。"""
    required = [
        "credential_encryption_key",
        "license_code_pepper",
        "pairing_code_pepper",
        "device_credential_pepper",
    ]
    if settings.auth_enabled:
        required.append("auth_jwt_secret")
    return required


def validate_security_configuration(
    settings: Settings | None = None, *, strict: bool | None = None
) -> None:
    """校验关键密钥；不满足则抛 SecurityConfigError。

    - strict 默认取 settings.security_config_strict（默认 True）。
    - 生产环境额外拒绝 “change-me” 等占位值。
    """
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    if strict is None:
        strict = settings.security_config_strict
    if not strict:
        logger.warning(
            "security_config_strict=false：跳过启动期密钥校验（仅限本地/测试）"
        )
        return

    required = required_secret_fields(settings)
    missing = [f for f in required if not getattr(settings, f, None)]
    if missing:
        names = ", ".join(_SECRET_FIELDS[f] for f in missing)
        raise SecurityConfigError(f"缺少必需安全密钥，拒绝启动: {names}")

    if settings.app_env.strip().lower() in ("production", "prod"):
        weak = [
            _SECRET_FIELDS[f]
            for f in required
            if _is_placeholder(str(getattr(settings, f, "")))
        ]
        if weak:
            raise SecurityConfigError(
                "生产环境检测到占位密钥，拒绝启动: " + ", ".join(weak)
            )
        # P2.8（Reviewer M4）：生产环境禁止 password_reset_return_token=True（会回传明文重置令牌→账号接管）
        if getattr(settings, "password_reset_return_token", False):
            raise SecurityConfigError(
                "生产环境禁止 password_reset_return_token=True（回传明文重置令牌存在账号接管风险，请置 false）"
            )

    logger.info("安全配置校验通过（必需密钥均已配置）")
