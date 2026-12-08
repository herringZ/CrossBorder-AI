"""P2.6-006 / P2.7-001 live integration harness — REAL backend REST API with seeded SQLite.

Runs under the **backend** virtualenv (it imports the backend app + SQLAlchemy). It
boots the real FastAPI app (same routers/Service layer + identity endpoints as Web) on
127.0.0.1 with:

  * a seeded in-memory SQLite DB (orgs/users/members/stores/platform accounts/credentials),
  * **P2.7-001 seeded devices** (two users in two orgs, a revoked device, a multi-org user),
  * the ``MockShopeeClient`` injected (so no real Shopee/MySQL/Redis is needed),
  * a seeded mock product/order dataset,
  * the required P2.7 identity peppers so ``validate_security_configuration`` (fail-closed
    at startup) passes.

The MCP server (``mcp/`` venv) then drives the MCP protocol with **per-device credentials**;
the MCP server exchanges each device credential for a short-lived user JWT via
``POST /api/v1/identity/mcp/token`` and calls this API as that user. Real Shopee / MySQL8 /
Redis = NOT VERIFIED (this uses Mock + SQLite).

Usage (backend venv):
    backend\\.venv\\Scripts\\python.exe mcp\\tests\\support\\serve_biz_backend.py --port 8811 --secret <jwt-secret>
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta

# --- Test-only identity fixtures (must match mcp/tests/verify_identity_live.py) ---
DEVICE_PEPPER = "p27-test-device-credential-pepper"
PAIRING_PEPPER = "p27-test-pairing-code-pepper"
DEVICE_SECRET_A = "p27-dev-A-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_B = "p27-dev-B-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_REVOKED = "p27-dev-R-0123456789abcdefghijABCDEFGHIJ"
DEVICE_SECRET_MULTI = "p27-dev-M-0123456789abcdefghijABCDEFGHIJ"
# TASK-06 integration fixtures (isolated Org C keeps A/B data pristine):
DEVICE_SECRET_C = "p27-dev-C-0123456789abcdefghijABCDEFGHIJ"          # org C owner, store with empty scopes
DEVICE_SECRET_DISABLED = "p27-dev-D-0123456789abcdefghijABCDEFGHIJ"   # user with DISABLED membership
# TASK-06 acceptance: expired device credential (Token 失效 -> device_expired at the MCP identity boundary).
DEVICE_SECRET_EXPIRED = "p27-dev-X-0123456789abcdefghijABCDEFGHIJ"    # org A owner, expires_at in the past


def _bootstrap_env(secret: str) -> None:
    # Must be set BEFORE importing app.main (which reads settings at import time).
    os.environ.setdefault("AUTH_JWT_SECRET", secret)
    os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "p26-006-live-enc-key")
    os.environ.setdefault("LICENSE_CODE_PEPPER", "p26-006-live-pepper")
    # P2.7-001: identity peppers are required (fail-closed) at startup.
    os.environ.setdefault("PAIRING_CODE_PEPPER", PAIRING_PEPPER)
    os.environ.setdefault("DEVICE_CREDENTIAL_PEPPER", DEVICE_PEPPER)
    os.environ.setdefault("MCP_USER_TOKEN_TTL_SECONDS", "900")
    os.environ.setdefault("SHOPEE_PARTNER_ID", "600001")
    os.environ.setdefault("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P26_006_NOT_REAL")
    # Capability snapshot fallback for stores whose credential has no scopes.
    os.environ.setdefault("SHOPEE_GRANTED_APP_PERMISSIONS", "product,order,logistics")
    os.environ.setdefault("APP_ENV", "development")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8811)
    parser.add_argument("--secret", default="p26-006-live-secret")
    args = parser.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.abspath(os.path.join(here, "..", "..", ".."))
    backend = os.path.join(repo, "backend")
    sys.path.insert(0, backend)

    _bootstrap_env(args.secret)

    import app.models  # noqa: F401  (register all tables)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from app.adapters.platforms.shopee.mock import MockShopeeClient
    from app.adapters.platforms.shopee.registry import CapabilityRegistry
    from app.api.biz_deps import get_capability_registry, get_shopee_client
    from app.db.base import Base
    from app.db.session import get_db
    from app.main import app
    from app.models.device import Device
    from app.models.enums import (
        AccountStatus,
        AccountType,
        CredentialType,
        DevicePlatform,
        DeviceStatus,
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
    from app.security.identity_tokens import hmac_sha256_hex

    # --- Mock Shopee API paths (contract v2) ---
    PATH_ITEM_LIST = "/api/v2/product/get_item_list"
    PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
    PATH_MODEL_LIST = "/api/v2/product/get_model_list"
    PATH_ORDER_LIST = "/api/v2/order/get_order_list"
    PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"

    ORG_A, ORG_B = 1, 2
    USER_A, USER_B, USER_MULTI = 7, 8, 9
    STORE_A, STORE_B = 101, 201
    ACCT_A, ACCT_B = 1, 2
    CRED_A, CRED_B = 9001, 9002
    ACCESS_TOKEN = "MOCK_ACCESS_TOKEN_P26_006_NOT_REAL"
    # TASK-06 integration: isolated Org C with an empty-scope store, and a DISABLED-member user.
    ORG_C = 3
    USER_C, USER_DISABLED = 11, 12
    STORE_C = 301
    ACCT_C = 3
    CRED_C = 9003

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    now = datetime.utcnow()
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a"),
                Organization(id=ORG_B, name="Org B", slug="org-b"),
                User(id=USER_A, email="usera@example.com"),
                User(id=USER_B, email="userb@example.com"),
                User(id=USER_MULTI, email="usermulti@example.com"),
                Organization(id=ORG_C, name="Org C", slug="org-c"),
                User(id=USER_C, email="userc@example.com"),
                User(id=USER_DISABLED, email="userdisabled@example.com"),
                # USER_A -> Org A only; USER_B -> Org B only; USER_MULTI -> both (no active org).
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_A,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER_B,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_A, user_id=USER_MULTI,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=4, organization_id=ORG_B, user_id=USER_MULTI,
                                   role=MemberRole.VIEWER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=5, organization_id=ORG_C, user_id=USER_C,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=6, organization_id=ORG_C, user_id=USER_DISABLED,
                                   role=MemberRole.OPERATOR, status=MemberStatus.DISABLED),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                      external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id="81001"),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                      external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.LOCAL),
                Store(id=STORE_C, organization_id=ORG_C, platform=Platform.SHOPEE, name="S C (no scope)",
                      external_store_id="9301", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.LOCAL),
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9201", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_C, organization_id=ORG_C, store_id=STORE_C,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9301", status=AccountStatus.CONNECTED),
                PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED,
                                   scopes="product,order,logistics"),
                PlatformCredential(id=CRED_B, organization_id=ORG_B, platform_account_id=ACCT_B,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_B_NOT_REAL",
                                   encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED,
                                   scopes="product,order,logistics"),
                # Empty scope snapshot -> capability fail-closed (L1: no env fallback).
                PlatformCredential(id=CRED_C, organization_id=ORG_C, platform_account_id=ACCT_C,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_C_NOT_REAL",
                                   encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED,
                                   scopes=""),
                # --- P2.7-001 devices (credential hash only; secrets known to the test) ---
                Device(id=501, user_id=USER_A, organization_id=ORG_A, device_ref="dev_test_a",
                       device_name="Test A DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_A, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.ACTIVE,
                       expires_at=now + timedelta(days=90)),
                Device(id=502, user_id=USER_B, organization_id=ORG_B, device_ref="dev_test_b",
                       device_name="Test B DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_B, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.ACTIVE,
                       expires_at=now + timedelta(days=90)),
                Device(id=503, user_id=USER_A, organization_id=ORG_A, device_ref="dev_test_revoked",
                       device_name="Revoked DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_REVOKED, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.REVOKED,
                       revoked_at=now, revoked_reason="test",
                       expires_at=now + timedelta(days=90)),
                Device(id=504, user_id=USER_MULTI, organization_id=None, device_ref="dev_test_multi",
                       device_name="Multi-org DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_MULTI, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.ACTIVE,
                       expires_at=now + timedelta(days=90)),
                Device(id=506, user_id=USER_C, organization_id=ORG_C, device_ref="dev_test_c",
                       device_name="Test C DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_C, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.ACTIVE,
                       expires_at=now + timedelta(days=90)),
                Device(id=507, user_id=USER_DISABLED, organization_id=ORG_C, device_ref="dev_test_disabled",
                       device_name="Disabled-member DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_DISABLED, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.ACTIVE,
                       expires_at=now + timedelta(days=90)),
                # TASK-06 acceptance: expired device (status ACTIVE but expires_at in the past ->
                # check_device_usable raises DeviceExpired -> MCP returns device_expired, fail-closed).
                Device(id=508, user_id=USER_A, organization_id=ORG_A, device_ref="dev_test_expired",
                       device_name="Expired DSH", platform=DevicePlatform.DSH,
                       credential_hash=hmac_sha256_hex(DEVICE_SECRET_EXPIRED, DEVICE_PEPPER),
                       credential_version=1, status=DeviceStatus.ACTIVE,
                       expires_at=now - timedelta(days=1)),
            ]
        )
        s.commit()

    # --- Seed the mock Shopee adapter dataset (products / orders / inventory) ---
    mock = MockShopeeClient()
    mock.pages[PATH_ITEM_LIST] = [
        [{"item_id": 1, "item_status": "NORMAL"}, {"item_id": 2, "item_status": "NORMAL"}],
        [{"item_id": 3, "item_status": "NORMAL"}],
    ]
    mock.static[PATH_ITEM_BASE] = {
        "item_list": [
            {"item_id": 1, "item_name": "T-Shirt", "item_status": "NORMAL",
             "item_sku": "TS-1",
             "stock_info_v2": {"summary_info": {"total_available_stock": 5,
                                                "total_reserved_stock": 1}}},
            {"item_id": 2, "item_name": "Cap", "item_status": "NORMAL", "item_sku": "CAP-1",
             "stock_info_v2": {"summary_info": {"total_available_stock": 3}}},
            {"item_id": 3, "item_name": "Mug", "item_status": "NORMAL", "item_sku": "MUG-1",
             "stock_info_v2": {"summary_info": {"total_available_stock": 0}}},
        ]
    }
    mock.static[PATH_MODEL_LIST] = {"model": []}
    mock.static[PATH_ORDER_LIST] = {
        "mock": True,
        "order_list": [
            {"order_sn": "SN1", "order_status": "READY_TO_SHIP"},
            {"order_sn": "SN2", "order_status": "COMPLETED"},
        ],
        "more": False,
    }
    mock.static[PATH_ORDER_DETAIL] = {
        "order_list": [
            {
                "order_sn": "SN1",
                "order_status": "READY_TO_SHIP",
                "currency": "TWD",
                "total_amount": 100.0,
                "create_time": 1700000000,
                "update_time": 1700000100,
                "recipient_address": {"name": "Alice Real Name", "phone": "0900000000",
                                      "full_address": "Taipei 101, Secret St."},
                "item_list": [{"item_id": 1, "item_name": "T-Shirt",
                               "quantity_purchased": 2}],
            }
        ]
    }

    def _override_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_shopee_client] = lambda: mock
    app.dependency_overrides[get_capability_registry] = lambda: CapabilityRegistry()

    print(f"SERVE_READY port={args.port}", flush=True)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
