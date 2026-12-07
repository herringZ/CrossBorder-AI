"""P2.6-002-08 QA · 店铺解绑/重授权 + 跨租户 + Store.shop_type 迁移（QA-OWNED）。

复核契约 §1/§6：
- 解绑后凭证 revoked 且**立即不可用**（get_plaintext_internal 抛 CredentialUnusableError）+ 审计；
- 解绑/查询跨租户 403、不存在 404；重授权进入 AUTHORIZING；Idempotency-Key 幂等；
- Migration 0006：已有行升级后 shop_type=unknown、merchant_id NULL、其余不变；downgrade 删列保留数据。
真实 MySQL/Shopee revoke = NOT VERIFIED（SQLite 替身 / Mock）。
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.enums import (
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.jwt import encode_hs256
from app.security.membership import membership_cache
from app.security.tenant import TenantContext
from app.services import idempotency as idem_module
from app.services.idempotency import InMemoryIdempotencyStore
from app.services.platform_credential_service import CredentialUnusableError, PlatformCredentialService

SECRET = "p2-6-qa-life-jwt"
ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2
_cred_seq = {"v": 8000}


@event.listens_for(Session, "before_flush")
def _assign_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_seq["v"] += 1
            obj.id = _cred_seq["v"]


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-qa-life-enc")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-qa-pepper")
    get_settings.cache_clear()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            User(id=USER, email="u@x.com"),
            OrganizationMember(id=1, organization_id=ORG_A, user_id=USER, role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            OrganizationMember(id=2, organization_id=ORG_B, user_id=USER, role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                  external_store_id="sa", status=StoreStatus.AUTHORIZED, shop_type=ShopType.CROSS_BORDER, merchant_id="M-A"),
            Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                  external_store_id="sb", status=StoreStatus.AUTHORIZED),
            PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                            account_type=AccountType.MERCHANT, external_account_id="m-a"),
            PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B, platform=Platform.SHOPEE,
                            account_type=AccountType.MERCHANT, external_account_id="m-b"),
        ])
        s.commit()
    with Session(eng) as s:
        PlatformCredentialService(s, TenantContext(ORG_A, USER, "admin")).save_tokens(
            ACCT_A, access_token="ACCESS-SECRET", refresh_token="REFRESH-SECRET",
            access_expires_in=3600, refresh_expires_in=7200)
        s.commit()
    membership_cache.clear()
    yield eng
    membership_cache.clear()
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(engine):
    idem_store = InMemoryIdempotencyStore()
    idem_module.reset_idempotency_store_for_tests(idem_store)

    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[idem_module.get_idempotency_store] = lambda: idem_store
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    idem_module.reset_idempotency_store_for_tests(None)


def _hdr(org=ORG_A) -> dict:
    now = int(time.time())
    tok = encode_hs256({"sub": str(USER), "org": org, "role": "admin", "iat": now, "exp": now + 600}, SECRET)
    return {"Authorization": f"Bearer {tok}"}


def test_unbind_revokes_and_credential_unusable(engine, client):
    r = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers={**_hdr(ORG_A), "Idempotency-Key": "ub-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unauthorized" and body["credentials_revoked"] >= 2
    assert body["platform_revoke"] == "NOT_VERIFIED"
    with Session(engine) as s:
        for ctype in (CredentialType.ACCESS_TOKEN, CredentialType.REFRESH_TOKEN):
            cred = s.execute(select(PlatformCredential).where(
                PlatformCredential.platform_account_id == ACCT_A,
                PlatformCredential.credential_type == ctype)).scalar_one()
            assert cred.status.value == "revoked"
        with pytest.raises(CredentialUnusableError):
            PlatformCredentialService(s, TenantContext(ORG_A, USER, "admin")).get_plaintext_internal(
                ACCT_A, CredentialType.ACCESS_TOKEN)
        assert "store.unbind" in [a.action for a in s.execute(select(AuditLog)).scalars()]


def test_cross_tenant_and_not_found(client):
    assert client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=_hdr(ORG_B)).status_code == 403
    assert client.get(f"/api/v1/stores/{STORE_A}/authorization", headers=_hdr(ORG_B)).status_code == 403
    assert client.get("/api/v1/stores/99999/authorization", headers=_hdr(ORG_A)).status_code == 404


def test_reauth_and_idempotent_unbind(client):
    h = {**_hdr(ORG_A), "Idempotency-Key": "same-ub"}
    r1 = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=h)
    r2 = client.post(f"/api/v1/stores/{STORE_A}/unbind", headers=h)
    assert r1.status_code == 200 and r1.json() == r2.json()  # 幂等
    re = client.post(f"/api/v1/stores/{STORE_A}/reauth", headers={**_hdr(ORG_A), "Idempotency-Key": "re-1"})
    assert re.status_code == 200 and re.json()["status"] == "authorizing"
    assert re.json()["platform_oauth"] == "NOT_VERIFIED"


# ---------------- Migration 0006（SQLite 替身真实执行 Alembic）----------------

BACKEND_ROOT = Path(__file__).resolve().parents[1] / "backend"


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return cfg


def test_shop_type_metadata_compat():
    table = Base.metadata.tables["stores"]
    assert "shop_type" in table.columns and "merchant_id" in table.columns
    assert table.columns["shop_type"].nullable is False
    assert str(table.columns["shop_type"].server_default.arg) == "unknown"
    assert table.columns["merchant_id"].nullable is True
    idx = {i.name for i in table.indexes}
    assert {"ix_stores_shop_type", "ix_stores_merchant_id"}.issubset(idx)


def test_migration_0006_upgrade_unknown_and_downgrade(tmp_path, monkeypatch: pytest.MonkeyPatch):
    db_file = (tmp_path / "mig.db").as_posix()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    cfg = _alembic_config()

    command.upgrade(cfg, "0005_buyer_pii")
    con = sqlite3.connect(db_file)
    try:
        con.execute("INSERT INTO stores (id, organization_id, platform, name, external_store_id, region, status) "
                    "VALUES (1, 1, 'shopee', 'Legacy', 'legacy-1', 'TW', 'active')")
        con.commit()
    finally:
        con.close()

    command.upgrade(cfg, "head")
    con = sqlite3.connect(db_file)
    try:
        row = con.execute("SELECT name, external_store_id, region, shop_type, merchant_id FROM stores WHERE id=1").fetchone()
        assert row == ("Legacy", "legacy-1", "TW", "unknown", None)  # 升级后 unknown，不猜测
    finally:
        con.close()

    command.downgrade(cfg, "0005_buyer_pii")
    con = sqlite3.connect(db_file)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(stores)")]
        assert "shop_type" not in cols and "merchant_id" not in cols
        assert con.execute("SELECT name FROM stores WHERE id=1").fetchone() == ("Legacy",)
    finally:
        con.close()
    get_settings.cache_clear()
