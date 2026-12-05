"""P1-006 OAuth 安全层测试夹具。

- 把 ``platform`` 目录与 ``backend`` 目录加入 sys.path：
  * ``platform``  -> 可 ``import crossborder_oauth``（本包）
  * ``backend``   -> 可 ``import app.*``（复用 P1-003/P1-004 与阶段 0 模型）
- 内存 SQLite + StaticPool；``Base.metadata.create_all`` 建表（含 oauth_states /
  platform_accounts / platform_credentials / organizations / stores / users）。
- 每个测试注入 CREDENTIAL_ENCRYPTION_KEY（真实 Fernet），验证 P1-004 加密接口。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# --- sys.path 装配 ---
_THIS = Path(__file__).resolve()
_PLATFORM_DIR = _THIS.parents[2]          # .../platform
_REPO_ROOT = _THIS.parents[3]             # .../crossborder-ai
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_PLATFORM_DIR), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import app.models  # noqa: E402,F401  注册全部模型
from sqlalchemy import BigInteger, create_engine  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):  # noqa: ANN001, ARG001
    """SQLite 下将 BigInteger 编译为 INTEGER，使主键可自增（MySQL 生产不受影响）。"""
    return "INTEGER"


from app.core import crypto  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models.enums import AccountType, Platform, StoreStatus  # noqa: E402
from app.models.organization import Organization  # noqa: E402
from app.models.platform import PlatformAccount  # noqa: E402
from app.models.store import Store  # noqa: E402

ORG_A = 1
ORG_B = 2
STORE_A = 11
STORE_B = 22
ACCOUNT_A = 100
ACCOUNT_B = 200


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", crypto.generate_encryption_key())
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "unit-test-jwt")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="Store A", external_store_id="shop-a", status=StoreStatus.ACTIVE),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE,
                      name="Store B", external_store_id="shop-b", status=StoreStatus.ACTIVE),
                PlatformAccount(id=ACCOUNT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="shop-a"),
                PlatformAccount(id=ACCOUNT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="shop-b"),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    with Session(engine) as s:
        yield s
