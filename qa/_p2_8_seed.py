"""P2.8-07 E2E 共享种子（QA 真实验收）。

为 ``qa/test_p2_8_e2e_acceptance.py``（进程内 TestClient）与
``qa/_serve_p2_8.py``（真实 uvicorn 进程 + 真实 HTTP）提供**同一份**种子数据与
MockShopeeClient 数据集，避免重复、保证两套 E2E 口径一致。

边界（如实声明）：
- 使用**真实 FastAPI app / 真实路由 / 真实 Service 层**（backend/app/main.py）。
- 数据库为**内存 SQLite**（非 MySQL8）；平台客户端为 **MockShopeeClient**（非真实 Shopee）。
- 因此：真实 MySQL8 / Redis / Celery Worker / Shopee 联调 = **NOT VERIFIED**（见报告）。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

# --- P2.8 QA E2E 固定标识（与 Mock 数据集对齐） ---
ORG_A, ORG_B = 1, 2
USER_A = 7          # org A owner（可登录）
USER_B = 8          # org B owner（可登录）
USER_ADMIN = 9      # org A admin（用于"移除 Membership 后禁访"）
STORE_A = 101       # org A 跨境(CB) 已授权店，scopes=product,order,logistics
STORE_B = 201       # org B 本地(LOCAL) 已授权店
STORE_NOACC = 301   # org A 未授权、无平台账号（无凭证场景）
ACCT_A, ACCT_B = 1, 2
CRED_A, CRED_B = 9001, 9002

PASSWORD = "Passw0rd!"
ACCESS_TOKEN_A = "MOCK_ACCESS_TOKEN_A_P28_QA_NOT_REAL"
ACCESS_TOKEN_B = "MOCK_ACCESS_TOKEN_B_P28_QA_NOT_REAL"

# Mock Shopee API paths (contract v2)
PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"

# 低库存阈值（D 场景「库存不足」口径）：available < LOW_STOCK_THRESHOLD
LOW_STOCK_THRESHOLD = 5


def seed_core(engine) -> None:  # noqa: ANN001
    """写入组织/用户/成员/店铺/平台账号/凭证（明文 secret 由 EncryptedString 自动加密落库）。"""
    import app.models  # noqa: F401  注册所有表
    from sqlalchemy.orm import Session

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
    from app.security.password import hash_password

    now = datetime.utcnow()
    pw = hash_password(PASSWORD)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Acme Co", slug="acme"),
                Organization(id=ORG_B, name="Beta Ltd", slug="beta"),
                User(id=USER_A, email="owner-a@example.com", password_hash=pw, is_active=True),
                User(id=USER_B, email="owner-b@example.com", password_hash=pw, is_active=True),
                User(id=USER_ADMIN, email="admin-a@example.com", password_hash=pw, is_active=True),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_A, member_ref="mem_a_owner",
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER_B, member_ref="mem_b_owner",
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_A, user_id=USER_ADMIN, member_ref="mem_a_admin",
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="Acme CB Store",
                      external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id="81001"),
                Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="Beta Local Store",
                      external_store_id="9201", region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.LOCAL),
                Store(id=STORE_NOACC, organization_id=ORG_A, platform=Platform.SHOPEE, name="Acme No-Cred Store",
                      external_store_id="9301", region="TW", status=StoreStatus.UNAUTHORIZED,
                      shop_type=ShopType.LOCAL),
                PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="9201", status=AccountStatus.CONNECTED),
                PlatformCredential(id=CRED_A, organization_id=ORG_A, platform_account_id=ACCT_A,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN_A, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED, scopes="product,order,logistics"),
                PlatformCredential(id=CRED_B, organization_id=ORG_B, platform_account_id=ACCT_B,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN_B, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED, scopes="product,order,logistics"),
            ]
        )
        s.commit()


def build_mock():
    """构造并填充 MockShopeeClient 数据集（商品/SKU/订单/库存）。"""
    from app.adapters.platforms.shopee.mock import MockShopeeClient

    now = int(time.time())
    mock = MockShopeeClient()
    # 商品分页（单页 3 个，覆盖分页逻辑）
    mock.pages[PATH_ITEM_LIST] = [[
        {"item_id": 1, "item_status": "NORMAL", "update_time": now - 100},
        {"item_id": 2, "item_status": "NORMAL", "update_time": now - 90},
        {"item_id": 3, "item_status": "NORMAL", "update_time": now - 80},
    ]]
    mock.static[PATH_ITEM_BASE] = {
        "item_list": [
            {"item_id": 1, "item_name": "T-Shirt", "item_sku": "TS-1", "item_status": "NORMAL",
             "has_model": True, "category_id": 10,
             "stock_info_v2": {"summary_info": {"total_available_stock": 5, "total_reserved_stock": 1}}},
            {"item_id": 2, "item_name": "Cap", "item_sku": "CAP-1", "item_status": "NORMAL",
             "has_model": False,
             "stock_info_v2": {"summary_info": {"total_available_stock": 3}}},
            {"item_id": 3, "item_name": "Mug", "item_sku": "MUG-1", "item_status": "NORMAL",
             "has_model": False,
             "stock_info_v2": {"summary_info": {"total_available_stock": 0}}},
        ]
    }
    mock.static[PATH_MODEL_LIST] = {
        "model": [
            {"item_id": 1, "model_id": 11, "model_sku": "TS-RED", "model_status": "NORMAL",
             "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 5}}},
        ]
    }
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
                "order_sn": "SN1", "order_status": "READY_TO_SHIP", "currency": "TWD",
                "total_amount": 100.0, "create_time": now - 3600, "update_time": now - 1800,
                "recipient_address": {"name": "Alice Real Name", "phone": "0900000000",
                                      "full_address": "Taipei 101, Secret St."},
                "item_list": [{"item_id": 1, "model_id": 11, "model_sku": "TS-RED",
                               "item_name": "T-Shirt", "quantity_purchased": 2}],
            },
            {
                "order_sn": "SN2", "order_status": "COMPLETED", "currency": "TWD",
                "total_amount": 50.0, "create_time": now - 3 * 24 * 3600,
                "update_time": now - 3 * 24 * 3600,
                "recipient_address": {"name": "Bob Real Name", "phone": "0911111111",
                                      "full_address": "Kaohsiung 1, Hidden Rd."},
                "item_list": [{"item_id": 2, "model_id": None, "model_sku": None,
                               "item_name": "Cap", "quantity_purchased": 1}],
            },
        ]
    }
    return mock


def seed_all(engine) -> None:  # noqa: ANN001
    """便利入口：仅种子核心数据（Mock 数据集见 build_mock）。"""
    seed_core(engine)
