"""P2.6-002-03 平台凭证与店铺授权 Service 测试。

覆盖：加密落库/解密、DTO 掩码无明文、到期判定、刷新前置、状态流转合法/非法、
店铺授权状态机、跨租户隔离、平台级应用凭证（掩码/内部 require/fail-closed）。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.organization import Organization
from app.models.platform import PlatformAccount
from app.models.store import Store
from app.models.user import User
from app.security.tenant import TenantAccessError, TenantContext
from app.services.platform_app_credentials import (
    PlatformAppCredentialError,
    PlatformAppCredentialService,
)
from app.services.platform_credential_service import (
    CredentialNotFoundError,
    InvalidCredentialStatusTransition,
    PlatformAccountNotFoundError,
    PlatformCredentialService,
)
from app.services.store_authorization_service import (
    InvalidAuthorizationTransition,
    StoreAuthorizationService,
    StoreNotFoundError,
)

ORG_A, ORG_B = 1, 2
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2

# SQLite 下 BIGINT 主键不自增（MySQL 正常）；测试中为服务新建的 PlatformCredential
# 在 flush 前分配显式 id，仅用于 SQLite 测试环境。
_cred_id_seq = {"v": 1000}


@event.listens_for(Session, "before_flush")
def _assign_sqlite_pk(session, flush_context, instances):  # noqa: ANN001
    from app.models.platform import PlatformCredential

    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_id_seq["v"] += 1
            obj.id = _cred_id_seq["v"]


@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-6-3-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-6-3-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", "p2-6-3-jwt")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=7, email="u@example.com"),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="Store A", external_store_id="sa", status=StoreStatus.UNAUTHORIZED),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE,
                      name="Store B", external_store_id="sb", status=StoreStatus.UNAUTHORIZED),
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.MERCHANT,
                                external_account_id="m-a"),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.MERCHANT,
                                external_account_id="m-b"),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


def ctx(org: int = ORG_A, user: int = 7, role: str = "admin") -> TenantContext:
    return TenantContext(organization_id=org, user_id=user, role=role)


# --- PlatformCredentialService ---

def test_save_tokens_encrypted_and_dto_masked(engine) -> None:
    with Session(engine) as s:
        svc = PlatformCredentialService(s, ctx(ORG_A))
        svc.save_tokens(ACCT_A, access_token="ACCESS-SECRET-XYZ",
                        refresh_token="REFRESH-SECRET-ABC",
                        access_expires_in=3600, refresh_expires_in=7200, scopes="shop")
        s.commit()

        raw_access = s.execute(text(
            "SELECT secret_value FROM platform_credentials WHERE platform_account_id=:a AND credential_type='access_token'"
        ), {"a": ACCT_A}).scalar_one()
        assert "ACCESS-SECRET-XYZ" not in str(raw_access)  # 库内密文

        dto_list = svc.get_status(ACCT_A)
        access = next(d for d in dto_list if d.credential_type == "access_token")
        assert access.status == "connected"
        assert access.masked_value.startswith("***")
        assert "ACCESS-SECRET-XYZ" not in json.dumps(access.as_dict())
        # 内部可解密（仅服务端内部使用）
        assert svc.get_plaintext_internal(ACCT_A, CredentialType.ACCESS_TOKEN) == "ACCESS-SECRET-XYZ"
        summary = json.dumps(svc.safe_summary(ACCT_A))
        assert "ACCESS-SECRET-XYZ" not in summary and "REFRESH-SECRET-ABC" not in summary


def test_expiry_and_refresh_precheck(engine) -> None:
    with Session(engine) as s:
        svc = PlatformCredentialService(s, ctx(ORG_A))
        svc.save_tokens(ACCT_A, access_token="A-EXPIRED", refresh_token="R-OK", access_expires_in=-10)
        s.commit()
        access = next(d for d in svc.get_status(ACCT_A) if d.credential_type == "access_token")
        assert access.status == "expired"
        assert svc.is_expired(ACCT_A, CredentialType.ACCESS_TOKEN) is True
        pre = svc.refresh_precheck(ACCT_A)
        assert pre["should_refresh"] is True
        assert pre["reason"] == "access_token_expired"


def test_credential_status_transitions(engine) -> None:
    with Session(engine) as s:
        svc = PlatformCredentialService(s, ctx(ORG_A))
        svc.save_tokens(ACCT_A, access_token="A", refresh_token="R", access_expires_in=3600)
        s.commit()
        svc.mark_status(ACCT_A, AccountStatus.REVOKED)
        s.commit()
        with pytest.raises(InvalidCredentialStatusTransition) as ei:
            svc.mark_status(ACCT_A, AccountStatus.CONNECTED)  # REVOKED 终态
        assert "A" not in str(ei.value)  # 信息不含 token


def test_credential_not_found_and_cross_tenant(engine) -> None:
    with Session(engine) as s:
        svc = PlatformCredentialService(s, ctx(ORG_A))
        with pytest.raises(PlatformAccountNotFoundError):
            svc.get_status(99999)
        with pytest.raises(TenantAccessError):
            PlatformCredentialService(s, ctx(ORG_B)).get_status(ACCT_A)


# --- StoreAuthorizationService ---

def test_store_authorization_state_machine(engine) -> None:
    with Session(engine) as s:
        svc = StoreAuthorizationService(s, ctx(ORG_A))
        assert svc.get_status(STORE_A).status == "unauthorized"
        with pytest.raises(InvalidAuthorizationTransition):
            svc.mark_authorized(STORE_A)  # UNAUTHORIZED 不能直接 AUTHORIZED
        assert svc.begin_authorization(STORE_A).status == "authorizing"
        dto = svc.mark_authorized(STORE_A, merchant_id="M123", shop_type=ShopType.CROSS_BORDER)
        assert dto.status == "authorized"
        store = s.get(Store, STORE_A)
        assert store.merchant_id == "M123" and store.shop_type == ShopType.CROSS_BORDER
        # AUTHORIZED -> EXPIRED 合法；终态 REVOKED 不能再 begin
        assert svc.mark_expired(STORE_A).status == "expired"
        assert svc.reauthorize(STORE_A).status == "authorizing"
        assert svc.mark_authorized(STORE_A).status == "authorized"
        assert svc.revoke(STORE_A).status == "revoked"
        assert svc.reauthorize(STORE_A).status == "authorizing"
        assert svc.unbind(STORE_A).status == "unauthorized"
        # 非法：终态后非法流转（如 UNAUTHORIZED 直接 mark_authorized）
        with pytest.raises(InvalidAuthorizationTransition):
            svc.mark_authorized(STORE_A)


def test_store_authorization_cross_tenant_and_not_found(engine) -> None:
    with Session(engine) as s:
        with pytest.raises(TenantAccessError):
            StoreAuthorizationService(s, ctx(ORG_B)).get_status(STORE_A)
        with pytest.raises(StoreNotFoundError):
            StoreAuthorizationService(s, ctx(ORG_A)).get_status(99999)


# --- Platform app credentials ---

def test_platform_app_credentials(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "1234567890")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "super-secret-partner-key")
    get_settings.cache_clear()
    svc = PlatformAppCredentialService()
    dto = svc.get_masked()
    assert dto.has_partner_id is True and dto.has_partner_key is True
    assert dto.partner_id_masked.endswith("7890")
    dumped = json.dumps(dto.as_dict())
    assert "1234567890" not in dumped and "super-secret-partner-key" not in dumped
    pid, key = svc.require()
    assert pid == "1234567890" and key == "super-secret-partner-key"

    # 缺失 -> fail-closed
    monkeypatch.delenv("SHOPEE_PARTNER_ID", raising=False)
    monkeypatch.delenv("SHOPEE_PARTNER_KEY", raising=False)
    get_settings.cache_clear()
    svc2 = PlatformAppCredentialService()
    assert svc2.get_masked().has_partner_id is False
    with pytest.raises(PlatformAppCredentialError):
        svc2.require()
