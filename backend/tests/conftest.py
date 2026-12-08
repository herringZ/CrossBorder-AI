"""pytest 全局配置：确保 backend 根目录可导入 app 包。"""
from __future__ import annotations

import os
import sys

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

# P2.7-001：为全部测试提供身份 HMAC pepper 默认值。
# 这些 pepper 是启动期 fail-closed 必需项（见 app/core/security_checks.py）；
# 缺失会导致 TestClient 触发 lifespan 时拒绝启动。需要验证“缺失即失败”的测试可自行 delenv。
os.environ.setdefault("PAIRING_CODE_PEPPER", "unit-test-pairing-code-pepper")
os.environ.setdefault("DEVICE_CREDENTIAL_PEPPER", "unit-test-device-credential-pepper")
# P2.13：为加密列提供确定性测试主密钥（避免依赖外部 .env）
os.environ.setdefault(
    "CREDENTIAL_ENCRYPTION_KEY",
    "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
)

