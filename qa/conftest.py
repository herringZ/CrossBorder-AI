"""QA 测试全局配置。

目标：让 ``qa/`` 下的测试可以导入后端 ``app`` 包、``platform/mock`` 签名工具，
以及 Phase1 的平台 OAuth 安全层 ``crossborder_oauth``；并在导入前注入测试用密钥
（避免依赖真实 .env）。

运行前提（需在已安装 backend/requirements-dev.txt 的环境）：
    pip install -r backend/requirements-dev.txt
运行：
    python -m pytest qa -v
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
PLATFORM_ROOT = REPO_ROOT / "platform"
PLATFORM_MOCK = PLATFORM_ROOT / "mock"

for p in (str(BACKEND_ROOT), str(PLATFORM_ROOT), str(PLATFORM_MOCK), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)


@pytest.fixture(autouse=True, scope="session")
def _qa_env() -> None:
    """会话级测试密钥：Fernet 主密钥 + 激活码 pepper + JWT 密钥。

    使用确定性测试口令（非生产密钥），确保透明加密 / 激活码 Hash / 认证
    fail-closed 校验可在 QA 环境中独立验证。具体用例可用 monkeypatch 覆盖。
    """
    os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "qa-test-fernet-key-do-not-use")
    os.environ.setdefault("LICENSE_CODE_PEPPER", "qa-test-pepper")
    os.environ.setdefault("PAIRING_CODE_PEPPER", "qa-test-pairing-pepper")
    os.environ.setdefault("DEVICE_CREDENTIAL_PEPPER", "qa-test-device-credential-pepper")
    os.environ.setdefault("AUTH_JWT_SECRET", "qa-test-jwt-secret-do-not-use")
    try:
        from app.core.config import get_settings

        get_settings.cache_clear()
    except Exception:  # noqa: BLE001 - app 未就绪时其余测试会单独报错
        pass
    yield
