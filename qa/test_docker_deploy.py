"""Docker 部署检查（QA-OWNED）。

静态校验 ``docker-compose.yml`` / ``Dockerfile`` / ``.dockerignore`` 的部署正确性与
最小安全卫生；若本机有 Docker CLI，则额外用 ``docker compose config --quiet``
做一次真实语法校验（不需要 daemon）。启动容器链路需 daemon 与镜像构建，属环境相关，
在报告中如实标注（本机 / 阶段 0 未跑通容器链路）。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
COMPOSE = REPO / "docker-compose.yml"
DOCKERFILE = REPO / "backend" / "Dockerfile"
DOCKERIGNORE = REPO / "backend" / ".dockerignore"


def _compose_text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def test_compose_declares_expected_services() -> None:
    text = _compose_text()
    for svc in ("mysql:", "redis:", "backend:", "worker:"):
        assert svc in text, f"compose 缺少服务 {svc}"
    assert "mysql:8.0" in text
    assert "redis:7-alpine" in text
    assert "mysql_data:" in text, "缺少 mysql 数据卷"


def test_compose_dependency_and_healthchecks() -> None:
    text = _compose_text()
    assert "depends_on:" in text
    assert text.count("condition: service_healthy") >= 2, "backend/worker 应等待依赖 healthy"
    assert text.count("healthcheck:") >= 3, "mysql/redis/backend 均应有 healthcheck"
    assert "uvicorn" in text and "app.main:app" in text
    assert "celery" in text and "app.celery_app.celery_app" in text


def test_dockerfile_non_root_and_python312() -> None:
    df = DOCKERFILE.read_text(encoding="utf-8")
    assert "FROM python:3.12" in df
    assert "USER appuser" in df, "镜像须以非 root 运行"
    assert "EXPOSE 8000" in df
    # 不应以 root 收尾（没有在 USER 之后的 root 切换）
    after = df.split("USER appuser", 1)[1] if "USER appuser" in df else ""
    assert "USER root" not in after


def test_dockerignore_hygiene() -> None:
    di = DOCKERIGNORE.read_text(encoding="utf-8")
    for must in (".env", "__pycache__", ".venv"):
        assert must in di, f".dockerignore 应忽略 {must}"


def test_compose_config_is_valid_if_docker_available() -> None:
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("本机无 docker CLI，跳过 compose 语法实校验")
    try:
        proc = subprocess.run(
            [docker, "compose", "-f", str(COMPOSE), "config", "--quiet"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"docker compose 不可用：{exc}")
    assert proc.returncode == 0, f"docker compose config 失败：{proc.stderr}"


# ---------------- Phase 1：密钥注入与部署卫生 ----------------

ENV_EXAMPLE = REPO / ".env.example"


def test_env_example_documents_required_secrets() -> None:
    """Phase1 fail-closed 使 CREDENTIAL_ENCRYPTION_KEY / LICENSE_CODE_PEPPER / AUTH_JWT_SECRET
    成为启动必需项，.env.example 必须完整列出，供部署者复制。"""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    for key in (
        "CREDENTIAL_ENCRYPTION_KEY",
        "LICENSE_CODE_PEPPER",
        "AUTH_JWT_SECRET",
        "SECURITY_CONFIG_STRICT",
    ):
        assert key in text, f".env.example 缺少 {key}"


def test_compose_requires_security_secrets_failfast() -> None:
    """Phase1 DEP-1 修复校验：compose 必须以 `${VAR:?...}` 显式声明三个必需密钥，
    缺失时 `docker compose config/up` 直接 fail-fast（而非静默缺省导致后端启动崩溃）。"""
    text = _compose_text()
    for key in ("CREDENTIAL_ENCRYPTION_KEY", "LICENSE_CODE_PEPPER", "AUTH_JWT_SECRET"):
        assert f'{key}: "${{{key}:?' in text, f"compose 缺少 {key} 的 fail-fast 引用"
    assert ".env" in text, "compose 应引用 .env 注入密钥"
    # 不得硬编码真实密钥值/占位明文
    assert "change-me-fernet-key" not in text
    assert "change-me-license-pepper" not in text
    assert "change-me-jwt-secret" not in text
