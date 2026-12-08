"""P2.13 平台应用凭证产品化：service 级测试（加密/掩码/租户隔离/解析）。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register all models
from app.db.base import Base
from app.models.enums import AppCredentialMode, Platform
from app.security.tenant import TenantContext
from app.services.platform_app_credential_service import (
    AppCredentialConfigError,
    PlatformApplicationCredentialService,
)


@pytest.fixture()
def db() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def test_upsert_masked_and_encrypted(db: Session) -> None:
    ctx = TenantContext(organization_id=1, user_id=10, role="owner")
    svc = PlatformApplicationCredentialService(db, ctx)
    view = svc.upsert(partner_id="123456", app_secret="super-secret-ABCD", mode=AppCredentialMode.PLATFORM_MANAGED)
    assert view["configured"] is True
    assert view["partner_id"] == "123456"
    assert "super-secret-ABCD" not in str(view)  # 掩码，不含明文
    assert view["app_secret_masked"].endswith("ABCD") or view["app_secret_masked"] == "***"
    assert view["mode"] == AppCredentialMode.PLATFORM_MANAGED.value

    # DB 内为密文（读原始列，非 ORM 解密）
    raw = db.execute(
        __import__("sqlalchemy").text(
            "SELECT app_secret FROM platform_application_credentials WHERE organization_id=1"
        )
    ).scalar_one()
    assert "super-secret-ABCD" not in str(raw)  # 密文

    # resolve 返回明文供 OAuth 使用
    creds = svc.resolve()
    assert creds == (123456, "super-secret-ABCD")


def test_tenant_isolation(db: Session) -> None:
    c1 = TenantContext(organization_id=1)
    c2 = TenantContext(organization_id=2)
    PlatformApplicationCredentialService(db, c1).upsert(partner_id="111", app_secret="s1")
    PlatformApplicationCredentialService(db, c2).upsert(partner_id="222", app_secret="s2")
    assert PlatformApplicationCredentialService(db, c1).resolve()[0] == 111
    assert PlatformApplicationCredentialService(db, c2).resolve()[0] == 222
    # org3 未配置
    c3 = TenantContext(organization_id=3)
    assert PlatformApplicationCredentialService(db, c3).resolve() is None
    assert PlatformApplicationCredentialService(db, c3).masked_view()["configured"] is False


def test_invalid_partner_id_rejected(db: Session) -> None:
    svc = PlatformApplicationCredentialService(db, TenantContext(organization_id=1))
    with pytest.raises(AppCredentialConfigError):
        svc.upsert(partner_id="abc", app_secret="x")
    with pytest.raises(AppCredentialConfigError):
        svc.upsert(partner_id="123", app_secret="")


def test_delete(db: Session) -> None:
    svc = PlatformApplicationCredentialService(db, TenantContext(organization_id=1))
    svc.upsert(partner_id="123", app_secret="s")
    assert svc.delete(Platform.SHOPEE) is True
    assert svc.resolve() is None
