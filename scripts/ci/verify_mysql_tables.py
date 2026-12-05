"""CI: 断言 Alembic 迁移落在真实 MySQL 8（非 SQLite）且包含关键表。"""
from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, inspect, text

REQUIRED_TABLES = {
    "users",
    "organizations",
    "platform_credentials",
    "order_buyer_pii",
    "audit_logs",
    "approval_requests",
    "alembic_version",
}


def main() -> None:
    db_url = os.environ.get("DATABASE_URL", "")
    if not db_url:
        sys.exit("[verify_mysql_tables] DATABASE_URL missing")
    engine = create_engine(db_url)
    if engine.dialect.name != "mysql":
        sys.exit(f"[verify_mysql_tables] MUST be MySQL, got {engine.dialect.name}")

    tables = set(inspect(engine).get_table_names())
    missing = REQUIRED_TABLES - tables
    if missing:
        sys.exit(f"[verify_mysql_tables] missing tables: {sorted(missing)}")

    with engine.connect() as conn:
        version = conn.execute(text("SELECT VERSION()")).scalar()
        alembic_rev = conn.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar()
    print(f"[verify_mysql_tables] MySQL version={version}")
    print(f"[verify_mysql_tables] tables={len(tables)} alembic_rev={alembic_rev}")
    print("[verify_mysql_tables] OK: real MySQL schema migrated")


if __name__ == "__main__":
    main()
