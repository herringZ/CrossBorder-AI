"""TASK-08/09 恢复演练数据播种（真实 ORM，写入已迁移的 MySQL 源库）。

在已完成 ``alembic upgrade head`` 的 MySQL 上插入一组**跨租户**代表性业务数据：
组织 / 用户 / 成员 / 店铺 / 商品 / SKU / 订单 / 订单明细 / 库存 / 运营报告 / 运营建议。
目的：给备份→恢复演练一个可逐表核对数量与租户隔离的真实数据面。

用法（由 restore_drill.ps1 调用）::

    DATABASE_URL=mysql+pymysql://root:@127.0.0.1:3311/crossborder_src \
      python scripts/db/seed_drill_data.py

输出：stdout 打印 ``{"counts": {table: n}, "org_ids": [...], "total_rows": N}``。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from sqlalchemy import create_engine, select, func  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models.organization import Organization, OrganizationMember  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.store import Store  # noqa: E402
from app.models.catalog import (  # noqa: E402
    CatalogProduct, CatalogProductSku, CatalogOrder, CatalogOrderItem, CatalogInventory,
)
from app.models.operation_suggestion import OperationSuggestion  # noqa: E402
from app.models.operation_report import OperationReport  # noqa: E402
from app.models.enums import (  # noqa: E402
    OrganizationStatus, MemberRole, MemberStatus, StoreStatus, OperationSuggestionStatus,
    SuggestionPriority,
)

COUNT_TABLES = [
    "organizations", "users", "organization_members", "stores",
    "shopee_products", "shopee_product_skus", "shopee_orders", "shopee_order_items",
    "shopee_inventory", "operation_reports", "operation_suggestions",
]


def seed(database_url: str) -> dict:
    engine = create_engine(database_url, future=True)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with Session(engine, expire_on_commit=False) as s:
        org_a = Organization(name="Drill Org A", slug="drill-org-a", status=OrganizationStatus.ACTIVE)
        org_b = Organization(name="Drill Org B", slug="drill-org-b", status=OrganizationStatus.ACTIVE)
        s.add_all([org_a, org_b]); s.flush()
        org_a_id, org_b_id = org_a.id, org_b.id

        user = User(email="drill-owner@example.com", display_name="Drill Owner")
        s.add(user); s.flush()
        s.add(OrganizationMember(organization_id=org_a.id, user_id=user.id,
                                 role=MemberRole.OWNER, status=MemberStatus.ACTIVE)); s.flush()

        store_a = Store(organization_id=org_a.id, name="Drill Store A", external_store_id="S-DRILL-A",
                        region="TW", status=StoreStatus.ACTIVE)
        store_b = Store(organization_id=org_b.id, name="Drill Store B", external_store_id="S-DRILL-B",
                        region="SG", status=StoreStatus.ACTIVE)
        s.add_all([store_a, store_b]); s.flush()

        # products + skus (org A)
        products = []
        for i in range(1, 4):
            p = CatalogProduct(organization_id=org_a.id, store_id=store_a.id,
                               external_item_id=1000 + i, item_name=f"Drill Product {i}",
                               item_sku=f"SKU-A-{i}", item_status="NORMAL")
            products.append(p)
        s.add_all(products); s.flush()
        for p in products:
            s.add(CatalogProductSku(organization_id=org_a.id, store_id=store_a.id, product_id=p.id,
                                    sku_key=f"{p.external_item_id}:m1", external_item_id=p.external_item_id,
                                    external_model_id=1, model_sku=f"M-{p.external_item_id}",
                                    model_status="NORMAL"))
        s.flush()

        # orders + items (org A)
        for n in range(1, 3):
            o = CatalogOrder(organization_id=org_a.id, store_id=store_a.id,
                             external_order_sn=f"ORD-DRILL-{n:03d}", order_status="READY_TO_SHIP",
                             currency="TWD", total_amount=100 * n,
                             buyer_name_masked="***MASKED***", buyer_phone_masked="***MASKED***")
            s.add(o); s.flush()
            for ln in range(1, 3):
                s.add(CatalogOrderItem(organization_id=org_a.id, store_id=store_a.id, order_id=o.id,
                                       line_key=f"100{ln}:1", external_item_id=1000 + ln, external_model_id=1,
                                       item_name=f"Drill Product {ln}", quantity_purchased=ln))
        s.flush()

        # inventory (org A)
        for i in range(1, 4):
            s.add(CatalogInventory(organization_id=org_a.id, store_id=store_a.id,
                                   stock_key=f"{1000 + i}:", external_item_id=1000 + i,
                                   available=50 - i, reserved=i))
        s.flush()

        # AI report + suggestion (org A)
        s.add(OperationReport(organization_id=org_a.id, store_id=store_a.id, report_type="daily",
                              status="ready", trigger="manual", idempotency_key="drill-daily-2026-12-08",
                              period_label="2026-12-08", summary="Drill daily report",
                              content={"sales": 1234, "orders": 2}, generated_at=now))
        s.add(OperationSuggestion(organization_id=org_a.id, store_id=store_a.id,
                                  status=OperationSuggestionStatus.PENDING, priority=SuggestionPriority.HIGH,
                                  source="analysis", source_ref="drill:finding:1",
                                  title="Drill suggestion: restock item 1001",
                                  detail="Available stock below threshold"))
        s.commit()

        counts = {}
        for t in COUNT_TABLES:
            counts[t] = s.execute(select(func.count()).select_from(_table(s, t))).scalar_one()
        total = sum(counts.values())
    engine.dispose()
    return {"counts": counts, "org_ids": [org_a_id, org_b_id], "total_rows": total}


def _table(session: Session, name: str):
    from sqlalchemy import Table, MetaData
    return Table(name, MetaData(), autoload_with=session.get_bind())


def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        print("[seed] ERROR: DATABASE_URL required")
        return 1
    result = seed(url)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
