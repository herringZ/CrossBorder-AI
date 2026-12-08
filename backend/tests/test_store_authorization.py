"""P2.13 店铺授权解析：store_id → 全部授权（应用凭证掩码 + 本店 token 掩码 + usable）。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    OrganizationStatus,
    Platform,
    StoreStatus,
)
from app.models.organization import Organization
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.security.tenant import TenantContext
from app.services.platform_app_credential_service import PlatformApplicationCredentialService
from app.services.store_access_service import StoreAccessService


@pytest.fixture()
def db() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    try:
        yield s
    finally:
        s.close()


def _seed(s: Session) -> tuple[int, int]:
    org = Organization(name="O", slug="o1", status=OrganizationStatus.ACTIVE)
    s.add(org); s.flush()
    store = Store(id=1001, organization_id=org.id, platform=Platform.SHOPEE, name="S",
                  external_store_id="shop-1", status=StoreStatus.AUTHORIZED,
                  auth_method="oauth", auth_status="authorized", token_status="valid")
    s.add(store); s.flush()
    acc = PlatformAccount(id=2001, organization_id=org.id, store_id=store.id, platform=Platform.SHOPEE,
                          account_type=AccountType.SHOP, external_account_id="shop-1",
                          status=AccountStatus.CONNECTED)
    s.add(acc); s.flush()
    s.add(PlatformCredential(id=3001, organization_id=org.id, platform_account_id=acc.id,
                             credential_type=CredentialType.ACCESS_TOKEN,
                             secret_value="access-TOKEN-1234", encryption_key_version=1,
                             status=AccountStatus.CONNECTED, scopes="product,order"))
    s.commit()
    return org.id, store.id


def test_resolve_store_authorization(db: Session) -> None:
    org_id, store_id = _seed(db)
    ctx = TenantContext(organization_id=org_id, user_id=1, role="owner")
    PlatformApplicationCredentialService(db, ctx).upsert(partner_id="123456", app_secret="secret-ABCD")
    db.commit()

    r = StoreAccessService(db, ctx).resolve(store_id)
    assert r is not None
    assert r["store"]["auth_method"] == "oauth" and r["store"]["auth_status"] == "authorized"
    assert r["app_credential"]["configured"] is True
    assert "secret-ABCD" not in str(r)  # 无明文
    assert any(c["credential_type"] == "access_token" for c in r["credentials"])
    assert "access-TOKEN-1234" not in str(r)  # 掩码
    assert r["usable"] is True


def test_resolve_not_usable_without_app_credential(db: Session) -> None:
    org_id, store_id = _seed(db)
    ctx = TenantContext(organization_id=org_id)
    r = StoreAccessService(db, ctx).resolve(store_id)
    assert r is not None
    assert r["app_credential"]["configured"] is False
    assert r["usable"] is False  # 缺应用凭证 -> 不可用


def test_resolve_tenant_isolation(db: Session) -> None:
    org_id, store_id = _seed(db)
    other = TenantContext(organization_id=org_id + 999)
    assert StoreAccessService(db, other).resolve(store_id) is None
