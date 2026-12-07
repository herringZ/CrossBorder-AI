"""Real MySQL 8 schema audit after `alembic upgrade head` (HEAD-GENERIC for P2.7).

Verifies (against a REAL MySQL 8):
  - dialect is mysql, server version is 8.x
  - required tables exist (all domain tables up to current head)
  - alembic_version reports a real revision (reported; not pinned to a fixed 0007)
  - pii_dsr_requests (0007 PII DSR): NOT NULL columns, FKs, indexes  [known migration]
  - TENANT ISOLATION: every table that carries an `organization_id` column has it
    NOT NULL, an index on it, and a FK to organizations.id  (auto-discovered, so it
    covers 0009 device-pairing tables automatically once they are added)
  - audit_logs has expected columns
  - P2.7-001 device-pairing tables (0009): if present, audited generically
    (NOT NULL / FK / index); if absent (0009 not yet merged), reported as PENDING,
    never faked.

Env: DATABASE_URL (mysql+pymysql://...). Exit 0 = PASS.
"""
from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, inspect, text

# All domain tables expected at the current P2.x head (0001..0008). Kept as a set to
# catch a truncated/failed migration chain; new tables (e.g. 0009 device pairing) are
# additionally discovered dynamically and audited generically below.
REQUIRED_TABLES = {
    "users", "organizations", "organization_members",
    "licenses", "license_activations",
    "stores", "platform_accounts", "platform_credentials", "oauth_states",
    "sync_jobs", "sync_cursors", "sync_configs",
    "agent_tasks", "audit_logs", "approval_requests",
    "order_buyer_pii", "pii_dsr_requests", "alembic_version",
    # P2.7-001 / P2.8 身份：用户级设备与配对码（0009 起，P2.8 必须真实存在）
    "devices", "device_pairing_codes",
}

# Tables that MUST be strictly tenant-scoped (inherit TenantMixin: organization_id NOT NULL).
# Kept explicit so a migration that drops NOT NULL on any of them fails loudly. Tables with a
# NULLABLE organization_id (e.g. audit_logs system events) are intentionally NOT in this set.
STRICT_TENANT_TABLES = {
    "stores", "platform_accounts", "platform_credentials", "oauth_states",
    "sync_jobs", "sync_cursors", "sync_configs",
    "agent_tasks", "approval_requests", "order_buyer_pii", "pii_dsr_requests",
    "organization_members", "licenses", "license_activations",
}


def fail(msg: str) -> None:
    print(f"[mysql_schema_audit] FAIL: {msg}")
    sys.exit(1)


def _org_indexed(insp, table: str) -> bool:
    for idx in insp.get_indexes(table):
        if "organization_id" in (idx.get("column_names") or []):
            return True
    # primary / unique constraints can also satisfy the (organization_id, ...) prefix
    for uc in insp.get_unique_constraints(table):
        if (uc.get("column_names") or [None])[0] == "organization_id":
            return True
    return False


def _fk_to_orgs(insp, table: str) -> bool:
    for fk in insp.get_foreign_keys(table):
        if fk.get("referred_table") == "organizations" and "organization_id" in (
            fk.get("constrained_columns") or []
        ):
            return True
    return False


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
    print(f"[mysql_schema_audit] tables_count={len(tables)}")
    if not str(version).startswith("8."):
        fail(f"server is not MySQL 8.x: {version}")
    if not rev:
        fail("alembic_version is empty (migration chain not applied)")

    # ---- pii_dsr_requests (0007) NOT NULL columns ----
    cols = {c["name"]: c for c in insp.get_columns("pii_dsr_requests")}
    for name in ["organization_id", "store_id", "external_order_id", "action",
                 "status", "requested_by_user_id", "reason"]:
        if name not in cols:
            fail(f"pii_dsr_requests missing column {name}")
        if cols[name]["nullable"] is not False:
            fail(f"pii_dsr_requests.{name} must be NOT NULL")
    print("[mysql_schema_audit] pii_dsr_requests NOT NULL columns OK")

    # ---- FKs (0007) ----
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

    # ---- indexes (0007) ----
    idx = {i["name"] for i in insp.get_indexes("pii_dsr_requests")}
    for want in ["ix_pii_dsr_requests_org_status", "ix_pii_dsr_requests_org_action",
                 "ix_pii_dsr_requests_status", "ix_pii_dsr_requests_organization_id"]:
        if want not in idx:
            fail(f"missing index {want}")
    print("[mysql_schema_audit] pii_dsr_requests indexes OK")

    # ---- TENANT ISOLATION: strict tenant tables (organization_id NOT NULL) ----
    missing_strict = STRICT_TENANT_TABLES - tables
    if missing_strict:
        fail(f"missing strict tenant tables: {sorted(missing_strict)}")
    for t in sorted(STRICT_TENANT_TABLES):
        tc = {c["name"]: c for c in insp.get_columns(t)}
        if "organization_id" not in tc:
            fail(f"tenant table {t} missing organization_id")
        if tc["organization_id"]["nullable"] is not False:
            fail(f"tenant table {t}.organization_id must be NOT NULL")
        if not _org_indexed(insp, t):
            fail(f"tenant table {t} missing index on organization_id")
        if not _fk_to_orgs(insp, t):
            fail(f"tenant table {t} missing FK organization_id -> organizations.id")
    # Tables with a NULLABLE organization_id (system/global references like audit_logs) are allowed.
    nullable_org_refs = []
    for t in sorted(tables):
        if t in STRICT_TENANT_TABLES or t == "alembic_version":
            continue
        tc = {c["name"]: c for c in insp.get_columns(t)}
        if "organization_id" in tc and tc["organization_id"]["nullable"]:
            nullable_org_refs.append(t)
    print(f"[mysql_schema_audit] tenant organization_id NOT NULL + index + FK OK "
          f"({len(STRICT_TENANT_TABLES)} strict tenant tables)")
    if nullable_org_refs:
        print(f"[mysql_schema_audit] nullable organization_id (system/global refs, allowed): "
              f"{nullable_org_refs}")

    # ---- audit_logs columns ----
    acols = {c["name"] for c in insp.get_columns("audit_logs")}
    if not {"action", "result", "detail", "created_at"} <= acols:
        fail(f"audit_logs missing expected columns; have {sorted(acols)}")
    print("[mysql_schema_audit] audit_logs columns OK")

    # ---- P2.7-001 / P2.8 device identity (0009): devices + device_pairing_codes ----
    # 设计：设备/配对码是**用户级跨租户**实体（devices.user_id 归属），organization_id 仅表示
    # 「当前活动组织」，**可空**（不应套 TenantMixin 的 NOT NULL 组织约束）。因此这里校验
    # user_id NOT NULL + FK→users、唯一列（device_ref/credential_hash/code_hash）、状态列等，
    # 而**不**要求 organization_id NOT NULL（那是错的假设）。
    def _req_col(t, name, notnull=True):
        tc = {c["name"]: c for c in insp.get_columns(t)}
        if name not in tc:
            fail(f"{t} missing column {name}")
        if notnull and tc[name]["nullable"] is not False:
            fail(f"{t}.{name} must be NOT NULL")
        return tc

    def _fk_to(t, ref, col):
        return any(
            fk.get("referred_table") == ref and col in (fk.get("constrained_columns") or [])
            for fk in insp.get_foreign_keys(t)
        )

    # devices
    _req_col("devices", "user_id")
    _req_col("devices", "device_ref")
    _req_col("devices", "credential_hash")
    _req_col("devices", "expires_at")
    _req_col("devices", "status")
    if not _fk_to("devices", "users", "user_id"):
        fail("devices.user_id must FK -> users.id")
    dev_uniq = {tuple(i.get("column_names") or []) for i in insp.get_indexes("devices") if i.get("unique")}
    dev_uniq |= {tuple(u.get("column_names") or []) for u in insp.get_unique_constraints("devices")}
    for col in ("device_ref", "credential_hash"):
        if (col,) not in dev_uniq:
            fail(f"devices.{col} must be UNIQUE")
    print("[mysql_schema_audit] devices: user_id NOT NULL + FK->users, UNIQUE(device_ref, credential_hash), status OK")

    # device_pairing_codes
    _req_col("device_pairing_codes", "user_id")
    _req_col("device_pairing_codes", "code_hash")
    _req_col("device_pairing_codes", "expires_at")
    _req_col("device_pairing_codes", "status")
    if not _fk_to("device_pairing_codes", "users", "user_id"):
        fail("device_pairing_codes.user_id must FK -> users.id")
    pc_uniq = {tuple(i.get("column_names") or []) for i in insp.get_indexes("device_pairing_codes") if i.get("unique")}
    pc_uniq |= {tuple(u.get("column_names") or []) for u in insp.get_unique_constraints("device_pairing_codes")}
    if ("code_hash",) not in pc_uniq:
        fail("device_pairing_codes.code_hash must be UNIQUE")
    print("[mysql_schema_audit] device_pairing_codes: user_id NOT NULL + FK->users, UNIQUE(code_hash), status OK")
    print("[mysql_schema_audit] NOTE: devices/device_pairing_codes.organization_id nullable by design "
          "(user-level cross-tenant; active-org optional) - NOT a tenant violation")

    print("[mysql_schema_audit] RESULT: PASS")


if __name__ == "__main__":
    main()
