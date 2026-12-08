"""TASK-08 逐表行数探针（用于恢复前后数量核对）。连接给定 DATABASE_URL，输出 JSON。

用法::

    python scripts/db/table_counts.py --url mysql+pymysql://root:@127.0.0.1:3312/crossborder_restored
    python scripts/db/table_counts.py            # 从 DATABASE_URL 读取
"""
from __future__ import annotations

import argparse
import json
import os
import sys

TABLES = [
    "organizations", "users", "organization_members", "stores",
    "shopee_products", "shopee_product_skus", "shopee_orders", "shopee_order_items",
    "shopee_inventory", "operation_reports", "operation_suggestions", "alembic_version",
]


def counts(url: str) -> dict:
    from sqlalchemy import create_engine, inspect, text
    engine = create_engine(url, future=True)
    out: dict[str, int] = {}
    try:
        existing = set(inspect(engine).get_table_names())
        with engine.connect() as conn:
            for t in TABLES:
                if t in existing:
                    out[t] = conn.execute(text(f"SELECT COUNT(*) FROM `{t}`")).scalar_one()
                else:
                    out[t] = -1  # table missing
    finally:
        engine.dispose()
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=os.environ.get("DATABASE_URL", ""))
    args = p.parse_args()
    if not args.url:
        print("[table_counts] ERROR: --url or DATABASE_URL required")
        return 1
    print(json.dumps({"url_db": args.url.rsplit("/", 1)[-1], "counts": counts(args.url)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
