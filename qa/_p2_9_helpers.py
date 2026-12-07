"""P2.9 TASK-11 QA 测试矩阵 —— 共享夹具 / 种子 / 工具（QA-OWNED）。

独立于 backend 单测（自建拓扑与断言组织），复用 **真实** FastAPI/Service/Adapter 层，
数据库为**内存 SQLite**、平台客户端为 **MockShopeeClient**。因此：
- 真实 Shopee / 真实 MySQL8 / 真实 Redis / 真实 Celery Worker = **NOT VERIFIED**
  （无凭证 / 未联网；Mock 端到端跑通）。
- 本模块只给 QA 用例提供确定性夹具，不修改任何业务代码。

拓扑（固定，避免与其它测试集冲突；每个用例新建内存库）：
  Org A(1) owner USER_A(101) / admin USER_ADMIN(102) / viewer USER_VIEWER(103)
  Org B(2) owner USER_B(201)
  Store A1(1001) = Org A 跨境(CB) 已授权（product,order,logistics）
  Store A2(1002) = Org A 本地(LOCAL) 已授权（第二店，用于多店隔离）
  Store NOCRED(1003) = Org A 未授权/无平台账号（无凭证场景）
  Store B1(2001) = Org B 本地(LOCAL) 已授权
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# --- 固定标识 ---
ORG_A, ORG_B = 1, 2
USER_A, USER_B, USER_ADMIN, USER_VIEWER = 101, 201, 102, 103
STORE_A1, STORE_A2, STORE_NOCRED, STORE_B1 = 1001, 1002, 1003, 2001
ACCT_A1, ACCT_A2, ACCT_B1 = 11, 12, 21
CRED_A1, CRED_A2, CRED_B1 = 9101, 9102, 9201

PASSWORD = "Passw0rd!"
ACCESS_TOKEN_A1 = "MOCK_ACCESS_TOKEN_A1_P29_QA_NOT_REAL"
ACCESS_TOKEN_A2 = "MOCK_ACCESS_TOKEN_A2_P29_QA_NOT_REAL"
ACCESS_TOKEN_B1 = "MOCK_ACCESS_TOKEN_B1_P29_QA_NOT_REAL"

# Shopee 契约 API 路径（Mock 数据集键）
PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"


# --------------------------------------------------------------------------
# 环境 / 引擎 / 会话
# --------------------------------------------------------------------------
def setup_env(monkeypatch) -> None:  # noqa: ANN001
    """注入测试用密钥（非生产），并刷新 settings 单例。"""
    monkeypatch.setenv("AUTH_JWT_SECRET", "p29-qa-matrix-jwt-secret-do-not-use")
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p29-qa-matrix-fernet-key-do-not-use")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p29-qa-matrix-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", "p29-qa-matrix-pairing-pepper")
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", "p29-qa-matrix-device-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P29_QA_NOT_REAL")
    monkeypatch.setenv("AUTH_RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_WINDOW", "100000")
    from app.core.config import get_settings

    get_settings.cache_clear()


def build_engine(*, seed: bool = True):  # noqa: ANN001
    """新建内存 SQLite 引擎并写入标准拓扑（每个用例独立库）。"""
    import app.models  # noqa: F401  注册所有表

    from app.db.base import Base

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    if seed:
        seed_topology(eng)
    return eng


def seed_topology(engine) -> None:  # noqa: ANN001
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
                Organization(id=ORG_A, name="QA Org A", slug="qa-org-a"),
                Organization(id=ORG_B, name="QA Org B", slug="qa-org-b"),
                User(id=USER_A, email="owner-a@qa.local", password_hash=pw, is_active=True),
                User(id=USER_B, email="owner-b@qa.local", password_hash=pw, is_active=True),
                User(id=USER_ADMIN, email="admin-a@qa.local", password_hash=pw, is_active=True),
                User(id=USER_VIEWER, email="viewer-a@qa.local", password_hash=pw, is_active=True),
                OrganizationMember(id=1001, organization_id=ORG_A, user_id=USER_A,
                                   member_ref="qa_mem_a_owner", role=MemberRole.OWNER,
                                   status=MemberStatus.ACTIVE),
                OrganizationMember(id=1002, organization_id=ORG_A, user_id=USER_ADMIN,
                                   member_ref="qa_mem_a_admin", role=MemberRole.ADMIN,
                                   status=MemberStatus.ACTIVE),
                OrganizationMember(id=1003, organization_id=ORG_A, user_id=USER_VIEWER,
                                   member_ref="qa_mem_a_viewer", role=MemberRole.VIEWER,
                                   status=MemberStatus.ACTIVE),
                OrganizationMember(id=2001, organization_id=ORG_B, user_id=USER_B,
                                   member_ref="qa_mem_b_owner", role=MemberRole.OWNER,
                                   status=MemberStatus.ACTIVE),
                Store(id=STORE_A1, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="QA A1 CB", external_store_id="7001", region="TW",
                      status=StoreStatus.AUTHORIZED, shop_type=ShopType.CROSS_BORDER,
                      merchant_id="83001"),
                Store(id=STORE_A2, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="QA A2 Local", external_store_id="7002", region="TW",
                      status=StoreStatus.AUTHORIZED, shop_type=ShopType.LOCAL),
                Store(id=STORE_NOCRED, organization_id=ORG_A, platform=Platform.SHOPEE,
                      name="QA No-Cred", external_store_id="7003", region="TW",
                      status=StoreStatus.UNAUTHORIZED, shop_type=ShopType.LOCAL),
                Store(id=STORE_B1, organization_id=ORG_B, platform=Platform.SHOPEE,
                      name="QA B1 Local", external_store_id="8001", region="TW",
                      status=StoreStatus.AUTHORIZED, shop_type=ShopType.LOCAL),
                PlatformAccount(id=ACCT_A1, organization_id=ORG_A, store_id=STORE_A1,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="7001", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_A2, organization_id=ORG_A, store_id=STORE_A2,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="7002", status=AccountStatus.CONNECTED),
                PlatformAccount(id=ACCT_B1, organization_id=ORG_B, store_id=STORE_B1,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id="8001", status=AccountStatus.CONNECTED),
                PlatformCredential(id=CRED_A1, organization_id=ORG_A, platform_account_id=ACCT_A1,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN_A1, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED, scopes="product,order,logistics"),
                PlatformCredential(id=CRED_A2, organization_id=ORG_A, platform_account_id=ACCT_A2,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN_A2, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED, scopes="product,order,logistics"),
                PlatformCredential(id=CRED_B1, organization_id=ORG_B, platform_account_id=ACCT_B1,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value=ACCESS_TOKEN_B1, encryption_key_version=1,
                                   expires_at=now + timedelta(hours=2), rotated_at=now,
                                   status=AccountStatus.CONNECTED, scopes="product,order,logistics"),
            ]
        )
        s.commit()


def make_factory(engine):  # noqa: ANN001
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def clear_caches() -> None:
    try:
        from app.security.membership import membership_cache

        membership_cache.clear()
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------
# Service 工厂 / 同步执行
# --------------------------------------------------------------------------
def mk_svc(factory, mock, *, org=ORG_A, user=USER_A, role="admin", engine=None):  # noqa: ANN001
    from app.security.tenant import TenantContext
    from app.services.sync_service import SyncService

    s = factory()
    svc = SyncService(
        s, TenantContext(organization_id=org, user_id=user, role=role),
        client=mock, engine=engine,
    )
    return svc, s


def run_sync(
    factory, mock, resource, *,
    store=STORE_A1, job_type="full", scope=None,
    org=ORG_A, user=USER_A, role="admin",
):
    """创建并立即执行一次同步；返回 (result_dict, job_id, deduplicated)。"""
    svc, s = mk_svc(factory, mock, org=org, user=user, role=role)
    try:
        job, dedup = svc.create_job(store, resource, job_type=job_type, scope=scope)
        res = svc.run_job(job.id)
        return res, job.id, dedup
    finally:
        s.close()


def count_rows(factory, model) -> int:  # noqa: ANN001
    s = factory()
    try:
        return int(s.execute(select(func.count()).select_from(model)).scalar() or 0)
    finally:
        s.close()


def fetch_all(factory, model):  # noqa: ANN001
    s = factory()
    try:
        return list(s.execute(select(model)).scalars().all())
    finally:
        s.close()


def cursor_value(factory, *, store=STORE_A1, resource="products", org=ORG_A):  # noqa: ANN001
    from app.models.sync import SyncCursor

    s = factory()
    try:
        row = s.execute(
            select(SyncCursor).where(
                SyncCursor.organization_id == org,
                SyncCursor.store_id == store,
                SyncCursor.resource == resource,
            )
        ).scalars().first()
        return row.cursor_value if row else None
    finally:
        s.close()


# --------------------------------------------------------------------------
# Mock 数据集种子
# --------------------------------------------------------------------------
def seed_products(
    mock, pages, *,
    avail=None, has_model=(), model_specs=None,
    status="NORMAL", base_update=1700000000,
):
    """商品分页 + 详情静态响应。

    pages: list[list[int]]  每页 item_id 列表。
    avail: {item_id: int|None}  为 int -> 写 stock_info_v2；为 None -> 省略（缺失）。
    has_model: 具有 model 的 item_id 集合（用于触发 SKU 拉取）。
    model_specs: PATH_MODEL_LIST 的 model 列表（每个元素对应一个 SKU）。
    """
    mock.pages[PATH_ITEM_LIST] = [
        [{"item_id": i, "item_status": status, "update_time": base_update + i} for i in page]
        for page in pages
    ]
    all_ids = [i for page in pages for i in page]
    item_list = []
    for i in all_ids:
        entry = {
            "item_id": i,
            "item_name": f"P{i}",
            "item_sku": f"SKU{i}",
            "item_status": status,
            "has_model": i in has_model,
            "category_id": 10,
        }
        if avail is not None and avail.get(i) is not None:
            entry["stock_info_v2"] = {
                "summary_info": {"total_available_stock": avail[i], "total_reserved_stock": 0}
            }
        item_list.append(entry)
    mock.static[PATH_ITEM_BASE] = {"item_list": item_list}
    if model_specs is not None:
        mock.static[PATH_MODEL_LIST] = {"model": model_specs}
    return all_ids


def seed_orders(mock, order_details, *, order_list=None, more=False, next_cursor=None):
    """订单列表 + 详情静态响应。order_details: 详情 dict 列表。"""
    if order_list is None:
        order_list = [
            {"order_sn": o["order_sn"], "order_status": o.get("order_status", "READY_TO_SHIP")}
            for o in order_details
        ]
    mock.static[PATH_ORDER_LIST] = {
        "mock": True,
        "order_list": order_list,
        "more": more,
        "next_cursor": next_cursor,
    }
    mock.static[PATH_ORDER_DETAIL] = {"order_list": order_details}


def order_detail(
    order_sn="SN1", *, status="READY_TO_SHIP", currency="TWD", amount=100.0,
    create_time=1700000000, update_time=1700000100, items=None,
):
    if items is None:
        items = [{"item_id": 1, "model_id": 11, "model_sku": "TS-RED",
                  "item_name": "T-Shirt", "quantity_purchased": 2}]
    return {
        "order_sn": order_sn,
        "order_status": status,
        "currency": currency,
        "total_amount": amount,
        "create_time": create_time,
        "update_time": update_time,
        "recipient_address": {"name": "Alice Real Name", "phone": "0900000000",
                              "full_address": "Taipei 101 Secret St."},
        "item_list": items,
    }


def new_mock():
    from app.adapters.platforms.shopee.mock import MockShopeeClient

    return MockShopeeClient()


__all__ = [
    "ORG_A", "ORG_B", "USER_A", "USER_B", "USER_ADMIN", "USER_VIEWER",
    "STORE_A1", "STORE_A2", "STORE_NOCRED", "STORE_B1",
    "ACCT_A1", "ACCT_A2", "ACCT_B1", "CRED_A1", "CRED_A2", "CRED_B1",
    "PASSWORD", "ACCESS_TOKEN_A1", "ACCESS_TOKEN_A2", "ACCESS_TOKEN_B1",
    "PATH_ITEM_LIST", "PATH_ITEM_BASE", "PATH_MODEL_LIST", "PATH_ORDER_LIST", "PATH_ORDER_DETAIL",
    "setup_env", "build_engine", "seed_topology", "make_factory", "clear_caches",
    "mk_svc", "run_sync", "count_rows", "fetch_all", "cursor_value",
    "seed_products", "seed_orders", "order_detail", "new_mock",
]
