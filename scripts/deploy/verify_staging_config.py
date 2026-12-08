#!/usr/bin/env python3
"""P2.12.1-04/05 —— Staging / 生产 部署配置「静态」校验（无需 Docker）。

用途：对 P2.12.1 TASK-04/05 的**配置层**验收做真实的静态断言，输出 PASS/FAIL：
  - compose 禁明文密码：核心 compose 不写真实 Secret，缺必需密钥即 ``${VAR:?}`` 编排层报错；
  - ``${VAR:?}`` fail-closed：backend/worker/beat/migrate 必需密钥 + mysql 口令均用 ``:?``；
  - 生产禁 Mock：prod overlay 强制 APP_ENV=production 且 LLM_ALLOW_MOCK_IN_PRODUCTION=false；
  - docs 关闭：后端生产 docs_url=None（main.docs_urls_for）+ 边缘 HTTPS 模板 deny /docs,/redoc,/openapi.json；
  - TLS：HTTP→HTTPS 301、TLSv1.2/1.3、HSTS、安全响应头、反代信任头（nginx/templates/https.conf.template）。

重要：本脚本只校验**配置文件内容**（真实可复跑）；它**不**代表容器真实运行。
容器 ``config/build/up/ps/logs/down``、健康、迁移、连接、卷持久化等运行时行为
需在具备 Docker 的主机执行 ``scripts/deploy/verify_compose.ps1`` / ``deploy_staging.sh``；
本机无 Docker 时那部分一律 NOT VERIFIED（见 docs/reports/P2.12.1/P2.12.1_DOCKER_VALIDATION.md）。

用法：python scripts/deploy/verify_staging_config.py   （exit 0 = 全部 PASS）
"""
from __future__ import annotations

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
PROD = REPO / "scripts" / "deploy" / "docker-compose.prod.yml"
NGINX_HTTP = REPO / "nginx" / "conf.d" / "default.conf"
NGINX_TLS = REPO / "nginx" / "templates" / "https.conf.template"
BACKEND_MAIN = REPO / "backend" / "app" / "main.py"
ENV_PROD = REPO / "scripts" / "deploy" / "env.production.example"

REQUIRED_SECRET_KEYS = [
    "CREDENTIAL_ENCRYPTION_KEY",
    "LICENSE_CODE_PEPPER",
    "AUTH_JWT_SECRET",
    "PAIRING_CODE_PEPPER",
    "DEVICE_CREDENTIAL_PEPPER",
]
WEAK_HINTS = ("change-me", "changeme", "placeholder", "example", "your-", "rootpass", "123456")

results: list[tuple[str, str, str]] = []  # (status, name, detail)


def check(ok: bool, name: str, detail: str) -> None:
    results.append(("PASS" if ok else "FAIL", name, detail))


def env_map(svc: dict) -> dict[str, str]:
    env = svc.get("environment") or {}
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}
    out: dict[str, str] = {}
    if isinstance(env, list):
        for item in env:
            k, _, v = str(item).partition("=")
            out[k] = v
    return out


def main() -> None:
    for p in (COMPOSE, PROD, NGINX_HTTP, NGINX_TLS, BACKEND_MAIN, ENV_PROD):
        if not p.exists():
            print(f"[verify_staging_config] MISSING required file: {p}")
            sys.exit(1)

    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8")) or {}
    prod = yaml.safe_load(PROD.read_text(encoding="utf-8")) or {}
    services = compose.get("services") or {}
    prod_services = prod.get("services") or {}

    # ---- 1) 禁明文密码：核心 compose 无硬编码弱口令 / 无长字面量密钥 ----
    plain: list[str] = []
    for name, svc in services.items():
        for k, v in env_map(svc or {}).items():
            s = str(v)
            if "$" in s or s in ("true", "false") or s.replace(".", "", 1).isdigit():
                continue
            low = s.lower()
            if any(h in low for h in WEAK_HINTS) or len(s) >= 40:
                plain.append(f"{name}.{k}={s[:12]}...")
    check(not plain, "compose 禁明文密码/无硬编码弱口令",
          "无硬编码弱口令/长字面量密钥" if not plain else f"疑似明文: {plain}")

    # ---- 2) ${VAR:?} fail-closed：必需密钥 + mysql 口令 ----
    problems: list[str] = []
    for name in ("backend", "worker", "beat", "migrate"):
        env = env_map(services.get(name) or {})
        for key in REQUIRED_SECRET_KEYS:
            if key not in env:
                problems.append(f"{name} 缺 {key}")
            elif ":?" not in str(env[key]):
                problems.append(f"{name}.{key} 未用 ${{VAR:?}}")
    mysql_env = env_map(services.get("mysql") or {})
    for key in ("MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD"):
        if ":?" not in str(mysql_env.get(key, "")):
            problems.append(f"mysql.{key} 未用 ${{VAR:?}}")
    # DATABASE_URL 里 MYSQL_PASSWORD 也应 :?
    be_db = str(env_map(services.get("backend") or {}).get("DATABASE_URL", ""))
    if "MYSQL_PASSWORD:?" not in be_db:
        problems.append("backend.DATABASE_URL 未用 ${MYSQL_PASSWORD:?}")
    check(not problems, "必需密钥/口令全部 ${VAR:?} fail-closed",
          "所有必需密钥与 MySQL 口令均 fail-closed" if not problems else "; ".join(problems))

    # ---- 3) 生产禁 Mock + 分布式后端强制 redis（prod overlay）----
    probs3: list[str] = []
    for name in ("backend", "worker", "beat", "migrate"):
        e = env_map(prod_services.get(name) or {})
        if e.get("APP_ENV") != "production":
            probs3.append(f"{name}.APP_ENV!=production")
        for k in ("AUTH_RATE_LIMIT_BACKEND", "SYNC_LOCK_BACKEND", "TOKEN_REVOCATION_BACKEND"):
            if e.get(k) != "redis":
                probs3.append(f"{name}.{k}!=redis")
        if e.get("SECURITY_CONFIG_STRICT") != "true":
            probs3.append(f"{name}.SECURITY_CONFIG_STRICT!=true")
    for name in ("backend", "worker", "beat"):
        e = env_map(prod_services.get(name) or {})
        if str(e.get("LLM_ALLOW_MOCK_IN_PRODUCTION", "")).lower() != "false":
            probs3.append(f"{name}.LLM_ALLOW_MOCK_IN_PRODUCTION!=false")
    check(not probs3, "prod overlay 强制 production + redis + 禁 mock",
          "APP_ENV=production / *BACKEND=redis / LLM_ALLOW_MOCK_IN_PRODUCTION=false 全通过"
          if not probs3 else "; ".join(probs3))

    # ---- 3b) env.production.example 不启用 mock（Shopee live / LLM 真实 provider）----
    envp = ENV_PROD.read_text(encoding="utf-8")
    prod_ok = (
        re.search(r"(?m)^SHOPEE_CLIENT_MODE=live\b", envp) is not None
        and re.search(r"(?m)^LLM_ALLOW_MOCK_IN_PRODUCTION=false\b", envp) is not None
        and re.search(r"(?m)^LLM_PROVIDER_TYPE=(?!mock)\S+", envp) is not None
    )
    check(prod_ok, "env.production.example 真实依赖（禁 mock）",
          "SHOPEE_CLIENT_MODE=live；LLM_ALLOW_MOCK_IN_PRODUCTION=false；LLM_PROVIDER_TYPE 非 mock")

    # ---- 4) docs 关闭（后端生产 + 边缘 TLS 模板）----
    main_src = BACKEND_MAIN.read_text(encoding="utf-8")
    backend_docs_off = (
        'docs_urls_for' in main_src
        and '"docs_url": None' in main_src
        and 'redoc_url": None' in main_src
        and 'openapi_url": None' in main_src
    )
    tls_src = NGINX_TLS.read_text(encoding="utf-8")
    nginx_docs_deny = re.search(r"location ~ \^/\(docs\|redoc\|openapi\\\.json\)\s*\{[^}]*return 404", tls_src) is not None
    check(backend_docs_off and nginx_docs_deny, "生产关闭 /docs /redoc /openapi.json",
          "后端 docs_url=None（main.docs_urls_for）+ HTTPS 模板 deny docs(404)"
          if (backend_docs_off and nginx_docs_deny)
          else f"backend_docs_off={backend_docs_off}, nginx_docs_deny={nginx_docs_deny}")

    # ---- 5) TLS / 安全头 / 反代信任（nginx/templates/https.conf.template）----
    tls_checks = {
        "HTTP→HTTPS 301": re.search(r"listen 80;[\s\S]*?return 301 https://\$host\$request_uri;", tls_src) is not None,
        "TLSv1.2/1.3": re.search(r"ssl_protocols\s+TLSv1\.2\s+TLSv1\.3;", tls_src) is not None,
        "TLS 证书占位": ("ssl_certificate     ${TLS_CERT_PATH}" in tls_src and "ssl_certificate_key ${TLS_KEY_PATH}" in tls_src),
        "HSTS": re.search(r'add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;', tls_src) is not None,
        "X-Content-Type-Options": "add_header X-Content-Type-Options nosniff always;" in tls_src,
        "X-Frame-Options": "add_header X-Frame-Options SAMEORIGIN always;" in tls_src,
        "Referrer-Policy": "add_header Referrer-Policy strict-origin-when-cross-origin always;" in tls_src,
        "Permissions-Policy": "add_header Permissions-Policy" in tls_src,
        "反代信任 X-Forwarded-Proto": "proxy_set_header X-Forwarded-Proto $scheme;" in tls_src,
        "server_tokens off": "server_tokens off;" in tls_src,
    }
    missing_tls = [k for k, ok in tls_checks.items() if not ok]
    check(not missing_tls, "nginx TLS 模板（301/TLS1.2-1.3/HSTS/安全头/反代）",
          f"{len(tls_checks)} 项全部命中" if not missing_tls else f"缺: {missing_tls}")

    # ---- 6) 非生产 HTTP 入口保留安全头（SEC-M-01）----
    http_src = NGINX_HTTP.read_text(encoding="utf-8")
    http_headers_ok = all(
        h in http_src
        for h in (
            "add_header X-Content-Type-Options nosniff always;",
            "add_header X-Frame-Options SAMEORIGIN always;",
            "add_header Referrer-Policy strict-origin-when-cross-origin always;",
        )
    )
    check(http_headers_ok, "非生产 HTTP 入口安全响应头",
          "X-Content-Type-Options / X-Frame-Options / Referrer-Policy 均存在"
          if http_headers_ok else "缺少基础安全头")

    # ---- 输出 ----
    print("[verify_staging_config] P2.12.1-04/05 配置静态校验（无需 Docker）")
    fails = 0
    for status, name, detail in results:
        if status == "FAIL":
            fails += 1
        print(f"  [{status}] {name} — {detail}")
    if fails:
        print(f"\n[verify_staging_config] RESULT: FAIL ({fails} 项)")
        sys.exit(1)
    print(f"\n[verify_staging_config] RESULT: PASS — {len(results)} 项静态断言全部通过"
          "（仅配置层；容器真实运行 = 需 Docker，见 DOCKER_VALIDATION 报告）")


if __name__ == "__main__":
    main()
