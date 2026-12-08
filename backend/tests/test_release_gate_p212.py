"""P2.12 发布硬门禁静态/单元测试（SEC-M-01/02/04）。

覆盖：
- **SEC-M-01** nginx：默认 HTTP 边缘含安全响应头 + 反代信任头 + server_tokens off；
  生产 TLS 模板含 `listen 443 ssl` + HTTP→HTTPS 301 跳转 + HSTS + TLS1.2/1.3 + 证书指令。
  （真实域名/证书不在仓库 → 公网 HTTPS = NOT VERIFIED，仅静态校验。）
- **SEC-M-02** 生产关闭 API 文档：`docs_urls_for` 生产为 None；`create_app(prod)` 不注册
  `/docs` `/redoc` `/openapi.json` 且返回 404；开发保留可访问。
- **SEC-M-04** compose 静态：MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD 以 `${VAR:?}` 强制必填，
  无弱默认（rootpass/crossborder），DATABASE_URL 亦用 `${MYSQL_PASSWORD:?}`。
"""
from __future__ import annotations

import pathlib

import pytest
import yaml
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app as dev_app
from app.main import create_app, docs_urls_for

REPO = pathlib.Path(__file__).resolve().parents[2]
NGINX_DEFAULT = REPO / "nginx" / "conf.d" / "default.conf"
NGINX_HTTPS = REPO / "nginx" / "templates" / "https.conf.template"
COMPOSE = REPO / "docker-compose.yml"
RELEASE_GATE = REPO / "docs" / "P2.12_RELEASE_GATE.md"


def _prod_settings(**over) -> Settings:
    base = dict(_env_file=None, app_env="production")
    base.update(over)
    return Settings(**base)


# --------------------------------------------------------------------------- #
# SEC-M-01：nginx TLS / HSTS / 跳转 / 安全头 / 反代信任（静态）
# --------------------------------------------------------------------------- #
def test_nginx_default_has_security_headers_and_proxy_trust():
    text = NGINX_DEFAULT.read_text(encoding="utf-8")
    assert "server_tokens off;" in text
    for header in (
        "X-Content-Type-Options",
        "X-Frame-Options",
        "Referrer-Policy",
        "X-XSS-Protection",
        "Permissions-Policy",
    ):
        assert header in text, f"missing security header {header}"
    # 反代信任：透传真实客户端/协议
    for fwd in ("X-Forwarded-Proto", "X-Forwarded-For", "X-Forwarded-Host"):
        assert fwd in text, f"missing proxy trust header {fwd}"


def test_nginx_default_protects_metrics():
    text = NGINX_DEFAULT.read_text(encoding="utf-8")
    assert "location = /metrics" in text
    # /metrics 边缘返回 404（不对外暴露）
    metric_block = text.split("location = /metrics", 1)[1].split("}", 1)[0]
    assert "return 404" in metric_block


def test_nginx_https_template_tls_hsts_redirect_and_docs_deny():
    text = NGINX_HTTPS.read_text(encoding="utf-8")
    # envsubst 占位
    for ph in ("${SERVER_NAME}", "${TLS_CERT_PATH}", "${TLS_KEY_PATH}"):
        assert ph in text, f"missing template placeholder {ph}"
    # HTTP -> HTTPS 301
    assert "return 301 https://$host$request_uri" in text
    # TLS server + 证书 + 协议
    assert "listen 443 ssl" in text
    assert "ssl_certificate" in text and "ssl_certificate_key" in text
    assert "ssl_protocols" in text and "TLSv1.2" in text and "TLSv1.3" in text
    # HSTS
    assert "Strict-Transport-Security" in text and "max-age=31536000" in text
    # 安全头
    assert "X-Content-Type-Options" in text and "X-Frame-Options" in text
    # SEC-M-02：生产 deny docs/redoc/openapi
    assert "docs|redoc|openapi" in text
    # 反代信任
    assert "X-Forwarded-Proto" in text and "X-Forwarded-Host" in text


# --------------------------------------------------------------------------- #
# SEC-M-02：生产关闭 API 文档
# --------------------------------------------------------------------------- #
def test_docs_urls_production_are_none():
    assert docs_urls_for(_prod_settings()) == {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }


def test_docs_urls_non_production_enabled():
    cfg = docs_urls_for(_prod_settings(app_env="development"))
    assert cfg == {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


def test_create_app_production_disables_docs_routes():
    prod_app = create_app(_prod_settings())
    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None
    paths = {getattr(r, "path", "") for r in prod_app.routes}
    assert "/docs" not in paths
    assert "/redoc" not in paths
    assert "/openapi.json" not in paths
    # 实际 HTTP 行为：/docs 与 /openapi.json 返回 404
    client = TestClient(prod_app)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_dev_app_keeps_docs_available():
    # 模块级 app 在测试环境为 dev -> docs 可用
    assert dev_app.docs_url == "/docs"
    client = TestClient(dev_app)
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


# --------------------------------------------------------------------------- #
# SEC-M-04：compose MySQL 口令强制必填 + 无弱默认
# --------------------------------------------------------------------------- #
def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def test_compose_mysql_passwords_required_no_weak_default():
    data = _compose()
    mysql_env = data["services"]["mysql"]["environment"]
    assert ":?" in str(mysql_env["MYSQL_ROOT_PASSWORD"])
    assert ":?" in str(mysql_env["MYSQL_PASSWORD"])
    # 弱默认值不得存在
    assert "rootpass" not in str(mysql_env["MYSQL_ROOT_PASSWORD"])
    assert "crossborder" not in str(mysql_env["MYSQL_PASSWORD"])
    # 文本层面亦不得残留旧默认写法
    raw = COMPOSE.read_text(encoding="utf-8")
    assert "MYSQL_PASSWORD:-" not in raw
    assert "MYSQL_ROOT_PASSWORD:-" not in raw


def test_compose_database_url_uses_required_mysql_password():
    data = _compose()
    # backend 通过 YAML merge(<<: *backend-env) 继承 DATABASE_URL
    backend_env = data["services"]["backend"]["environment"]
    db_url = str(backend_env["DATABASE_URL"])
    assert "MYSQL_PASSWORD:?" in db_url
    assert "crossborder@" not in db_url  # 不再以弱默认值内联


def test_compose_mysql_healthcheck_uses_required_root_password():
    data = _compose()
    hc = data["services"]["mysql"]["healthcheck"]["test"]
    joined = " ".join(str(x) for x in hc)
    assert "MYSQL_ROOT_PASSWORD:?" in joined
    assert "rootpass" not in joined


# --------------------------------------------------------------------------- #
# 发布门禁文档一致性（说明性，不断言“已验证”）
# --------------------------------------------------------------------------- #
def test_release_gate_document_lists_gates_and_not_verified():
    assert RELEASE_GATE.exists()
    text = RELEASE_GATE.read_text(encoding="utf-8")
    for gate in ("SEC-M-01", "SEC-M-02", "SEC-M-03", "SEC-M-04"):
        assert gate in text
    assert "NOT VERIFIED" in text
