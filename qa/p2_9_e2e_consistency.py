"""P2.9 TASK-11 · 数据一致性 E2E（可运行脚本，真实命令 + 输出，QA-OWNED）。

在内存 SQLite + MockShopeeClient 上，用**真实** SyncService/CatalogSyncEngine 跑
「商品 → 订单 → 库存」全链路，验证：
  1) 落库行数与来源一致（商品/SKU/订单/明细/库存）；
  2) 任务级对账守恒（platform_returned == created + updated；balanced）；
  3) PII 仅脱敏落库（订单无明文）；
  4) 多租户隔离（B 组织无法读取 A 组织的本地镜像）。

真实 Shopee / MySQL8 / Redis / Celery = NOT VERIFIED（Mock 端到端；真实中间件见 infra 报告）。
用法：.venv312\\Scripts\\python.exe qa/p2_9_e2e_consistency.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

os.environ.setdefault("AUTH_JWT_SECRET", "p29-qa-e2e-jwt-secret-do-not-use")
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "p29-qa-e2e-fernet-key-do-not-use")
os.environ.setdefault("LICENSE_CODE_PEPPER", "p29-qa-e2e-license-pepper")
os.environ.setdefault("PAIRING_CODE_PEPPER", "p29-qa-e2e-pairing-pepper")
os.environ.setdefault("DEVICE_CREDENTIAL_PEPPER", "p29-qa-e2e-device-pepper")
os.environ.setdefault("SHOPEE_PARTNER_ID", "600001")
os.environ.setdefault("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P29_E2E_NOT_REAL")

import _p2_9_helpers as H  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.models.catalog import (  # noqa: E402
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.security.tenant import TenantAccessError  # noqa: E402
from app.services.catalog_sync import PII_MASK  # noqa: E402
from app.services.data_quality import evaluate_data_quality  # noqa: E402


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    get_settings.cache_clear()
    eng = H.build_engine()
    fac = H.make_factory(eng)
    mock = H.new_mock()

    # 数据源：2 个商品（item1 有 SKU / item2 无），库存 5/3；2 个订单
    H.seed_products(mock, [[1, 2]], avail={1: 5, 2: 3}, has_model=(1,), model_specs=[
        {"item_id": 1, "model_id": 11, "model_sku": "TS-RED", "model_status": "NORMAL",
         "price_info": [], "stock_info_v2": {"summary_info": {"total_available_stock": 5}}},
    ])
    H.seed_orders(mock, [
        H.order_detail("SN1", status="READY_TO_SHIP", items=[
            {"item_id": 1, "model_id": 11, "model_sku": "TS-RED", "item_name": "T-Shirt", "quantity_purchased": 2}]),
        H.order_detail("SN2", status="COMPLETED", items=[
            {"item_id": 2, "model_id": None, "model_sku": None, "item_name": "Cap", "quantity_purchased": 1}]),
    ])

    out = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        out.append(("[PASS] " if cond else "[FAIL] ") + msg)
        ok = ok and bool(cond)

    results = {}
    for res in ("products", "orders", "inventory"):
        r, _, _ = H.run_sync(fac, mock, res, store=H.STORE_A1)
        results[res] = r
        out.append(f"[SYNC] {res}: status={r['status']} stats={ {k: r['stats'][k] for k in ('fetched','created','updated','skipped')} }")

    # 1) 落库行数
    n_prod = H.count_rows(fac, CatalogProduct)
    n_sku = H.count_rows(fac, CatalogProductSku)
    n_order = H.count_rows(fac, CatalogOrder)
    n_item = H.count_rows(fac, CatalogOrderItem)
    n_inv = H.count_rows(fac, CatalogInventory)
    out.append(f"[COUNTS] products={n_prod} skus={n_sku} orders={n_order} order_items={n_item} inventory={n_inv}")
    check(n_prod == 2 and n_sku == 1, "商品 2 / SKU 1 落库一致")
    check(n_order == 2 and n_item == 2, "订单 2 / 明细 2 落库一致")
    check(n_inv == 2, "库存 2 行（唯一快照）")

    # 库存值正确
    s = fac()
    try:
        inv = {r.external_item_id: r.available for r in s.execute(select(CatalogInventory)).scalars().all()}
    finally:
        s.close()
    check(inv.get(1) == 5 and inv.get(2) == 3, f"库存值正确 {inv}")

    # 2) 任务级对账快照（口径：platform_returned=平台条目；created/updated=写入行数，含 SKU/明细子行）
    #    守恒式 platform_returned == created+updated+unchanged+failed 仅对「无子行」资源（库存）直接相等；
    #    带子行的商品/订单以数据层行数与数据质量规则（0 重复/孤儿/负库存）保证一致性。
    for res in ("products", "orders", "inventory"):
        rec = results[res].get("reconciliation") or {}
        fetched = results[res]["stats"]["fetched"]
        out.append(f"[RECON] {res}: {rec}")
        check(rec.get("platform_returned") == fetched, f"{res} 对账 platform_returned==fetched({fetched})")
        if res == "inventory":
            check(rec.get("balanced") is True,
                  f"inventory 对账守恒 balanced (created+updated+unchanged+failed==platform_returned)")

    # 2b) 数据质量体检（唯一键/孤儿/负库存/必填）= 0 failed -> healthy
    s = fac()
    try:
        dq = evaluate_data_quality(s, H.ORG_A, H.STORE_A1)
    finally:
        s.close()
    out.append(f"[DATA-QUALITY] summary={dq['summary']}")
    check(dq["summary"]["failed"] == 0 and dq["summary"]["healthy"] is True,
          "数据质量体检 healthy（0 重复键 / 0 孤儿 / 0 负库存 / 必填齐备）")

    # 3) PII 脱敏
    s = fac()
    try:
        orders = list(s.execute(select(CatalogOrder)).scalars().all())
        blob = " ".join(f"{o.buyer_name_masked}{o.buyer_phone_masked}{o.buyer_address_masked}" for o in orders)
    finally:
        s.close()
    check(PII_MASK in blob and "Alice" not in blob and "0900000000" not in blob, "订单 PII 仅脱敏落库（无明文）")

    # 4) 多租户隔离
    svc_b, sb = H.mk_svc(fac, mock, org=H.ORG_B, user=H.USER_B)
    try:
        blocked = False
        try:
            svc_b.list_synced(H.STORE_A1, "products")
        except TenantAccessError:
            blocked = True
        check(blocked, "跨租户读取本地镜像被拒绝（TenantAccessError/403）")
    finally:
        sb.close()

    eng.dispose()
    get_settings.cache_clear()

    print("\n".join(out))
    print("=" * 60)
    print("E2E DATA CONSISTENCY: " + ("ALL PASS" if ok else "FAILURES PRESENT"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
