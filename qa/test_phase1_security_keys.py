"""Phase 1 密钥 fail-closed 启动校验 + 防泄漏（日志/响应）回归（QA-OWNED）。

对应 P1-004：
- 缺 CREDENTIAL_ENCRYPTION_KEY / LICENSE_CODE_PEPPER / AUTH_JWT_SECRET（auth 开启时）
  必须 fail-closed 拒绝启动，且报错仅列**环境变量名**、不含密钥值；
- 生产环境拒绝 change-me 等占位值；
- Settings repr 不泄露密钥；
- 日志脱敏过滤器抹除密钥明文；
- 受保护/公共接口响应正文不得含任何密钥明文（泄漏扫描）；
- 审计脱敏：token/secret/授权码 → REDACTED。
"""
from __future__ import annotations

import io
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.redaction import (
    REDACTED,
    SecretRedactionFilter,
    known_secret_values,
    scan_for_secrets,
)
from app.core.security_checks import SecurityConfigError, validate_security_configuration
from app.services.audit_service import sanitize_detail


def _settings(**overrides) -> Settings:
    data = dict(
        _env_file=None,
        credential_encryption_key="unit-key",
        license_code_pepper="unit-pepper",
        auth_jwt_secret="unit-jwt",
    )
    data.update(overrides)
    return Settings(**data)


@pytest.fixture(autouse=True)
def _clear_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------- fail-closed 启动校验 ----------------

def test_missing_secrets_rejected_and_names_only(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("CREDENTIAL_ENCRYPTION_KEY", "LICENSE_CODE_PEPPER", "AUTH_JWT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("SECURITY_CONFIG_STRICT", "true")
    s = Settings(_env_file=None)
    with pytest.raises(SecurityConfigError) as ei:
        validate_security_configuration(s)
    msg = str(ei.value)
    assert "CREDENTIAL_ENCRYPTION_KEY" in msg
    assert "LICENSE_CODE_PEPPER" in msg
    assert "AUTH_JWT_SECRET" in msg
    assert "unit-key" not in msg and "unit-pepper" not in msg


def test_all_present_passes() -> None:
    validate_security_configuration(_settings())  # 不抛


def test_auth_disabled_skips_jwt() -> None:
    validate_security_configuration(_settings(auth_enabled=False, auth_jwt_secret=None))


def test_production_rejects_placeholder() -> None:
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
    for v in ("SUPER_SECRET_ENC_KEY", "SUPER_SECRET_PEPPER", "SUPER_SECRET_JWT"):
        assert v not in text


# ---------------- 日志脱敏 / 泄漏扫描 ----------------

def test_log_redaction_filter_masks_secret() -> None:
    flt = SecretRedactionFilter(["LOG_SECRET_XYZ"])
    rec = logging.LogRecord("t", logging.INFO, __file__, 1, "token=%s", ("LOG_SECRET_XYZ",), None)
    flt.filter(rec)
    assert "LOG_SECRET_XYZ" not in rec.getMessage()
    assert REDACTED in rec.getMessage()


def test_install_redaction_on_real_handler() -> None:
    from app.core.redaction import install_secret_redaction

    s = _settings(credential_encryption_key="HANDLER_SECRET_VALUE")
    logger = logging.getLogger("qa.p1.redact")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    logger.addHandler(handler)
    try:
        install_secret_redaction(logger, settings=s)
        logger.info("leak attempt: %s", "HANDLER_SECRET_VALUE")
        assert "HANDLER_SECRET_VALUE" not in buf.getvalue()
        assert REDACTED in buf.getvalue()
    finally:
        logger.removeHandler(handler)


def test_scan_for_secrets_helper() -> None:
    assert scan_for_secrets("token=abc def", ["abc", "zzz"]) == ["abc"]
    assert scan_for_secrets("clean text", ["NOPE_NOT_HERE"]) == []


def test_responses_do_not_leak_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "RESP_SECRET_KEY_1")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "RESP_SECRET_PEPPER_1")
    monkeypatch.setenv("AUTH_JWT_SECRET", "RESP_SECRET_JWT_1")
    get_settings.cache_clear()
    secrets = known_secret_values(get_settings())

    from app.main import app

    with TestClient(app) as client:  # lifespan fail-closed 校验通过
        for path in ("/health/live", "/api/v1/stores/1", "/api/v1/whoami"):
            r = client.get(path)
            assert scan_for_secrets(r.text, secrets) == [], f"响应泄漏密钥: {path}"


# ---------------- 审计脱敏 ----------------

def test_audit_sanitize_redacts_sensitive_and_code() -> None:
    out = sanitize_detail(
        {
            "access_token": "TOKEN_X",
            "authorization": "Bearer SECRET",
            "code": "AUTH_CODE_Z",
            "password": "p@ss",
            "note": "ok",
        }
    )
    assert out["access_token"] == REDACTED
    assert out["authorization"] == REDACTED
    assert out["code"] == REDACTED
    assert out["password"] == REDACTED
    assert out["note"] == "ok"
