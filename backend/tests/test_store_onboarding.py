"""P2.13 店铺接入 Onboarding：选平台 + 输入授权凭证 → 建店铺/账号/加密凭证。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models.enums import OrganizationStatus, ShopType
from app.models.organization import Organization
from app.models.store import Store
from app.security.tenant import TenantContext
from app.services.store_access_service import StoreAccessService
from app.services.store_onboarding_service import StoreOnboardingError, StoreOnboardingService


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


def _ctx(db: Session) -> TenantContext:
    org = Organization(name="O", slug="o1", status=OrganizationStatus.ACTIVE)
    db.add(org); db.flush(); db.commit()
    return TenantContext(organization_id=org.id, user_id=1, role="owner")


def test_onboard_access_token_creates_store_and_encrypted_credential(db: Session) -> None:
    ctx = _ctx(db)
    res = StoreOnboardingService(db, ctx).onboard(
        platform="shopee", name="My Shop", external_store_id="90001",
        region="SG", shop_type=ShopType.LOCAL,
        credential_type="access_token", credential="access-TOKEN-abcd",
    )
    assert res["store_id"] and res["auth_method"] == "access_token"
    assert res["credential_type"] == "access_token"
    st = db.get(Store, res["store_id"])
    assert st is not None and st.auth_status == "authorized"
    # 授权全貌：拿到店铺即拿到授权（凭证掩码，无明文；usable=True）
    view = StoreAccessService(db, ctx).resolve(res["store_id"])
    assert view["usable"] is True
    assert "access-TOKEN-abcd" not in str(view)


def test_onboard_api_key_and_idempotent_update(db: Session) -> None:
    ctx = _ctx(db)
    svc = StoreOnboardingService(db, ctx)
    r1 = svc.onboard(platform="shopee", name="S", external_store_id="90002",
                     credential_type="api_key", credential="apikey-1")
    r2 = svc.onboard(platform="shopee", name="S2", external_store_id="90002",
                     credential_type="api_key", credential="apikey-2")
    assert r1["store_id"] == r2["store_id"]  # 同店更新，不重复
    stores = db.query(Store).filter_by(external_store_id="90002").all()
    assert len(stores) == 1
    assert db.get(Store, r2["store_id"]).name == "S2"


def test_onboard_empty_credential_rejected(db: Session) -> None:
    ctx = _ctx(db)
    with pytest.raises(StoreOnboardingError):
        StoreOnboardingService(db, ctx).onboard(
            platform="shopee", name="S", external_store_id="90003",
            credential_type="access_token", credential="  ")
