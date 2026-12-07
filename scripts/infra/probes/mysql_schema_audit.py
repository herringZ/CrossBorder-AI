"""Real MySQL 8 schema audit after `alembic upgrade head`.

Verifies (against a REAL MySQL 8):
  - dialect is mysql, server version is 8.x
  - required tables exist, alembic_version == 0007_pii_dsr_requests (full chain applied)
  - pii_dsr_requests (0007 PII DSR): NOT NULL columns, FKs, indexes
  - tenant isolation column organization_id is NOT NULL on tenant tables
  - audit_logs has expected columns

Env: DATABASE_URL (mysql+pymysql://...). Exit 0 = PASS.
"""
from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, inspect, text

REQUIRED_TABLES = {
    "users", "organizations", "platform_credentials", "order_buyer_pii",
    "audit_logs", "approval_requests", "pii_dsr_requests", "alembic_version",
    "stores", "agent_tasks", "licenses", "oauth_states", "organization_members",
    "license_activations", "platform_accounts", "sync_cursors", "sync_jobs",
}
HEAD_REV = "0007_pii_dsr_requests"
TENANT_TABLES = [
    "stores", "platform_credentials", "order_buyer_pii", "pii_dsr_requests",
    "sync_jobs", "approval_requests", "agent_tasks",
]


def fail(msg: str) -> None:
    print(f"[mysql_schema_audit] FAIL: {msg}")
    sys.exit(1)


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        fail("DATABASE_URL missing")
    engine = create_engine(url)
    if engine.dialect.name != "mysql":
        fail(f"dialect must be mysql, got {engine.dialect.name}")

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    missing = REQUIRED_TABLES - tables
    if missing:
        fail(f"missing tables: {sorted(missing)}")

    with engine.connect() as conn:
        version = conn.execute(text("SELECT VERSION()")).scalar()
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    print(f"[mysql_schema_audit] server_version={version} alembic_rev={rev}")
    if not str(version).startswith("8."):
        fail(f"server is not MySQL 8.x: {version}")
    if rev != HEAD_REV:
        fail(f"alembic head is {rev!r}, expected {HEAD_REV!r}")

    # ---- pii_dsr_requests (0007) NOT NULL columns ----
    cols = {c["name"]: c for c in insp.get_columns("pii_dsr_requests")}
    for name in ["organization_id", "store_id", "external_order_id", "action",
                 "status", "requested_by_user_id", "reason"]:
        if name not in cols:
            fail(f"pii_dsr_requests missing column {name}")
        if cols[name]["nullable"] is not False:
            fail(f"pii_dsr_requests.{name} must be NOT NULL")
    print("[mysql_schema_audit] pii_dsr_requests NOT NULL columns OK")

    # ---- FKs ----
    fks = insp.get_foreign_keys("pii_dsr_requests")
    fk_pairs = {(fk["referred_table"], tuple(fk["constrained_columns"])) for fk in fks}
    need_fks = {
        ("organizations", ("organization_id",)),
        ("stores", ("store_id",)),
        ("approval_requests", ("approval_id",)),
    }
    if not need_fks <= fk_pairs:
        fail(f"missing FKs: {sorted(need_fks - fk_pairs)}")
    print("[mysql_schema_audit] pii_dsr_requests foreign keys OK")

    # ---- indexes ----
    idx = {i["name"] for i in insp.get_indexes("pii_dsr_requests")}
    for want in ["ix_pii_dsr_requests_org_status", "ix_pii_dsr_requests_org_action",
                 "ix_pii_dsr_requests_status", "ix_pii_dsr_requests_organization_id"]:
        if want not in idx:
            fail(f"missing index {want}")
    print("[mysql_schema_audit] pii_dsr_requests indexes OK")

    # ---- tenant column NOT NULL ----
    for t in TENANT_TABLES:
        if t not in tables:
            continue
        tc = {c["name"]: c for c in insp.get_columns(t)}
        if "organization_id" not in tc:
            fail(f"tenant table {t} missing organization_id")
        if tc["organization_id"]["nullable"] is not False:
            fail(f"tenant table {t}.organization_id must be NOT NULL")
    print("[mysql_schema_audit] tenant organization_id NOT NULL OK")

    # ---- audit_logs columns ----
    acols = {c["name"] for c in insp.get_columns("audit_logs")}
    if not {"action", "result", "detail", "created_at"} <= acols:
        fail(f"audit_logs missing expected columns; have {sorted(acols)}")
    print("[mysql_schema_audit] audit_logs columns OK")

    print("[mysql_schema_audit] RESULT: PASS")


if __name__ == "__main__":
    main()
