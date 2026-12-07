"""MySQL 8 account bootstrap + audit_grants.sql application (real MySQL 8).

Subcommands:
  init-users     Create database `crossborder` (if missing) and two SEPARATE accounts:
                   - crossborder_migrator : DDL + DML on crossborder.* (migration account)
                   - crossborder_app      : NO privileges yet (runtime account)
  apply-grants   Execute the real backend/alembic/audit_grants.sql (revoke-all + per-table
                 minimal DML grant for crossborder_app; audit_logs -> SELECT,INSERT only).
  show-grants    Print SHOW GRANTS for both accounts.

Connection info comes from env:
  ADMIN_URL           root/admin DSN for bootstrap (mysql+pymysql://... no db or db=crossborder)
  APP_DATABASE_URL    runtime account DSN
  MIGRATOR_DATABASE_URL migration account DSN
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pymysql
from sqlalchemy.engine import make_url

# repo root = parents[3] of .../scripts/infra/probes/mysql_accounts.py
GRANTS_SQL = str(Path(__file__).resolve().parents[3] / "backend" / "alembic" / "audit_grants.sql")


def admin_conn():
    u = make_url(os.environ["ADMIN_URL"])
    return pymysql.connect(
        host=u.host, port=u.port or 3306, user=u.username,
        password=u.password or "", autocommit=True,
    )


def _acct(url_env: str):
    u = make_url(os.environ[url_env])
    return f"'{u.username}'@'%'", (u.password or "")


def cmd_init_users() -> None:
    u = make_url(os.environ["ADMIN_URL"])
    db = u.database or "crossborder"
    mig_user, mig_pw = _acct("MIGRATOR_DATABASE_URL")
    app_user, app_pw = _acct("APP_DATABASE_URL")
    conn = admin_conn()
    with conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        for user, pw in ((mig_user, mig_pw), (app_user, app_pw)):
            cur.execute(f"CREATE USER IF NOT EXISTS {user} IDENTIFIED WITH mysql_native_password BY '{pw}'")
            cur.execute(f"ALTER USER {user} IDENTIFIED WITH mysql_native_password BY '{pw}'")
        # migrator: full DDL + DML on the schema (migration-only account)
        cur.execute(f"GRANT CREATE, ALTER, DROP, INDEX, REFERENCES, SELECT, INSERT, UPDATE, DELETE ON `{db}`.* TO {mig_user}")
        # app: start with NO privileges (audit_grants.sql grants minimal DML afterwards)
        cur.execute(f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM {app_user}")
        cur.execute("FLUSH PRIVILEGES")
    conn.close()
    print(f"[mysql_accounts] init-users OK: db={db} migrator={mig_user} app={app_user} (app has no privs yet)")


def cmd_apply_grants() -> None:
    with open(GRANTS_SQL, "r", encoding="utf-8") as fh:
        raw = fh.read()
    # strip full-line SQL comments, then split on ';'
    lines = [ln for ln in raw.splitlines() if not ln.strip().startswith("--")]
    body = "\n".join(lines)
    stmts = [s.strip() for s in body.split(";") if s.strip()]
    conn = admin_conn()
    ok = 0
    errors = []
    with conn.cursor() as cur:
        for s in stmts:
            try:
                cur.execute(s)
                ok += 1
            except Exception as exc:  # noqa: BLE001
                errors.append((s.splitlines()[0][:80], str(exc)))
    conn.close()
    print(f"[mysql_accounts] apply-grants: executed {ok} statement(s) from audit_grants.sql, errors={len(errors)}")
    for head, err in errors:
        print(f"  ERR {head}: {err}")
    if errors:
        sys.exit(1)


def cmd_show_grants() -> None:
    conn = admin_conn()
    for env in ("MIGRATOR_DATABASE_URL", "APP_DATABASE_URL"):
        acct, _ = _acct(env)
        with conn.cursor() as cur:
            cur.execute(f"SHOW GRANTS FOR {acct}")
            rows = cur.fetchall()
        print(f"[mysql_accounts] SHOW GRANTS FOR {acct}:")
        for r in rows:
            print("   ", r[0])
    conn.close()


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "init-users":
        cmd_init_users()
    elif cmd == "apply-grants":
        cmd_apply_grants()
    elif cmd == "show-grants":
        cmd_show_grants()
    else:
        sys.exit("usage: mysql_accounts.py {init-users|apply-grants|show-grants}")


if __name__ == "__main__":
    main()
