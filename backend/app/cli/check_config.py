"""生产配置自检（`python -m app.cli.check_config`）。

校验 **配置项 / 存在性 / 格式 / 生产安全约束**，且：

- **不连接** 数据库 / Redis / LLM / Shopee（纯配置静态检查，可在 CI/构建期运行）；
- **不输出任何密钥明文**（只报告字段名与「已配置 / 缺失 / 弱」）；
- 生产（``APP_ENV`` 为 production/prod）执行 fail-closed 门禁：
  * 必需密钥齐全且非占位/弱值（JWT 长度与熵、加密密钥非默认）；
  * 禁 Mock LLM Provider（含 ``LLM_ALLOW_MOCK_IN_PRODUCTION`` 必须为 false）；
  * 禁 Mock Shopee 客户端（生产解析为 live，且 Live 凭证齐全）；
  * 禁进程内限流 / 锁 / 令牌吊销 / **LLM 配额**（必须为 redis 后端，键名 ``LLM_QUOTA_BACKEND``）；
  * **MySQL 口令不得为弱/默认值**（DATABASE_URL / MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD，SEC-M-04）；
  * CORS 白名单（禁 ``*``，逐项校验 origin 形状）；
  * ``DEBUG`` 必须关闭、``SECURITY_CONFIG_STRICT`` 必须开启；
  * ``PASSWORD_RESET_RETURN_TOKEN`` 必须关闭。

退出码：存在任何 ``FAIL`` 项 -> 退出码 1；否则 0。``WARN`` 不影响退出码。

用法::

    python -m app.cli.check_config            # 人读表格
    python -m app.cli.check_config --json     # JSON（便于脚本消费）
    python -m app.cli.check_config --quiet    # 只打印 FAIL/WARN 与总结
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from typing import Any, Mapping

from app.core.config import Settings, get_settings

PASS = "PASS"
FAIL = "FAIL"
WARN = "WARN"

_PROD_ENVS = {"production", "prod"}
_STRICT_ENVS = {"production", "prod", "staging", "stage"}
_KNOWN_ENVS = {
    "development",
    "dev",
    "test",
    "testing",
    "staging",
    "stage",
    "production",
    "prod",
}

# 明确的已知弱值（小写匹配，用于生产拒绝默认/示例/弱密钥）。
_WEAK_EXACT = {
    "change-me",
    "changeme",
    "change-me-fernet-key",
    "change-me-jwt-secret",
    "change-me-license-pepper",
    "change-me-pairing-code-pepper",
    "change-me-device-credential-pepper",
    "secret",
    "password",
    "dev",
    "dev-secret",
    "test",
    "test-secret",
    "example",
    "placeholder",
}
_WEAK_HINTS = ("change-me", "changeme", "placeholder", "example", "your-", "default-")

# SEC-M-04：MySQL 口令已知弱/默认值（小写匹配）。生产禁止用于 DATABASE_URL / MYSQL_PASSWORD /
# MYSQL_ROOT_PASSWORD（compose 亦以 ${VAR:?} 强制必填）。
_MYSQL_WEAK = {
    "crossborder",
    "rootpass",
    "root",
    "password",
    "pass",
    "mysql",
    "123456",
    "changeme",
    "change-me-root",
    "change-me-app",
    "example",
    "test",
    "dev",
}

# 密钥字段 -> 环境变量名（仅用于提示，绝不含值）。
_SECRET_FIELDS = {
    "credential_encryption_key": "CREDENTIAL_ENCRYPTION_KEY",
    "license_code_pepper": "LICENSE_CODE_PEPPER",
    "auth_jwt_secret": "AUTH_JWT_SECRET",
    "pairing_code_pepper": "PAIRING_CODE_PEPPER",
    "device_credential_pepper": "DEVICE_CREDENTIAL_PEPPER",
}


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _norm_env(value: str | None) -> str:
    return str(value or "development").strip().lower()


def _is_placeholder(value: str | None) -> bool:
    if value is None or not str(value).strip():
        return True
    lowered = str(value).strip().lower()
    if lowered in _WEAK_EXACT:
        return True
    return any(hint in lowered for hint in _WEAK_HINTS)


def _add(checks: list[Check], name: str, ok: bool, detail_ok: str, detail_bad: str,
         *, severity: str = FAIL) -> None:
    """按布尔结果追加一条检查（severity 决定失败时的等级 FAIL/WARN）。"""
    if ok:
        checks.append(Check(name, PASS, detail_ok))
    else:
        checks.append(Check(name, severity, detail_bad))


# --------------------------------------------------------------------------- #
# 各项检查
# --------------------------------------------------------------------------- #
def _check_app_env(settings: Settings) -> Check:
    raw = _norm_env(settings.app_env)
    if raw in _KNOWN_ENVS:
        return Check("app_env", PASS, f"APP_ENV={raw}")
    return Check(
        "app_env",
        FAIL,
        f"APP_ENV={raw!r} 非法；允许 development|dev / test|testing / staging|stage / production|prod",
    )


def _check_required_secrets(settings: Settings, strict: bool) -> list[Check]:
    checks: list[Check] = []
    for field, env_name in _SECRET_FIELDS.items():
        present = bool(getattr(settings, field, None))
        if present:
            checks.append(Check(f"secret:{env_name}", PASS, "已配置"))
        elif strict:
            checks.append(
                Check(f"secret:{env_name}", FAIL, "缺失（SECURITY_CONFIG_STRICT=true 时启动会 fail-closed 拒绝）")
            )
        else:
            checks.append(Check(f"secret:{env_name}", WARN, "缺失（SECURITY_CONFIG_STRICT=false，仅限本地/测试）"))
    return checks


def _check_secret_strength(settings: Settings, strict_env: bool, prod: bool) -> list[Check]:
    """占位/弱密钥检查：生产（及 staging）为 FAIL，dev/test 为 WARN。"""
    checks: list[Check] = []
    severity = FAIL if strict_env else WARN
    for field, env_name in _SECRET_FIELDS.items():
        value = getattr(settings, field, None)
        if not value:
            continue  # 缺失已由 required 检查覆盖
        if _is_placeholder(value):
            checks.append(
                Check(f"strength:{env_name}", severity, "检测到占位/默认值（生产必须替换为高熵密钥）")
            )
        else:
            checks.append(Check(f"strength:{env_name}", PASS, "非占位值"))
    # JWT 熵下限（生产 HS256 建议 ≥ 32 字符）
    jwt = getattr(settings, "auth_jwt_secret", None)
    if jwt and not _is_placeholder(jwt):
        if len(str(jwt)) < 32:
            checks.append(
                Check("strength:AUTH_JWT_SECRET:length", FAIL if prod else WARN,
                      f"AUTH_JWT_SECRET 长度 {len(str(jwt))} < 32，熵不足")
            )
        else:
            checks.append(Check("strength:AUTH_JWT_SECRET:length", PASS, "长度 >= 32"))
    return checks


def _check_urls(settings: Settings, prod: bool) -> list[Check]:
    checks: list[Check] = []
    db = str(settings.database_url or "")
    if db.startswith("mysql+pymysql://") or db.startswith("mysql://"):
        checks.append(Check("url:DATABASE_URL", PASS, "MySQL 驱动"))
    else:
        checks.append(Check("url:DATABASE_URL", FAIL if prod else WARN,
                            "DATABASE_URL 非 MySQL（应为 mysql+pymysql://...）"))
    rds = str(settings.redis_url or "")
    if rds.startswith("redis://") or rds.startswith("rediss://"):
        checks.append(Check("url:REDIS_URL", PASS, "redis scheme"))
    else:
        checks.append(Check("url:REDIS_URL", FAIL if prod else WARN,
                            "REDIS_URL 非 redis:// 或 rediss://"))
    return checks


def _check_mysql_credentials(
    settings: Settings, environ: Mapping[str, str], prod: bool
) -> list[Check]:
    """SEC-M-04：生产拒绝弱/默认 MySQL 口令（DATABASE_URL / MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD）。

    仅静态检查（不连接数据库）；不打印任何口令明文，只列出「命中的字段名」。
    compose 已用 ``${MYSQL_PASSWORD:?}`` 强制必填，本检查负责拒绝弱默认值。
    """
    from urllib.parse import urlparse

    severity = FAIL if prod else WARN
    weak_sources: list[str] = []

    # 1) DATABASE_URL 内嵌口令（应用运行总会拿到 DATABASE_URL）
    db = str(settings.database_url or "")
    db_pwd: str | None = None
    try:
        db_pwd = urlparse(db).password
    except Exception:  # noqa: BLE001 - 解析失败交由 _check_urls 负责
        db_pwd = None
    if db_pwd and (_is_placeholder(db_pwd) or db_pwd.strip().lower() in _MYSQL_WEAK):
        weak_sources.append("DATABASE_URL")

    # 2) 显式注入的 MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD（部署环境变量文件）
    for env_name in ("MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD"):
        value = str(environ.get(env_name) or "").strip()
        if value and (_is_placeholder(value) or value.lower() in _MYSQL_WEAK):
            weak_sources.append(env_name)

    if weak_sources:
        return [Check(
            "db:mysql_password", severity,
            f"检测到弱/默认 MySQL 口令来源：{', '.join(weak_sources)}（生产必须强口令，禁 rootpass/crossborder/change-me 等）",
        )]
    return [Check("db:mysql_password", PASS, "未检测到弱默认 MySQL 口令")]


def _check_distributed_backends(settings: Settings, prod: bool, strict_env: bool) -> list[Check]:
    """禁进程内限流/锁/吊销：生产必须 redis。"""
    checks: list[Check] = []
    severity = FAIL if prod else (WARN if strict_env else WARN)

    def _backend_check(field: str, env_name: str, allowed: tuple[str, ...]) -> None:
        raw = str(getattr(settings, field, "") or "memory").strip().lower()
        if raw in allowed:
            checks.append(Check(f"backend:{env_name}", PASS, f"={raw}"))
        else:
            checks.append(Check(
                f"backend:{env_name}", severity,
                f"={raw}（生产禁用进程内实现，应为 {'|'.join(allowed)}）",
            ))

    _backend_check("auth_rate_limit_backend", "AUTH_RATE_LIMIT_BACKEND", ("redis",))
    _backend_check("sync_lock_backend", "SYNC_LOCK_BACKEND", ("redis",))
    _backend_check("token_revocation_backend", "TOKEN_REVOCATION_BACKEND", ("redis",))

    # LLM 成本配额后端（SEC-M-03，键名修正：USAGE_LEDGER_BACKEND -> LLM_QUOTA_BACKEND）。
    # 生产强制 redis（原子配额），禁进程内单例；非生产允许 memory（WARN 提示）。
    _backend_check("llm_quota_backend", "LLM_QUOTA_BACKEND", ("redis",))
    return checks


def _check_llm(settings: Settings, prod: bool, strict_env: bool) -> list[Check]:
    checks: list[Check] = []
    enabled = bool(getattr(settings, "llm_enabled", False))
    allow_mock = bool(getattr(settings, "llm_allow_mock_in_production", False))
    severity = FAIL if prod else (WARN if strict_env else WARN)

    if prod and allow_mock:
        checks.append(Check("llm:LLM_ALLOW_MOCK_IN_PRODUCTION", FAIL,
                            "生产环境 LLM_ALLOW_MOCK_IN_PRODUCTION 必须为 false"))

    if not enabled:
        checks.append(Check("llm:enabled", PASS, "LLM_ENABLED=false（AI 关闭，不影响只读业务）"))
        return checks

    # 复用既有 provider 装配逻辑（不联网），捕获异常并避免泄露密钥。
    try:
        from app.ai.config import configs_from_settings

        configs = configs_from_settings(settings)
    except Exception as exc:  # noqa: BLE001 - 统一降级为配置错误，不打印值
        checks.append(Check("llm:providers", FAIL if prod else WARN,
                            f"LLM provider 配置装配失败：{type(exc).__name__}（检查 LLM_PROVIDERS / base_url / model）"))
        return checks

    mock_names: list[str] = []
    missing_key: list[str] = []
    for cfg in configs:
        ptype = getattr(cfg, "provider_type", "mock")
        name = getattr(cfg, "name", "default")
        if ptype == "mock":
            mock_names.append(str(name))
        elif getattr(cfg, "requires_api_key", False) and not cfg.has_api_key():
            missing_key.append(str(name))

    if mock_names:
        checks.append(Check("llm:no_mock", severity,
                            f"存在 Mock provider（{', '.join(mock_names)}）；生产禁用 Mock，请配置真实 provider"))
    else:
        checks.append(Check("llm:no_mock", PASS, "无 Mock provider"))

    if missing_key:
        checks.append(Check("llm:api_key", FAIL if prod else WARN,
                            f"以下非 Mock provider 缺少 API Key：{', '.join(missing_key)}"))
    else:
        checks.append(Check("llm:api_key", PASS, "非 Mock provider 均已配置 API Key"))
    return checks


def _check_shopee(settings: Settings, prod: bool, strict_env: bool) -> list[Check]:
    checks: list[Check] = []
    severity = FAIL if prod else (WARN if strict_env else WARN)
    try:
        from app.adapters.platforms.shopee.factory import (
            ShopeeClientMode,
            resolve_shopee_client_mode,
            validate_live_config,
        )

        mode = resolve_shopee_client_mode(settings)
    except Exception as exc:  # noqa: BLE001 - 例如生产显式 mock -> ShopeeClientModeError
        checks.append(Check("shopee:mode", FAIL if prod else WARN,
                            f"Shopee 客户端模式非法：{type(exc).__name__}（生产禁 Mock）"))
        return checks

    if getattr(mode, "value", str(mode)) == "mock":
        checks.append(Check("shopee:mode", severity,
                            "Shopee 客户端为 mock（生产禁 Mock，应配置 live 与真实凭证）"))
        return checks

    checks.append(Check("shopee:mode", PASS, "live"))
    try:
        summary = validate_live_config(settings)
        checks.append(Check("shopee:live_config", PASS,
                            f"Live 配置齐全（environment={summary.get('environment')}, region={summary.get('region')}）"))
    except Exception as exc:  # noqa: BLE001 - 缺 partner id/key
        checks.append(Check("shopee:live_config", FAIL if prod else WARN,
                            f"Live 配置不完整：{type(exc).__name__}（需 SHOPEE_PARTNER_ID / SHOPEE_PARTNER_KEY）"))
    return checks


def _check_cors(settings: Settings, environ: Mapping[str, str], prod: bool) -> Check:
    from urllib.parse import urlparse

    raw = (environ.get("CORS_ALLOWED_ORIGINS") or "").strip()
    if not raw:
        if prod:
            # 生产默认同域（经 nginx 反代），无跨域需求；显式告警提示如需跨域须配置白名单。
            return Check("cors:allowed_origins", WARN,
                         "未配置（默认同域部署；如需跨域请设置 CORS_ALLOWED_ORIGINS 为逗号分隔的明确 origin，禁 *）")
        return Check("cors:allowed_origins", PASS, "未配置（开发环境可同域）")
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    if "*" in origins:
        return Check("cors:allowed_origins", FAIL, "生产禁止 CORS 通配 '*'（必须为明确白名单）") if prod \
            else Check("cors:allowed_origins", WARN, "包含通配 '*'（生产禁止）")
    bad = []
    for o in origins:
        parsed = urlparse(o)
        # 只允许 scheme://host[:port]，无 userinfo/path/query/fragment。
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or parsed.path not in ("", "/")
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            bad.append(o)
    if bad:
        return Check("cors:allowed_origins", FAIL if prod else WARN,
                     f"非法 origin（应为 scheme://host[:port]，无路径）：{', '.join(bad)}")
    return Check("cors:allowed_origins", PASS, f"{len(origins)} 个白名单 origin")


def _check_runtime_flags(settings: Settings, prod: bool, strict_env: bool) -> list[Check]:
    checks: list[Check] = []
    severity = FAIL if prod else WARN
    if bool(getattr(settings, "debug", False)):
        checks.append(Check("flag:DEBUG", severity, "生产 DEBUG 必须为 false"))
    else:
        checks.append(Check("flag:DEBUG", PASS, "DEBUG=false"))
    if not bool(getattr(settings, "security_config_strict", True)):
        checks.append(Check("flag:SECURITY_CONFIG_STRICT", severity,
                            "生产 SECURITY_CONFIG_STRICT 必须为 true（否则跳过启动期密钥校验）"))
    else:
        checks.append(Check("flag:SECURITY_CONFIG_STRICT", PASS, "严格校验已开启"))
    if bool(getattr(settings, "password_reset_return_token", False)):
        checks.append(Check("flag:PASSWORD_RESET_RETURN_TOKEN", severity,
                            "生产禁止回传明文重置令牌（必须 false）"))
    else:
        checks.append(Check("flag:PASSWORD_RESET_RETURN_TOKEN", PASS, "不回传重置令牌"))
    return checks


# --------------------------------------------------------------------------- #
# 聚合
# --------------------------------------------------------------------------- #
def run_config_checks(
    settings: Settings,
    *,
    environ: Mapping[str, str] | None = None,
) -> list[Check]:
    """执行全部配置检查并返回有序结果列表（纯静态，无外部连接）。"""
    environ = environ if environ is not None else os.environ
    app_env = _norm_env(settings.app_env)
    prod = app_env in _PROD_ENVS
    strict_env = app_env in _STRICT_ENVS
    strict = bool(getattr(settings, "security_config_strict", True))

    checks: list[Check] = []
    checks.append(_check_app_env(settings))
    checks.extend(_check_required_secrets(settings, strict))
    checks.extend(_check_secret_strength(settings, strict_env, prod))
    checks.extend(_check_urls(settings, prod))
    checks.extend(_check_mysql_credentials(settings, environ, prod))
    checks.extend(_check_distributed_backends(settings, prod, strict_env))
    checks.extend(_check_llm(settings, prod, strict_env))
    checks.extend(_check_shopee(settings, prod, strict_env))
    checks.append(_check_cors(settings, environ, prod))
    checks.extend(_check_runtime_flags(settings, prod, strict_env))
    return checks


def _summary(checks: list[Check]) -> dict[str, int]:
    out = {PASS: 0, WARN: 0, FAIL: 0}
    for c in checks:
        out[c.status] = out.get(c.status, 0) + 1
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    quiet = "--quiet" in argv

    try:
        settings = get_settings()
    except Exception as exc:  # noqa: BLE001 - 配置无法解析也视为配置失败
        msg = f"无法解析配置（Settings 初始化失败）：{type(exc).__name__}"
        if as_json:
            print(json.dumps({"result": "FAIL", "error": msg, "checks": []}, ensure_ascii=False))
        else:
            print(f"[check_config] FAIL: {msg}")
        return 1

    checks = run_config_checks(settings)
    summary = _summary(checks)
    failed = summary.get(FAIL, 0)
    result = "PASS" if failed == 0 else "FAIL"

    if as_json:
        print(json.dumps(
            {"result": result, "app_env": _norm_env(settings.app_env),
             "summary": summary, "checks": [c.as_dict() for c in checks]},
            ensure_ascii=False, indent=2,
        ))
        return 0 if failed == 0 else 1

    print(f"[check_config] APP_ENV={_norm_env(settings.app_env)}")
    for c in checks:
        if quiet and c.status == PASS:
            continue
        detail = f" :: {c.detail}" if c.detail else ""
        print(f"[{c.status}] {c.name}{detail}")
    print(
        f"[check_config] RESULT: {result} "
        f"(pass={summary.get(PASS, 0)}, warn={summary.get(WARN, 0)}, fail={summary.get(FAIL, 0)})"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "Check", "PASS", "FAIL", "WARN", "run_config_checks", "main",
]
