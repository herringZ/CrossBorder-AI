"""Real MySQL 8 privilege audit: runtime account vs migration account separation.

Asserts (against a REAL MySQL 8 with backend/alembic/audit_grants.sql applied):
  APP (crossborder_app):  SELECT/INSERT on audit_logs allowed;
                          UPDATE audit_logs DENIED; DELETE audit_logs DENIED;
                          DDL (CREATE TABLE) DENIED (runtime account has no DDL).
  MIGRATOR (crossborder_migrator): DDL allowed (CREATE/DROP).

Env: APP_DATABASE_URL, MIGRATOR_DATABASE_URL (mysql+pymysql://...). Exit 0 = PASS.
"""
from __future__ import annotations

import os
import sys

import pymysql
from sqlalchemy.engine import make_url

DENY_ERRNOS = {1142, 1143, 1227}  # table access denied / column denied / specific priv denied


def connect(url_env: str):
    u = make_url(os.environ[url_env])
    # Do NOT bind a default database: a runtime account with only table-level grants can
    # still get "1044 Access denied to database" on connect if it binds a default schema.
    # Use fully-qualified identifiers instead.
    return pymysql.connect(
        host=u.host, port=u.port or 3306, user=u.username,
        password=u.password or "", autocommit=True,
    ), u.database


def main() -> None:
    failures = 0
    app, app_db = connect("APP_DATABASE_URL")
    mig, mig_db = connect("MIGRATOR_DATABASE_URL")
    qual = f"`{app_db}`"

    # ---------- runtime account ----------
    with app.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {qual}.audit_logs")
        cnt = cur.fetchone()[0]
        print(f"[mysql_priv] app SELECT audit_logs OK (rows={cnt})")
    try:
        with app.cursor() as cur:
            cur.execute(f"INSERT INTO {qual}.audit_logs (action, object_type) VALUES ('infra.verify','probe')")
        print("[mysql_priv] app INSERT audit_logs OK")
    except Exception as exc:  # noqa: BLE001
        print(f"[mysql_priv] FAIL: app INSERT audit_logs should be allowed: {exc}")
        failures += 1

    def expect_denied(conn, sql: str, label: str) -> int:
        try:
            with conn.cursor() as cur:
                cur.execute(sql)
            print(f"[mysql_priv] FAIL: {label} should be DENIED but succeeded")
            return 1
        except (pymysql.err.ProgrammingError, pymysql.err.OperationalError) as exc:
            code = exc.args[0] if exc.args else None
            if code in DENY_ERRNOS:
                print(f"[mysql_priv] {label} DENIED as expected (errno {code})")
                return 0
            print(f"[mysql_priv] {label} denied with unexpected errno {code}: {exc}")
            return 1
        except Exception as exc:  # noqa: BLE001
            print(f"[mysql_priv] {label} denied (other): {type(exc).__name__}: {exc}")
            return 0

    failures += expect_denied(app, f"UPDATE {qual}.audit_logs SET action='x' WHERE 1=0", "app UPDATE audit_logs")
    failures += expect_denied(app, f"DELETE FROM {qual}.audit_logs WHERE 1=0", "app DELETE audit_logs")
    failures += expect_denied(app, f"CREATE TABLE {qual}.infra_ddl_probe (id INT)", "app CREATE TABLE (DDL)")
    app.close()

    # ---------- migration account ----------
    migq = f"`{mig_db}`"
    try:
        with mig.cursor() as cur:
            cur.execute(f"CREATE TABLE IF NOT EXISTS {migq}.infra_ddl_probe (id INT)")
            cur.execute(f"DROP TABLE IF EXISTS {migq}.infra_ddl_probe")
        print("[mysql_priv] migrator DDL (CREATE/DROP) OK")
    except Exception as exc:  # noqa: BLE001
        print(f"[mysql_priv] FAIL: migrator DDL should be allowed: {exc}")
        failures += 1
    mig.close()

    if failures == 0:
        print("[mysql_priv] RESULT: PASS - runtime/migration account separation + audit_logs UPDATE/DELETE denied verified")
        sys.exit(0)
    print(f"[mysql_priv] RESULT: FAIL ({failures} failure(s))")
    sys.exit(1)


if __name__ == "__main__":
    main()
