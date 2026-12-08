"""TASK-09 生产发布迁移编排（启动前检查 → advisory lock → upgrade → 迁移后校验）。

把 TASK-09 的安全约束落成一条**可直接执行**的命令：
1. **可追踪 + 启动前检查**：静态扫描迁移树（单头/线性/无悬空），失败即停；
2. **生产前备份**：``--require-backup --backup-manifest PATH`` 时，强制先有一份
   通过 sha256/gzip/binlog 校验的备份，否则拒绝迁移；
3. **不并发无协调**：以 MySQL advisory lock（``GET_LOCK('crossborder:alembic', N)``）
   串行化——拿不到锁说明另一迁移进程在跑，立即失败，绝不并发 DDL；
4. **失败停止**：任何一步失败以非零退出，绝不“带病”继续；
5. **只前滚，不默认 downgrade**：只执行 ``alembic upgrade head``；回滚走
   expand-contract / 应用层回退 / 备份恢复，**不把 downgrade 当默认回滚**；
6. **迁移后校验**：再次比对 DB=``head``，可选校验关键表齐全，否则失败。

无 MySQL 时用 ``--dry-run``（仅做静态树 + 备份校验，不连库）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import migration_guard as mg  # noqa: E402
import verify_backup as vb  # noqa: E402

# 迁移后应存在的关键表（默认；可按项目调整）
REQUIRED_TABLES = [
    "users", "organizations", "stores", "platform_credentials",
    "shopee_products", "shopee_orders", "shopee_inventory",
    "operation_reports", "operation_suggestions", "audit_logs",
    "alembic_version",
]


def _result(ok: bool, step: str, **extra) -> dict:
    r = {"ok": ok, "step": step}
    r.update(extra)
    return r


def _verify_backup_manifest(path: str | None) -> tuple[bool, str]:
    if not path:
        return False, "no --backup-manifest provided"
    p = Path(path)
    if not p.is_file():
        return False, f"backup manifest not found: {p}"
    try:
        manifest = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"cannot read backup manifest: {exc}"
    res = vb.verify_manifest(manifest, p.parent, require_binlog=True)
    return res["ok"], ("backup OK" if res["ok"] else f"backup verification failed: {res['errors']}")


def deploy_migrate(
    versions_dir: str,
    database_url: str | None,
    *,
    alembic_ini: str,
    backend_cwd: str,
    lock_timeout: int = 60,
    require_backup: bool = False,
    backup_manifest: str | None = None,
    post_verify_tables: bool = True,
    dry_run: bool = False,
) -> dict:
    # 1) static tree check
    tree = mg.scan_tree(versions_dir)
    if not tree["ok"]:
        return _result(False, "staticmethodree", errors=tree["errors"])
    head = tree["head"]

    # 2) require pre-migration backup
    if require_backup:
        ok, msg = _verify_backup_manifest(backup_manifest)
        if not ok:
            return _result(False, "prebackup", error=msg, static_head=head)
    backup_note = _verify_backup_manifest(backup_manifest)[1] if backup_manifest else "no backup required"

    if dry_run or not database_url:
        return _result(True, "dry-run", static_head=head, backup=backup_note,
                       note="static checks passed; no DB changes (dry-run)")

    try:
        from sqlalchemy import create_engine, inspect, text
    except ImportError as exc:  # pragma: no cover
        return _result(False, "import", error=f"sqlalchemy unavailable: {exc}")

    engine = create_engine(database_url, future=True)
    lock_name = "crossborder:alembic"
    acquired = False
    try:
        with engine.connect() as lock_conn:
            # 3) advisory lock (serialize migrations)
            got = lock_conn.execute(text("SELECT GET_LOCK(:n, :t)"), {"n": lock_name, "t": int(lock_timeout)}).scalar()
            if got != 1:
                return _result(False, "advisory-lock",
                               error=f"could not acquire '{lock_name}' within {lock_timeout}s; "
                                     f"another migration is running (uncoordinated)")
            acquired = True

            # current version
            try:
                cur_rows = lock_conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                current = cur_rows[0][0] if cur_rows else None
            except Exception:  # noqa: BLE001 - table absent on uninitialized DB
                current = None

            known = {r["revision"] for r in tree["revisions"]}
            if current is not None and current not in known:
                return _result(False, "drift", error=f"db version '{current}' not in tree", static_head=head)

            if current == head:
                # already at head (idempotent); still run post-verify
                pass
            else:
                # 4) run `alembic upgrade head` via subprocess (own connection)
                env = dict(os.environ)
                env["DATABASE_URL"] = database_url
                cmd = [sys.executable, "-m", "alembic", "-c", alembic_ini, "upgrade", "head"]
                proc = subprocess.run(cmd, cwd=backend_cwd, env=env, capture_output=True, text=True)
                if proc.returncode != 0:
                    return _result(False, "alembic-upgrade", error="alembic upgrade failed",
                                   stderr_tail=proc.stderr[-2000:], stdout_tail=proc.stdout[-1000:],
                                   from_version=current, to_head=head)

            # 6) post-verify: version == head
            post_rows = lock_conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            post = post_rows[0][0] if post_rows else None
            if post != head:
                return _result(False, "post-version", error=f"post-verify version {post} != head {head}")

            missing = []
            if post_verify_tables:
                tables = set(inspect(engine).get_table_names())
                missing = [t for t in REQUIRED_TABLES if t not in tables]
                if missing:
                    return _result(False, "post-tables", error=f"missing tables: {missing}")

            return _result(True, "upgrade", static_head=head, from_version=current, to_version=post,
                           tables_verified=(not missing))
    finally:
        if acquired:
            try:
                with engine.connect() as c:
                    c.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": lock_name})
            except Exception:  # noqa: BLE001
                pass
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parents[2]  # repo root
    p = argparse.ArgumentParser(description="TASK-09 deploy-time migration orchestrator")
    p.add_argument("--versions-dir", default=str(here / "backend" / "alembic" / "versions"))
    p.add_argument("--alembic-ini", default=str(here / "backend" / "alembic.ini"))
    p.add_argument("--backend-cwd", default=str(here / "backend"))
    p.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    p.add_argument("--lock-timeout", type=int, default=60)
    p.add_argument("--require-backup", action="store_true")
    p.add_argument("--backup-manifest", default=None)
    p.add_argument("--no-post-verify-tables", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    res = deploy_migrate(
        args.versions_dir, args.database_url or None,
        alembic_ini=args.alembic_ini, backend_cwd=args.backend_cwd,
        lock_timeout=args.lock_timeout, require_backup=args.require_backup,
        backup_manifest=args.backup_manifest,
        post_verify_tables=not args.no_post_verify_tables,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"[deploy_migrate] step={res.get('step')} ok={res.get('ok')} "
              f"head={res.get('static_head')} from={res.get('from_version')} to={res.get('to_version')}")
        for k in ("error", "errors"):
            if res.get(k):
                print(f"[deploy_migrate] {k}: {res[k]}")
        print(f"[deploy_migrate] RESULT: {'PASS' if res.get('ok') else 'FAIL'}")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
