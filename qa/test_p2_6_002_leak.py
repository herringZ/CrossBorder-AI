"""P2.6-002-08 QA · Secret/Token 泄露扫描（QA-OWNED）。

复核契约 §7「响应/日志不含 token/secret；错误不泄露内部细节」：
- PlatformCredentialService DTO / safe_summary 仅掩码，无明文；库内密文；
- 日志脱敏过滤器抹除 token 明文；
- 错误信息不含 token/secret 明文；
- 平台级 Partner 凭证掩码无明文。
"""
from __future__ import annotations

import io
import json
import logging

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.core.redaction import REDACTED, SecretRedactionFilter
from app.db.base import Base
from app.models.enums import AccountType, AccountStatus, CredentialType, Platform, StoreStatus
from app.models.organization import Organization
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.tenant import TenantAccessError, TenantContext
from app.services.platform_app_credentials import PlatformAppCredentialService
from app.services.platform_credential_service import (
    InvalidCredentialStatusTransition,
    PlatformCredentialService,
)

ORG_A, ORG_B = 1, 2
STORE_A = 101
ACCT_A = 1
_cred_seq = {"v": 6500}


@event.listens_for(Session, "before_flush")
def _assign_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_seq["v"] += 1
            obj.id = _cred_seq["v"]


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-qa-leak-enc")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-qa-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "p2-6-qa-leak-jwt")
    get_settings.cache_clear()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            User(id=7, email="u@x.com"),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                  external_store_id="sa", status=StoreStatus.AUTHORIZED),
            PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A, platform=Platform.SHOPEE,
                            account_type=AccountType.MERCHANT, external_account_id="m-a"),
        ])
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


def _ctx(org=ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=7, role="admin")


def test_credential_dto_and_summary_no_plaintext(engine):
    with Session(engine) as s:
        svc = PlatformCredentialService(s, _ctx())
        svc.save_tokens(ACCT_A, access_token="SECRET-ACCESS-1", refresh_token="SECRET-REFRESH-1",
                        access_expires_in=3600, refresh_expires_in=7200)
        s.commit()
        raw = s.execute(text("SELECT secret_value FROM platform_credentials WHERE platform_account_id=:a AND credential_type='access_token'"),
                        {"a": ACCT_A}).scalar_one()
        assert "SECRET-ACCESS-1" not in str(raw)  # 库内密文
        dumped = json.dumps([d.as_dict() for d in svc.get_status(ACCT_A)])
        summary = json.dumps(svc.safe_summary(ACCT_A))
        for blob in (dumped, summary):
            assert "SECRET-ACCESS-1" not in blob and "SECRET-REFRESH-1" not in blob
        assert all(d.masked_value.startswith("***") for d in svc.get_status(ACCT_A))


def test_log_redaction_masks_token():
    flt = SecretRedactionFilter(["TOKEN-PLAINTEXT-XYZ"])
    rec = logging.LogRecord("qa", logging.INFO, __file__, 1, "token=%s", ("TOKEN-PLAINTEXT-XYZ",), None)
    flt.filter(rec)
    assert "TOKEN-PLAINTEXT-XYZ" not in rec.getMessage() and REDACTED in rec.getMessage()


def test_error_messages_no_secret(engine):
    with Session(engine) as s:
        svc = PlatformCredentialService(s, _ctx())
        svc.save_tokens(ACCT_A, access_token="HIDDEN-A", refresh_token="HIDDEN-R", access_expires_in=3600)
        s.commit()
        svc.mark_status(ACCT_A, AccountStatus.REVOKED)
        s.commit()
        with pytest.raises(InvalidCredentialStatusTransition) as ei:
            svc.mark_status(ACCT_A, AccountStatus.CONNECTED)
        msg = str(ei.value)
        assert "HIDDEN-A" not in msg and "HIDDEN-R" not in msg
    with Session(engine) as s:
        with pytest.raises(TenantAccessError) as ei2:
            PlatformCredentialService(s, _ctx(ORG_B)).get_status(ACCT_A)
        assert "HIDDEN" not in str(ei2.value)


def test_platform_app_credentials_masked(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "9876543210")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "partner-key-plaintext")
    get_settings.cache_clear()
    svc = PlatformAppCredentialService()
    dumped = json.dumps(svc.get_masked().as_dict())
    assert "9876543210" not in dumped and "partner-key-plaintext" not in dumped
    pid, key = svc.require()
    assert pid == "9876543210" and key == "partner-key-plaintext"
    get_settings.cache_clear()
