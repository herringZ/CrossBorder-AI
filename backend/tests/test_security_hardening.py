"""P1-004 安全密钥管理 / 脱敏 / 防泄漏 / 轮换 测试。

覆盖：
- 启动期 fail-closed 密钥校验（缺失拒绝、齐全通过、生产拒绝占位值）
- Settings repr 不泄露密钥
- 日志脱敏过滤器 + install_secret_redaction
- 泄漏扫描（响应/日志中不出现密钥明文）
- Fernet MultiFernet 密钥轮换（旧密文可用旧 key 回退解密）
- 模型新增 encryption_key_version 列
"""
from __future__ import annotations

import io
import logging

import pytest

import app.models  # noqa: F401
from app.core import crypto
from app.core.config import Settings, get_settings
from app.core.redaction import (
    REDACTED,
    SecretRedactionFilter,
    install_secret_redaction,
    known_secret_values,
    scan_for_secrets,
)
from app.core.security_checks import SecurityConfigError, validate_security_configuration
from app.db.base import Base


@pytest.fixture(autouse=True)
def _clear_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _settings(**overrides) -> Settings:
    data = dict(
        _env_file=None,
        credential_encryption_key="unit-key",
        license_code_pepper="unit-pepper",
        auth_jwt_secret="unit-jwt",
        pairing_code_pepper="unit-pairing-pepper",
        device_credential_pepper="unit-device-pepper",
    )
    data.update(overrides)
    return Settings(**data)


# --- 启动期 fail-closed 校验 ---

def test_validate_missing_secrets_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("CREDENTIAL_ENCRYPTION_KEY", "LICENSE_CODE_PEPPER", "AUTH_JWT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("SECURITY_CONFIG_STRICT", "true")
    get_settings.cache_clear()
    s = Settings(_env_file=None)
    with pytest.raises(SecurityConfigError) as ei:
        validate_security_configuration(s)
    msg = str(ei.value)
    assert "CREDENTIAL_ENCRYPTION_KEY" in msg
    assert "LICENSE_CODE_PEPPER" in msg
    assert "AUTH_JWT_SECRET" in msg
    # 错误信息不含密钥值
    assert "unit-key" not in msg


def test_validate_all_present_passes() -> None:
    validate_security_configuration(_settings())  # 不抛异常


def test_validate_skips_auth_when_disabled() -> None:
    validate_security_configuration(_settings(auth_enabled=False, auth_jwt_secret=None))


def test_validate_rejects_placeholder_in_production() -> None:
    s = _settings(
        app_env="production",
        credential_encryption_key="change-me-key",
        license_code_pepper="change-me-pepper",
        auth_jwt_secret="change-me-jwt",
    )
    with pytest.raises(SecurityConfigError) as ei:
        validate_security_configuration(s)
    assert "占位" in str(ei.value)


def test_repr_hides_secret_values() -> None:
    s = _settings(
        credential_encryption_key="SUPER_SECRET_ENC_KEY",
        license_code_pepper="SUPER_SECRET_PEPPER",
        auth_jwt_secret="SUPER_SECRET_JWT",
    )
    text = repr(s)
    assert "SUPER_SECRET_ENC_KEY" not in text
    assert "SUPER_SECRET_PEPPER" not in text
    assert "SUPER_SECRET_JWT" not in text


# --- 日志脱敏 / 泄漏扫描 ---

def test_redaction_filter_masks_secret() -> None:
    flt = SecretRedactionFilter(["s3cr3t-token"])
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "auth=%s", ("s3cr3t-token",), None)
    flt.filter(record)
    assert "s3cr3t-token" not in record.getMessage()
    assert REDACTED in record.getMessage()


def test_install_redaction_on_handler() -> None:
    s = _settings(credential_encryption_key="HANDLER_SECRET_VALUE")
    logger = logging.getLogger("p1_004.leak")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    logger.addHandler(handler)
    try:
        install_secret_redaction(logger, settings=s)
        logger.info("token=%s", "HANDLER_SECRET_VALUE")
        assert "HANDLER_SECRET_VALUE" not in buf.getvalue()
        assert REDACTED in buf.getvalue()
    finally:
        logger.removeHandler(handler)


def test_scan_for_secrets() -> None:
    assert scan_for_secrets("abc def", ["abc", "xyz"]) == ["abc"]
    assert scan_for_secrets("clean", ["abc"]) == []


def test_responses_do_not_leak_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "RESP_SECRET_KEY_1")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "RESP_SECRET_PEPPER_1")
    monkeypatch.setenv("AUTH_JWT_SECRET", "RESP_SECRET_JWT_1")
    get_settings.cache_clear()
    secrets = known_secret_values(get_settings())

    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    for path in ("/health/live", "/api/v1/stores/1", "/api/v1/whoami"):
        r = client.get(path)
        assert scan_for_secrets(r.text, secrets) == [], f"leak at {path}"


# --- 密钥轮换（MultiFernet）---

def test_multi_key_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    key1 = crypto.generate_encryption_key()
    key2 = crypto.generate_encryption_key()

    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", key1)
    monkeypatch.delenv("CREDENTIAL_ENCRYPTION_OLD_KEYS", raising=False)
    get_settings.cache_clear()
    token_v1 = crypto.encrypt("secret-v1")

    # 轮换：新主密钥 + 旧密钥回退
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", key2)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_OLD_KEYS", key1)
    get_settings.cache_clear()
    assert crypto.decrypt(token_v1) == "secret-v1"
    token_v2 = crypto.encrypt("secret-v2")

    # 仅保留新密钥仍可解新密文
    monkeypatch.delenv("CREDENTIAL_ENCRYPTION_OLD_KEYS", raising=False)
    get_settings.cache_clear()
    assert crypto.decrypt(token_v2) == "secret-v2"


# --- 模型扩展：加密密钥版本列 ---

def test_encryption_key_version_columns_exist() -> None:
    assert "encryption_key_version" in Base.metadata.tables["platform_credentials"].columns
    assert "encryption_key_version" in Base.metadata.tables["oauth_states"].columns
