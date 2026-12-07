"""P2.9 TASK-09 real MySQL 8 sync-reliability probe (no mock DB, NO SQLite).

Drives the REAL ``CatalogSyncEngine`` / ``SyncService`` against a REAL MySQL 8 server
(migrated to head 0013) using the in-repo ``MockShopeeClient`` for platform data
(mock *platform*, real *database*). Verifies sync-engine data correctness:

  1. DB-level unique constraints exist on the mirror/sync tables
     (shopee_products / shopee_product_skus / shopee_orders / shopee_order_items /
     shopee_inventory / sync_jobs / sync_cursors).
  2. Product + SKU idempotent upsert: run twice -> no duplicate rows, 2nd run is update-only.
  3. Order + order-item idempotent upsert (PII masked, no plaintext).
  4. Inventory unique snapshot: run twice -> update-not-insert; missing(None) never
     overwrites a known value; a real 0 overwrites (None != 0).
  5. Checkpoint / cursor-advance-after-commit (断点续传): truncated full sync -> PARTIAL,
     resource cursor NOT advanced past the incomplete run; resume=True -> SUCCESS, no dup,
     cursor advanced only on the complete run.
  6. Reconciliation conservation (platform_returned == created+updated+unchanged+failed).
  7. Concurrency: two simultaneous inserts of the same (org,store,external_item_id) ->
     exactly one wins, the other is blocked by UNIQUE (no double-write).
  8. Transaction atomicity: an exception mid-sync rolls back all uncommitted rows for that
     job (job FAILED, no partial mirror rows persisted).

Env: DATABASE_URL (mysql+pymysql://migrator...). Exit 0 = PASS, 1 = FAIL.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime, timedelta

# --- env must be set BEFORE importing app settings/models ---
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("AUTH_JWT_SECRET", "infra-verify-jwt-secret-do-not-use")
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "infra-verify-enc-key-do-not-use")
os.environ.setdefault("LICENSE_CODE_PEPPER", "infra-verify-license-pepper")
os.environ.setdefault("PAIRING_CODE_PEPPER", "infra-verify-pairing-pepper")
os.environ.setdefault("DEVICE_CREDENTIAL_PEPPER", "infra-verify-device-pepper")
os.environ.setdefault("SHOPEE_PARTNER_ID", "600001")
os.environ.setdefault("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_INFRA_NOT_REAL")
os.environ.setdefault("SYNC_LOCK_BACKEND", "memory")

from sqlalchemy import create_engine, func, inspect, select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

import app.models  # noqa: F401,E402
from app.adapters.platforms.shopee.mock import MockShopeeClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.models.catalog import (  # noqa: E402
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.enums import (  # noqa: E402
    AccountStatus,
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.organization import Organization, OrganizationMember  # noqa: E402
from app.models.platform import PlatformAccount, PlatformCredential  # noqa: E402
from app.models.store import Store  # noqa: E402
from app.models.sync import SyncCursor, SyncJob  # noqa: E402
from app.models.user import User  # noqa: E402
from app.security.membership import membership_cache  # noqa: E402
from app.security.tenant import TenantContext  # noqa: E402
from app.services.sync_service import SyncService  # noqa: E402

PATH_ITEM_LIST = "/api/v2/product/get_item_list"
PATH_ITEM_BASE = "/api/v2/product/get_item_base_info"
PATH_MODEL_LIST = "/api/v2/product/get_model_list"
PATH_ORDER_LIST = "/api/v2/order/get_order_list"
PATH_ORDER_DETAIL = "/api/v2/order/get_order_detail"

_RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((name, bool(cond), detail))
    print(f"[mysql_sync] {'PASS' if cond else 'FAIL'} :: {name}" + (f" :: {detail}" if detail else ""))


def count(factory, model, *conds) -> int:
    s = factory()
    try:
        stmt = select(func.count()).select_from(model)
        for c in conds:
            stmt = stmt.where(c)
        return int(s.execute(stmt).scalar() or 0)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Seeding (dedicated random ids so repeated runs never collide)
# ---------------------------------------------------------------------------
def seed(factory, base: int) -> dict:
    org, user = base, base
    store_a, store_b = base, base + 1
    acct_a, acct_b = base, base + 1
    cred_a, cred_b = base, base + 1
    now = datetime.utcnow()
    with factory() as s:
        s.add_all(
            [
                Organization(id=org, name=f"Infra Probes {org}", slug=f"infra-probe-{org}"),
                User(id=user, email=f"infra{user}@example.com"),
                OrganizationMember(id=base + 1000000000, organization_id=org, user_id=user,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                Store(id=store_a, organization_id=org, platform=Platform.SHOPEE, name="Probe A",
                      external_store_id=str(store_a), region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id=str(store_a)),
                Store(id=store_b, organization_id=org, platform=Platform.SHOPEE, name="Probe B",
                      external_store_id=str(store_b), region="TW", status=StoreStatus.AUTHORIZED,
                      shop_type=ShopType.CROSS_BORDER, merchant_id=str(store_b)),
                PlatformAccount(id=acct_a, organization_id=org, store_id=store_a,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id=str(store_a), status=AccountStatus.CONNECTED),
                PlatformAccount(id=acct_b, organization_id=org, store_id=store_b,
                                platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                                external_account_id=str(store_b), status=AccountStatus.CONNECTED),
                PlatformCredential(id=cred_a, organization_id=org, platform_account_id=acct_a,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_INFRA_A_NOT_REAL",
                                   encryption_key_version=1, expires_at=now + timedelta(hours=1),
                                   rotated_at=now, status=AccountStatus.CONNECTED,
                                   scopes="product,order"),
                PlatformCredential(id=cred_b, organization_id=org, platform_account_id=acct_b,
                                   credential_type=CredentialType.ACCESS_TOKEN,
                                   secret_value="MOCK_ACCESS_TOKEN_INFRA_B_NOT_REAL",
                                   encryption_key_version=1, expires_at=now + timedelta(hours=1),
                                   rotated_at=now, status=AccountStatus.CONNECTED,
                                   scopes="product,order"),
            ]
        )
        s.commit()
    membership_cache.clear()
    return {"org": org, "user": user, "store_a": store_a, "store_b": store_b}


def svc(factory, ids, mock):
    s = factory()
    service = SyncService(s, TenantContext(organization_id=ids["org"], user_id=ids["user"], role="admin"),
                          client=mock)
    return service, s


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------
def seed_products(mock, item_ids, *, with_model_item=None, model_id=11):
    mock.pages[PATH_ITEM_LIST] = [[{"item_id": i, "item_status": "NORMAL", "update_time": 1700000000 + i}
                                  for i in item_ids]]
    base = []
    for i in item_ids:
        if with_model_item == i:
            base.append({"item_id": i, "item_name": f"P{i}", "item_sku": f"SKU{i}", "item_status": "NORMAL",
                         "has_model": True, "category_id": 10,
                         "stock_info_v2": {"summary_info": {"total_available_stock": 5, "total_reserved_stock": 1}}})
        else:
            base.append({"item_id": i, "item_name": f"P{i}", "item_sku": f"SKU{i}", "item_status": "NORMAL",
                         "has_model": False,
                         "stock_info_v2": {"summary_info": {"total_available_stock": 3}}})
    mock.static[PATH_ITEM_BASE] = {"item_list": base}
    if with_model_item is not None:
        mock.static[PATH_MODEL_LIST] = {"model": [
            {"item_id": with_model_item, "model_id": model_id, "model_sku": f"SKU{with_model_item}-R",
             "model_status": "NORMAL", "price_info": [],
             "stock_info_v2": {"summary_info": {"total_available_stock": 5}}},
        ]}


def seed_orders(mock):
    mock.static[PATH_ORDER_LIST] = {"mock": True, "more": False,
                                    "order_list": [{"order_sn": "SN1", "order_status": "READY_TO_SHIP"}]}
    mock.static[PATH_ORDER_DETAIL] = {"order_list": [{
        "order_sn": "SN1", "order_status": "READY_TO_SHIP", "currency": "TWD",
        "total_amount": 100.0, "create_time": 1700000000, "update_time": 1700000100,
        "recipient_address": {"name": "Alice", "phone": "0900000000", "full_address": "Taipei 101"},
        "item_list": [{"item_id": 1, "model_id": 11, "model_sku": "TS-RED",
                       "item_name": "T-Shirt", "quantity_purchased": 2}],
    }]}


def run_job(factory, ids, mock, store_id, resource, *, job_type="full", scope=None, resume=False):
    """Create + execute a sync job in one worker-like session. Returns serialized result."""
    s = factory()
    try:
        service = SyncService(s, TenantContext(organization_id=ids["org"], user_id=ids["user"], role="admin"),
                              client=mock)
        job, _ = service.create_job(store_id, resource, job_type=job_type, scope=scope)
        jid = int(job.id)
    finally:
        s.close()
    s = factory()
    try:
        service = SyncService(s, TenantContext(organization_id=ids["org"], user_id=ids["user"], role="admin"),
                              client=mock)
        out = service.run_job(jid, resume=resume)
        return jid, out
    finally:
        s.close()


def get_job(factory, jid):
    s = factory()
    try:
        return s.get(SyncJob, jid)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_unique_constraints(insp):
    expected = {
        "shopee_products": ("uq_shopee_products_org_store_item",
                            {"organization_id", "store_id", "external_item_id"}),
        "shopee_product_skus": ("uq_shopee_product_skus_org_store_key",
                                {"organization_id", "store_id", "sku_key"}),
        "shopee_orders": ("uq_shopee_orders_org_store_order",
                          {"organization_id", "store_id", "external_order_sn"}),
        "shopee_order_items": ("uq_shopee_order_items_org_store_order_line",
                               {"organization_id", "store_id", "order_id", "line_key"}),
        "shopee_inventory": ("uq_shopee_inventory_org_store_key",
                             {"organization_id", "store_id", "stock_key"}),
        "sync_jobs": ("uq_sync_jobs_org_idempotency", {"organization_id", "idempotency_key"}),
        "sync_cursors": ("uq_sync_cursors_org_store_resource",
                         {"organization_id", "store_id", "resource"}),
    }
    all_ok = True
    for table, (name, cols) in expected.items():
        uqs = insp.get_unique_constraints(table)
        found = None
        for u in uqs:
            ucols = set(u.get("column_names") or [])
            if u.get("name") == name or ucols == cols:
                found = (u.get("name"), ucols)
        ok = found is not None and found[1] == cols
        all_ok = all_ok and ok
        check(f"unique constraint {table}({name})", ok, f"found={found}")
    check("catalog/sync unique constraints present (DB enforced)", all_ok)


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        print("[mysql_sync] FAIL: DATABASE_URL missing")
        sys.exit(1)
    get_settings.cache_clear()
    engine = create_engine(url, future=True)
    if engine.dialect.name != "mysql":
        print(f"[mysql_sync] FAIL: dialect must be mysql, got {engine.dialect.name}")
        sys.exit(1)
    insp = inspect(engine)
    with engine.connect() as c:
        ver = c.exec_driver_sql("SELECT VERSION()").scalar()
        rev = c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
    print(f"[mysql_sync] server_version={ver} alembic_rev={rev}")
    check("server is MySQL 8.x", str(ver).startswith("8."), str(ver))

    factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    base = int(time.time()) % 100000 + 9000000
    ids = seed(factory, base)
    org, store_a, store_b = ids["org"], ids["store_a"], ids["store_b"]
    print(f"[mysql_sync] seeded org={org} store_a={store_a} store_b={store_b}")

    # 1) unique constraints
    test_unique_constraints(insp)

    # 2) product + SKU idempotent upsert
    mock = MockShopeeClient()
    seed_products(mock, [1, 2], with_model_item=1, model_id=11)
    jid1, out1 = run_job(factory, ids, mock, store_a, "products", job_type="full")
    p2 = count(factory, CatalogProduct, CatalogProduct.store_id == store_a,
               CatalogProduct.external_item_id.in_([1, 2]))
    skus1 = count(factory, CatalogProductSku, CatalogProductSku.store_id == store_a)
    check("product sync #1 success", out1["status"] == "success", out1["status"])
    check("product sync #1 created 2 products + 1 sku",
          p2 == 2 and skus1 == 1 and out1["stats"]["created"] == 3,
          f"products={p2} skus={skus1} created={out1['stats']['created']}")
    jid2, out2 = run_job(factory, ids, mock, store_a, "products", job_type="full")
    p2b = count(factory, CatalogProduct, CatalogProduct.store_id == store_a,
                CatalogProduct.external_item_id.in_([1, 2]))
    skus2 = count(factory, CatalogProductSku, CatalogProductSku.store_id == store_a)
    check("product sync #2 idempotent (no new rows, update-only)",
          out2["status"] == "success" and out2["stats"]["created"] == 0 and p2b == 2 and skus2 == 1,
          f"status={out2['status']} created={out2['stats']['created']} products={p2b} skus={skus2}")

    # 3) order + item idempotent upsert + PII masked
    omock = MockShopeeClient()
    seed_orders(omock)
    _, oo1 = run_job(factory, ids, omock, store_a, "orders", job_type="full")
    oc = count(factory, CatalogOrder, CatalogOrder.store_id == store_a)
    oic = count(factory, CatalogOrderItem, CatalogOrderItem.store_id == store_a)
    _, oo2 = run_job(factory, ids, omock, store_a, "orders", job_type="full")
    oc2 = count(factory, CatalogOrder, CatalogOrder.store_id == store_a)
    oic2 = count(factory, CatalogOrderItem, CatalogOrderItem.store_id == store_a)
    check("order sync idempotent + masked (no dup, PII masked)",
          oo1["status"] == "success" and oc == 1 and oic == 1 and oc2 == 1 and oic2 == 1,
          f"orders {oc}->{oc2} items {oic}->{oic2} status2={oo2['status']}")
    # read back PII
    s = factory()
    try:
        order = s.execute(select(CatalogOrder).where(CatalogOrder.store_id == store_a)).scalars().first()
        masked = (order.buyer_name_masked, order.buyer_phone_masked, order.buyer_address_masked)
        plain_leak = "Alice" in (order.buyer_name_masked or "") or "0900000000" in (order.buyer_phone_masked or "")
    finally:
        s.close()
    check("order PII masked in DB (no plaintext)", (not plain_leak) and all(m == "***MASKED***" for m in masked),
          str(masked))

    # 4) inventory unique snapshot: idempotent + None-does-not-overwrite + real-zero-overwrites
    imock = MockShopeeClient()
    seed_products(imock, [1, 2])
    _, i1 = run_job(factory, ids, imock, store_a, "inventory", job_type="full")
    inv_c1 = count(factory, CatalogInventory, CatalogInventory.store_id == store_a)
    _, i2 = run_job(factory, ids, imock, store_a, "inventory", job_type="full")
    inv_c2 = count(factory, CatalogInventory, CatalogInventory.store_id == store_a)
    check("inventory snapshot idempotent (update-not-insert)",
          i1["status"] == "success" and inv_c1 == 2 and inv_c2 == 2,
          f"rows {inv_c1}->{inv_c2} status2={i2['status']}")
    # item1: omit total_available_stock (None) -> must NOT overwrite known 5; item2: real 0 -> overwrite to 0
    zmock = MockShopeeClient()
    zmock.pages[PATH_ITEM_LIST] = [[{"item_id": 1, "item_status": "NORMAL", "update_time": 1700000000},
                                    {"item_id": 2, "item_status": "NORMAL", "update_time": 1700000000}]]
    zmock.static[PATH_ITEM_BASE] = {"item_list": [
        {"item_id": 1, "item_status": "NORMAL", "stock_info_v2": {"summary_info": {"total_reserved_stock": 1}}},
        {"item_id": 2, "item_status": "NORMAL", "stock_info_v2": {"summary_info": {"total_available_stock": 0}}},
    ]}
    run_job(factory, ids, zmock, store_a, "inventory", job_type="full")
    s = factory()
    try:
        rows = {r.external_item_id: r for r in
                s.execute(select(CatalogInventory).where(CatalogInventory.store_id == store_a)).scalars().all()}
        avail1, avail2 = rows[1].available, rows[2].available
    finally:
        s.close()
    # item1 known value = 3 (from the first inventory seed); zmock omits it (None) -> must stay 3.
    check("inventory None does not overwrite known value; real 0 overwrites (None != 0)",
          avail1 == 3 and avail2 == 0, f"item1.available={avail1} (exp 3) item2.available={avail2} (exp 0)")

    # 5) checkpoint / cursor-advance-after-commit (resume) on store_b
    cmock = MockShopeeClient()
    # 2 pages x 2 items; page_size=2 so mock paginates by offset//2; max_items=2 forces truncation.
    cmock.pages[PATH_ITEM_LIST] = [
        [{"item_id": 101, "item_status": "NORMAL", "update_time": 1700000100},
         {"item_id": 102, "item_status": "NORMAL", "update_time": 1700000102}],
        [{"item_id": 103, "item_status": "NORMAL", "update_time": 1700000103},
         {"item_id": 104, "item_status": "NORMAL", "update_time": 1700000104}],
    ]
    cmock.static[PATH_ITEM_BASE] = {"item_list": [
        {"item_id": i, "item_name": f"P{i}", "item_sku": f"SKU{i}", "item_status": "NORMAL", "has_model": False}
        for i in (101, 102, 103, 104)
    ]}
    scope = {"page_size": 2, "max_items": 2}
    jid_t, out_t = run_job(factory, ids, cmock, store_b, "products", job_type="full", scope=scope)
    tok_job = get_job(factory, jid_t)
    checkpoint = dict(tok_job.checkpoint or {})
    cur_before = None
    s = factory()
    try:
        cur = s.execute(select(SyncCursor).where(SyncCursor.store_id == store_b,
                                                 SyncCursor.resource == "products")).scalars().first()
        cur_before = cur.cursor_value if cur else None
    finally:
        s.close()
    part_count = count(factory, CatalogProduct, CatalogProduct.store_id == store_b)
    check("truncated full sync -> PARTIAL_SUCCESS + checkpoint offset",
          out_t["status"] == "partial_success" and checkpoint.get("offset") == 2,
          f"status={out_t['status']} checkpoint={checkpoint}")
    check("cursor NOT advanced on incomplete(truncated) run (advance-after-commit)",
          cur_before is None, f"cursor={cur_before} (exp None)")

    # resume the SAME job (jid_t) from its checkpoint (not a fresh job)
    s = factory()
    try:
        service = SyncService(s, TenantContext(organization_id=org, user_id=ids["user"], role="admin"),
                              client=cmock)
        out_r = service.run_job(jid_t, resume=True)
    finally:
        s.close()
    total_b = count(factory, CatalogProduct, CatalogProduct.store_id == store_b)
    s = factory()
    try:
        cur = s.execute(select(SyncCursor).where(SyncCursor.store_id == store_b,
                                                 SyncCursor.resource == "products")).scalars().first()
        cur_after = cur.cursor_value if cur else None
    finally:
        s.close()
    check("resume completes without duplicate + cursor advances on complete run",
          out_r["status"] == "success" and total_b == 4 and cur_after is not None,
          f"status={out_r['status']} total={total_b} cursor={cur_after}")

    # 6) reconciliation conservation on a clean success run
    rmock = MockShopeeClient()
    seed_products(rmock, [201, 202])
    jid_r, out_rc = run_job(factory, ids, rmock, store_a, "products", job_type="full")
    rec = out_rc.get("reconciliation") or {}
    accounted = (int(rec.get("created", 0)) + int(rec.get("updated", 0))
                 + int(rec.get("unchanged", 0)) + int(rec.get("failed", 0)))
    check("reconciliation conservation (platform_returned == sum of parts, balanced)",
          rec.get("platform_returned") == accounted and rec.get("balanced") is True,
          f"reconciliation={rec}")

    # 7) concurrency: two simultaneous inserts of same unique key -> exactly 1 wins
    conc_store = store_b
    new_item = 991001
    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    lock = threading.Lock()

    def _insert_worker():
        ss = factory()
        try:
            p = CatalogProduct(organization_id=org, store_id=conc_store, platform=Platform.SHOPEE,
                               external_item_id=new_item, item_name="race")
            ss.add(p)
            barrier.wait(timeout=10)
            try:
                ss.commit()
                with lock:
                    outcomes.append("ok")
            except IntegrityError:
                ss.rollback()
                with lock:
                    outcomes.append("dup")
        finally:
            ss.close()

    threads = [threading.Thread(target=_insert_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    ok_n = outcomes.count("ok")
    dup_n = outcomes.count("dup")
    race_rows = count(factory, CatalogProduct, CatalogProduct.store_id == conc_store,
                      CatalogProduct.external_item_id == new_item)
    check("concurrency: same unique key -> exactly 1 insert wins, other blocked by UNIQUE",
          ok_n == 1 and dup_n == 1 and race_rows == 1, f"outcomes={outcomes} rows={race_rows}")

    # 8) transaction atomicity: exception mid-sync rolls back uncommitted rows (job FAILED)
    class _FlakyMock(MockShopeeClient):
        def __init__(self, fail_path, fail_on):
            super().__init__()
            self._fail_path = fail_path
            self._fail_on = fail_on
            self._n = 0

        def call(self, api_path, method="GET", params=None):
            if api_path == self._fail_path:
                self._n += 1
                if self._n == self._fail_on:
                    raise RuntimeError("injected mid-sync failure")
            return super().call(api_path, method=method, params=params)

    fmock = _FlakyMock(PATH_ITEM_LIST, fail_on=2)
    fmock.pages[PATH_ITEM_LIST] = [
        [{"item_id": 301, "item_status": "NORMAL", "update_time": 1700000301},
         {"item_id": 302, "item_status": "NORMAL", "update_time": 1700000302}],
        [{"item_id": 303, "item_status": "NORMAL", "update_time": 1700000303}],
    ]
    fmock.static[PATH_ITEM_BASE] = {"item_list": [
        {"item_id": i, "item_name": f"P{i}", "item_sku": f"SKU{i}", "item_status": "NORMAL", "has_model": False}
        for i in (301, 302, 303)
    ]}
    jid_f, out_f = run_job(factory, ids, fmock, store_a, "products", job_type="full",
                           scope={"page_size": 2})
    persisted = count(factory, CatalogProduct, CatalogProduct.store_id == store_a,
                      CatalogProduct.external_item_id.in_([301, 302, 303]))
    check("transaction atomicity: mid-sync exception -> FAILED + no partial rows persisted",
          out_f["status"] == "failed" and persisted == 0,
          f"status={out_f['status']} persisted={persisted}")

    # ---- summary ----
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    failed = len(_RESULTS) - passed
    print(f"\n[mysql_sync] checks: {passed} passed, {failed} failed")
    if failed:
        print("[mysql_sync] RESULT: FAIL")
        sys.exit(1)
    print("[mysql_sync] RESULT: PASS - real MySQL8 sync unique/idempotency/cursor-atomic/reconciliation/"
          "concurrency/transaction verified")
    sys.exit(0)


if __name__ == "__main__":
    main()
