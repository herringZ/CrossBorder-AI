"""P2.6-006 live integration harness — REAL backend REST API with seeded SQLite.

Runs under the **backend** virtualenv (it imports the backend app + SQLAlchemy). It
boots the real FastAPI app (same routers/Service layer as Web) on 127.0.0.1 with:

  * a seeded in-memory SQLite DB (orgs/users/stores/platform accounts/credentials),
  * the ``MockShopeeClient`` injected (so no real Shopee/MySQL/Redis is needed),
  * a seeded mock product/order dataset.

The MCP server (``mcp/`` venv) then calls this API over HTTP via ``BizApiClient``,
proving the full path: MCP tool -> internal business REST API -> CatalogQueryService
-> Adapter. Real Shopee / MySQL8 / Redis = NOT VERIFIED (this uses Mock + SQLite).

Usage (backend venv):
    backend\\.venv\\Scripts\\python.exe mcp\\tests\\support\\serve_biz_backend.py --port 8811 --secret <jwt-secret>
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta


def _bootstrap_env(secret: str) -> None:
    # Must be set BEFORE importing app.main (which reads settings at import time).
    os.environ.setdefault("AUTH_JWT_SECRET", secret)
    os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "p26-006-live-enc-key")
    os.environ.setdefault("LICENSE_CODE_PEPPER", "p26-006-live-pepper")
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
    from app.models.enums import (
        AccountStatus,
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

    # --- Mock Shopee API paths (contract v2) ---
    PATH_ITEM_LIST = "/api/v2/product/get_item_list"
    PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
    PATH_MODEL_LIST = "/api/v2/product/get_model_list"
    PATH_ORDER_LIST = "/api/v2/order/get_order_list"
    PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"

    ORG_A, ORG_B = 1, 2
    USER = 7
    STORE_A, STORE_B = 101, 201
    ACCT_A, ACCT_B = 1, 2
    CRED_A, CRED_B = 9001, 9002
    ACCESS_TOKEN = "MOCK_ACCESS_TOKEN_P26_006_NOT_REAL"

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
                User(id=USER, email="u@example.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="S A",
                      external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id="81001"),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="S B",
                      external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.LOCAL),
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9201", status=AccountStatus.CONNECTED),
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
