"""TASK-01 生产配置自检 —— `app.cli.check_config` 测试。

覆盖：
- 环境矩阵 dev/test/staging/prod 的合法/非法取值；
- 生产 fail-closed：Mock LLM / Mock Shopee / 进程内限流·锁·吊销 / 弱 JWT /
  默认加密密钥 / DEBUG / SECURITY_CONFIG_STRICT / PASSWORD_RESET_RETURN_TOKEN / CORS 白名单；
- **绝不输出密钥明文**（含 JSON 输出）；
- 退出码（FAIL -> 1，否则 0）。
"""
from __future__ import annotations

import json

import pytest

import app.cli.check_config as cc
from app.core.config import Settings

# 生产可用的“非占位”密钥（仅用于静态检查，不用于真实运行/不落库）。
_GOOD_SECRETS = {
    "credential_encryption_key": "bXktcHJvZC1mZXJuZXQta2V5LTMyYnl0ZXMtbG9uZy0hQCM=",
    "license_code_pepper": "prod-license-pepper-very-long-random-value-0001",
    "pairing_code_pepper": "prod-pairing-pepper-very-long-random-value-0002",
    "device_credential_pepper": "prod-device-pepper-very-long-random-value-0003",
    "auth_jwt_secret": "prod-jwt-secret-very-long-random-high-entropy-abcdef0123456789",
}


def build_settings(**over) -> Settings:
    """构造确定性的 Settings（禁用 .env 文件；显式字段优先于环境变量）。"""
    defaults: dict = dict(
        _env_file=None,
        app_env="development",
        database_url="mysql+pymysql://u:p@mysql:3306/db?charset=utf8mb4",
        redis_url="redis://redis:6379/0",
        debug=False,
        security_config_strict=True,
        password_reset_return_token=False,
        auth_enabled=True,
        credential_encryption_key=None,
        license_code_pepper=None,
        auth_jwt_secret=None,
        pairing_code_pepper=None,
        device_credential_pepper=None,
        auth_rate_limit_backend="memory",
        sync_lock_backend="memory",
        token_revocation_backend="memory",
        llm_quota_backend="memory",
        llm_cost_ledger_enabled=False,
        llm_enabled=False,
        llm_allow_mock_in_production=False,
        llm_provider_type="mock",
        llm_default_provider_name="default",
        llm_base_url=None,
        llm_model=None,
        llm_api_key=None,
        shopee_client_mode=None,
        shopee_partner_id=None,
        shopee_partner_key=None,
    )
    defaults.update(over)
    return Settings(**defaults)


def prod_settings(**over) -> Settings:
    base = dict(
        app_env="production",
        auth_rate_limit_backend="redis",
        sync_lock_backend="redis",
        token_revocation_backend="redis",
        llm_quota_backend="redis",
        shopee_client_mode="live",
        shopee_partner_id="1234567",
        shopee_partner_key="partner-key-value",
        **_GOOD_SECRETS,
    )
    base.update(over)
    return build_settings(**base)


def fails(checks, name_prefix: str) -> list:
    return [c for c in checks if c.status == cc.FAIL and c.name.startswith(name_prefix)]


# --------------------------------------------------------------------------- #
# 环境矩阵
# --------------------------------------------------------------------------- #
def test_dev_passes_with_warnings_only():
    # dev 允许 .env.example 里的占位值（required=PASS，strength=WARN），不应阻断。
    placeholders = {
        "credential_encryption_key": "change-me-fernet-key",
        "license_code_pepper": "change-me-license-pepper",
        "auth_jwt_secret": "change-me-jwt-secret",
        "pairing_code_pepper": "change-me-pairing-code-pepper",
        "device_credential_pepper": "change-me-device-credential-pepper",
    }
    checks = cc.run_config_checks(build_settings(**placeholders), environ={})
    assert [c for c in checks if c.status == cc.FAIL] == []
    # dev 下 mock 限流/客户端/占位密钥为 WARN，不阻断
    assert any(c.status == cc.WARN for c in checks)


@pytest.mark.parametrize("env", ["dev", "development", "test", "testing", "staging", "stage", "production", "prod"])
def test_known_app_envs_accepted(env):
    checks = cc.run_config_checks(build_settings(app_env=env, **_GOOD_SECRETS), environ={})
    env_check = next(c for c in checks if c.name == "app_env")
    assert env_check.status == cc.PASS


def test_unknown_app_env_fails():
    checks = cc.run_config_checks(build_settings(app_env="prd", **_GOOD_SECRETS), environ={})
    assert fails(checks, "app_env")


# --------------------------------------------------------------------------- #
# 生产 fail-closed
# --------------------------------------------------------------------------- #
def test_prod_good_passes_no_failures():
    checks = cc.run_config_checks(
        prod_settings(),
        environ={"CORS_ALLOWED_ORIGINS": "https://app.example.com"},
    )
    assert [c for c in checks if c.status == cc.FAIL] == []


def test_prod_mock_llm_fails():
    checks = cc.run_config_checks(
        prod_settings(llm_enabled=True, llm_provider_type="mock"), environ={}
    )
    assert fails(checks, "llm:no_mock")


def test_prod_llm_allow_mock_flag_fails():
    checks = cc.run_config_checks(
        prod_settings(llm_allow_mock_in_production=True), environ={}
    )
    assert fails(checks, "llm:LLM_ALLOW_MOCK_IN_PRODUCTION")


def test_prod_llm_missing_key_fails():
    checks = cc.run_config_checks(
        prod_settings(
            llm_enabled=True,
            llm_provider_type="openai_compatible",
            llm_base_url="https://api.example.com/v1",
            llm_model="m1",
            llm_api_key=None,
        ),
        environ={},
    )
    assert fails(checks, "llm:api_key")


def test_prod_memory_rate_limit_fails():
    checks = cc.run_config_checks(prod_settings(auth_rate_limit_backend="memory"), environ={})
    assert fails(checks, "backend:AUTH_RATE_LIMIT_BACKEND")


def test_prod_memory_sync_lock_fails():
    checks = cc.run_config_checks(prod_settings(sync_lock_backend="memory"), environ={})
    assert fails(checks, "backend:SYNC_LOCK_BACKEND")


def test_prod_memory_token_revocation_fails():
    checks = cc.run_config_checks(prod_settings(token_revocation_backend="memory"), environ={})
    assert fails(checks, "backend:TOKEN_REVOCATION_BACKEND")


# --------------------------------------------------------------------------- #
# SEC-M-03：LLM 配额后端（生产强制 redis）——键名修正为 LLM_QUOTA_BACKEND
# --------------------------------------------------------------------------- #
def test_prod_llm_quota_backend_memory_fails():
    checks = cc.run_config_checks(prod_settings(llm_quota_backend="memory"), environ={})
    assert fails(checks, "backend:LLM_QUOTA_BACKEND")


def test_prod_llm_quota_backend_redis_passes():
    checks = cc.run_config_checks(prod_settings(llm_quota_backend="redis"), environ={})
    check = next(c for c in checks if c.name == "backend:LLM_QUOTA_BACKEND")
    assert check.status == cc.PASS


def test_no_legacy_usage_ledger_key_emitted():
    """回归：旧键名 USAGE_LEDGER_BACKEND 不应再出现在检查结果中（SEC-M-03 修正）。"""
    checks = cc.run_config_checks(prod_settings(), environ={})
    names = {c.name for c in checks}
    assert "backend:USAGE_LEDGER_BACKEND" not in names
    assert "backend:LLM_QUOTA_BACKEND" in names


def test_dev_llm_quota_backend_memory_warns_not_fails():
    checks = cc.run_config_checks(build_settings(llm_quota_backend="memory"), environ={})
    assert [c for c in checks if c.name == "backend:LLM_QUOTA_BACKEND" and c.status == cc.FAIL] == []
    assert any(
        c.name == "backend:LLM_QUOTA_BACKEND" and c.status == cc.WARN for c in checks
    )


# --------------------------------------------------------------------------- #
# SEC-M-04：MySQL 弱/默认口令（生产 FAIL）
# --------------------------------------------------------------------------- #
def test_prod_weak_default_mysql_password_in_database_url_fails():
    checks = cc.run_config_checks(
        prod_settings(
            database_url="mysql+pymysql://crossborder:crossborder@mysql:3306/db?charset=utf8mb4"
        ),
        environ={},
    )
    assert fails(checks, "db:mysql_password")


def test_prod_weak_mysql_env_password_fails():
    checks = cc.run_config_checks(
        prod_settings(), environ={"MYSQL_PASSWORD": "rootpass"}
    )
    assert fails(checks, "db:mysql_password")


def test_prod_weak_mysql_root_password_fails():
    checks = cc.run_config_checks(
        prod_settings(), environ={"MYSQL_ROOT_PASSWORD": "change-me-root"}
    )
    assert fails(checks, "db:mysql_password")


def test_prod_strong_mysql_password_passes():
    checks = cc.run_config_checks(
        prod_settings(
            database_url="mysql+pymysql://app:S7r0ngEntr0pyPassw0rd@mysql:3306/db?charset=utf8mb4"
        ),
        environ={"MYSQL_PASSWORD": "S7r0ngEntr0pyPassw0rd", "MYSQL_ROOT_PASSWORD": "R00tS7r0ngEntr0py"},
    )
    check = next(c for c in checks if c.name == "db:mysql_password")
    assert check.status == cc.PASS



def test_prod_placeholder_jwt_fails():
    checks = cc.run_config_checks(
        prod_settings(auth_jwt_secret="change-me-jwt-secret"), environ={}
    )
    assert fails(checks, "strength:AUTH_JWT_SECRET")


def test_prod_short_jwt_fails():
    checks = cc.run_config_checks(prod_settings(auth_jwt_secret="short-secret"), environ={})
    assert fails(checks, "strength:AUTH_JWT_SECRET:length")


def test_prod_placeholder_encryption_key_fails():
    checks = cc.run_config_checks(
        prod_settings(credential_encryption_key="change-me-fernet-key"), environ={}
    )
    assert fails(checks, "strength:CREDENTIAL_ENCRYPTION_KEY")


def test_prod_missing_required_secret_fails():
    checks = cc.run_config_checks(prod_settings(credential_encryption_key=None), environ={})
    assert fails(checks, "secret:CREDENTIAL_ENCRYPTION_KEY")


def test_prod_shopee_mock_fails():
    checks = cc.run_config_checks(prod_settings(shopee_client_mode="mock"), environ={})
    assert fails(checks, "shopee:mode")


def test_prod_shopee_live_missing_partner_fails():
    checks = cc.run_config_checks(
        prod_settings(shopee_partner_id=None, shopee_partner_key=None), environ={}
    )
    assert fails(checks, "shopee:live_config")


def test_prod_cors_wildcard_fails():
    checks = cc.run_config_checks(prod_settings(), environ={"CORS_ALLOWED_ORIGINS": "*"})
    assert fails(checks, "cors:allowed_origins")


def test_prod_cors_bad_origin_fails():
    checks = cc.run_config_checks(
        prod_settings(), environ={"CORS_ALLOWED_ORIGINS": "app.example.com/path"}
    )
    assert fails(checks, "cors:allowed_origins")


def test_prod_cors_good_origins_pass():
    checks = cc.run_config_checks(
        prod_settings(),
        environ={"CORS_ALLOWED_ORIGINS": "https://a.example.com,http://b.example.com:8080"},
    )
    cors = next(c for c in checks if c.name == "cors:allowed_origins")
    assert cors.status == cc.PASS


def test_prod_debug_true_fails():
    checks = cc.run_config_checks(prod_settings(debug=True), environ={})
    assert fails(checks, "flag:DEBUG")


def test_prod_strict_false_fails():
    checks = cc.run_config_checks(prod_settings(security_config_strict=False), environ={})
    assert fails(checks, "flag:SECURITY_CONFIG_STRICT")


def test_prod_password_reset_return_token_fails():
    checks = cc.run_config_checks(prod_settings(password_reset_return_token=True), environ={})
    assert fails(checks, "flag:PASSWORD_RESET_RETURN_TOKEN")


# --------------------------------------------------------------------------- #
# 不泄露密钥 + 退出码
# --------------------------------------------------------------------------- #
_SENTINEL = "SUPER-SECRET-SENTINEL-VALUE-DO-NOT-PRINT-9f3a2b"


def test_checks_never_embed_secret_values():
    settings = prod_settings(auth_jwt_secret=_SENTINEL + "-padding-" + "x" * 40)
    checks = cc.run_config_checks(settings, environ={})
    blob = json.dumps([c.as_dict() for c in checks], ensure_ascii=False)
    assert _SENTINEL not in blob


def test_main_json_hides_secrets_and_exit_codes(monkeypatch, capsys):
    settings = prod_settings(auth_jwt_secret=_SENTINEL + "-padding-" + "x" * 40)
    monkeypatch.setattr(cc, "get_settings", lambda: settings)
    rc = cc.main(["--json"])
    out = capsys.readouterr().out
    assert rc == 0
    assert _SENTINEL not in out
    payload = json.loads(out)
    assert payload["result"] == "PASS"


def test_main_returns_nonzero_on_fail(monkeypatch, capsys):
    settings = prod_settings(auth_rate_limit_backend="memory")
    monkeypatch.setattr(cc, "get_settings", lambda: settings)
    rc = cc.main([])
    capsys.readouterr()
    assert rc == 1


def test_main_returns_zero_on_good(monkeypatch, capsys):
    settings = prod_settings()
    monkeypatch.setattr(cc, "get_settings", lambda: settings)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://app.example.com")
    rc = cc.main([])
    capsys.readouterr()
    assert rc == 0
