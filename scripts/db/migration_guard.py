"""TASK-09 迁移发布安全检查（静态树扫描 + 真实库版本比对）。纯本地可测。

职责
====
1. ``check-tree``  —— 只读扫描 Alembic 版本目录，静态断言：
   - 版本链**单头、线性、无环、无悬空 down_revision**（防并发/无协调产生的多头）；
   - 每个 revision 都声明 ``revision`` 与 ``down_revision``（可追踪）；
   - **不可逆标注**：downgrade() 含删除表/列/破坏性 SQL 的迁移会被标记为
     ``irreversible``（这类 downgrade 会丢数据，**不得视为默认回滚手段**）；
   - ``destructive_upgrade``：upgrade() 中含 DROP/TRUNCATE/DELETE 的操作，提示需
     expand-contract 分阶段发布。
2. ``check-db``    —— 连接真实库（可选），读取 ``alembic_version`` 与静态 head 比对：
   - 存在 pending 迁移 → **失败（fail-stop）**，禁止在未迁移到位时启动应用；
   - DB 版本不在迁移树中 → 失败（未知/漂移）；
   - 可选 advisory lock（MySQL ``GET_LOCK``）证明“同一时刻只有协调的单一迁移进程”。

设计
====
- 用 ``ast`` 解析迁移文件（不 import、不执行迁移），保证安全且可对任意版本树运行。
- 无 MySQL 时 ``check-tree`` 完整可用；``check-db`` 仅在提供 ``--db-url`` 时连库。
- 输出结构化 JSON，退出码 0=PASS / 1=FAIL。

CLI
===
::

    python migration_guard.py check-tree [--versions-dir DIR] [--strict-irreversible] [--json]
    python migration_guard.py check-db   [--versions-dir DIR] [--db-url URL]
                                         [--allow-pending] [--lock-timeout N] [--json]
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# 破坏性操作检测（针对 upgrade/downgrade 函数源码片段）
_RE_DROP_TABLE = re.compile(r"\bop\.drop_table\s*\(")
_RE_DROP_COLUMN = re.compile(r"\bop\.drop_column\s*\(")
_RE_EXEC_DESTRUCTIVE = re.compile(
    r"op\.execute\s*\(\s*[frbu]*['\"]\s*(?:drop|truncate|delete)\b", re.IGNORECASE
)
_RE_IRREVERSIBLE_MARK = re.compile(r"\bIRREVERSIBLE\b")


# --------------------------------------------------------------------------- #
# 静态树扫描
# --------------------------------------------------------------------------- #
def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None


def _parse_migration(path: Path) -> dict[str, Any] | None:
    try:
        src = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return {"file": path.name, "error": "syntax error"}
    revision: Any = None
    down_revision: Any = None
    has_downgrade = False
    upgrade_src = ""
    downgrade_src = ""
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    if tgt.id == "revision":
                        revision = _literal(node.value)
                    elif tgt.id == "down_revision":
                        down_revision = _literal(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "revision":
                revision = _literal(node.value)  # type: ignore[arg-type]
            elif node.target.id == "down_revision":
                down_revision = _literal(node.value)  # type: ignore[arg-type]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            seg = ast.get_source_segment(src, node) or ""
            if node.name == "upgrade":
                upgrade_src = seg
            elif node.name == "downgrade":
                has_downgrade = True
                downgrade_src = seg
    return {
        "file": path.name,
        "revision": revision,
        "down_revision": down_revision,
        "has_downgrade": has_downgrade,
        "upgrade_src": upgrade_src,
        "downgrade_src": downgrade_src,
        "marked_irreversible": bool(_RE_IRREVERSIBLE_MARK.search(src)),
    }


def _as_tuple(down: Any) -> tuple[str, ...]:
    if down is None:
        return ()
    if isinstance(down, str):
        return (down,)
    if isinstance(down, (list, tuple)):
        return tuple(str(x) for x in down)
    return (str(down),)


def _destructive_ops(src: str) -> list[str]:
    ops: list[str] = []
    if _RE_DROP_TABLE.search(src):
        ops.append("drop_table")
    if _RE_DROP_COLUMN.search(src):
        ops.append("drop_column")
    if _RE_EXEC_DESTRUCTIVE.search(src):
        ops.append("execute DROP/TRUNCATE/DELETE")
    return ops


def scan_tree(versions_dir: str | os.PathLike[str], *, strict_irreversible: bool = False) -> dict[str, Any]:
    """扫描版本目录并返回结构化检查结果。"""
    d = Path(versions_dir)
    if not d.is_dir():
        return {"ok": False, "errors": [f"versions dir not found: {d}"], "revisions": [], "count": 0}

    migrations: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    warnings: list[str] = []
    file_errors: list[str] = []

    for py in sorted(d.glob("*.py")):
        if py.name == "__init__.py":
            continue
        m = _parse_migration(py)
        if m is None:
            continue
        if m.get("error"):
            file_errors.append(f"{m['file']}: {m['error']}")
            continue
        rev = m.get("revision")
        if not rev:
            file_errors.append(f"{m['file']}: missing revision")
            continue
        if rev in migrations:
            errors.append(f"duplicate revision id: {rev}")
        migrations[rev] = m

    # down_revision 悬空检查 + 图构建
    down_refs: set[str] = set()
    children: dict[str, list[str]] = {rev: [] for rev in migrations}
    for rev, m in migrations.items():
        for parent in _as_tuple(m.get("down_revision")):
            down_refs.add(parent)
            if parent not in migrations:
                errors.append(f"{rev}: down_revision '{parent}' not found (dangling)")
            else:
                children.setdefault(parent, []).append(rev)

    # base / head
    bases = [rev for rev, m in migrations.items() if not _as_tuple(m.get("down_revision"))]
    heads = [rev for rev in migrations if rev not in down_refs]

    if len(migrations) == 0:
        errors.append("no migration revisions found")
    if len(heads) == 0 and migrations:
        errors.append("no head found (cycle or all referenced)")
    if len(heads) > 1:
        errors.append(f"multiple heads detected: {sorted(heads)} (branching / uncoordinated migrations)")
    if len(bases) > 1:
        errors.append(f"multiple bases detected: {sorted(bases)} (branching history)")
    for parent, kids in children.items():
        if len(kids) > 1:
            errors.append(f"branch point: revision {parent} has multiple children {sorted(kids)}")

    # 线性链校验：从唯一 base 沿唯一 child 走到底
    chain_ok = len(bases) == 1 and len(heads) == 1
    if chain_ok:
        cur = bases[0]
        visited = []
        seen = set()
        while True:
            if cur in seen:
                chain_ok = False
                errors.append(f"cycle detected at {cur}")
                break
            seen.add(cur)
            visited.append(cur)
            kids = children.get(cur, [])
            if not kids:
                break
            if len(kids) > 1:
                chain_ok = False
                break
            cur = kids[0]
        if chain_ok and len(visited) != len(migrations):
            chain_ok = False
            errors.append(f"unreachable revisions from base: {sorted(set(migrations) - set(visited))}")

    # 不可逆 / 破坏性
    irreversible: list[dict[str, Any]] = []
    destructive_upgrade: list[dict[str, Any]] = []
    revisions_out: list[dict[str, Any]] = []
    for rev, m in migrations.items():
        down_ops = _destructive_ops(m.get("downgrade_src", ""))
        up_ops = _destructive_ops(m.get("upgrade_src", ""))
        lossy_downgrade = bool(down_ops)
        irrev = lossy_downgrade or m.get("marked_irreversible", False)
        if irrev:
            reason = ("annotated IRREVERSIBLE" if m.get("marked_irreversible")
                      else "downgrade() drops/erases data: " + ", ".join(down_ops))
            irreversible.append({"revision": rev, "file": m["file"], "reason": reason})
            if lossy_downgrade and not m.get("marked_irreversible"):
                msg = (f"{rev} ({m['file']}): downgrade() is data-lossy ({', '.join(down_ops)}) "
                       f"but no IRREVERSIBLE annotation; treat downgrade as NOT a default rollback")
                (errors if strict_irreversible else warnings).append(msg)
        if up_ops:
            destructive_upgrade.append({"revision": rev, "file": m["file"], "ops": up_ops})
        revisions_out.append({
            "revision": rev,
            "down_revision": _as_tuple(m.get("down_revision")),
            "file": m["file"],
            "has_downgrade": m.get("has_downgrade", False),
            "lossy_downgrade": lossy_downgrade,
        })

    # 按拓扑序排列 revisions（base -> head）便于阅读
    ordered: list[dict[str, Any]] = []
    if len(bases) >= 1:
        by_rev = {r["revision"]: r for r in revisions_out}
        # 从所有 base 出发做确定性遍历
        stack = sorted(bases)
        visited2: set[str] = set()
        while stack:
            cur = stack.pop(0)
            if cur in visited2:
                continue
            visited2.add(cur)
            if cur in by_rev:
                ordered.append(by_rev[cur])
            stack.extend(sorted(children.get(cur, [])))
        for r in revisions_out:
            if r["revision"] not in visited2:
                ordered.append(r)
    else:
        ordered = sorted(revisions_out, key=lambda x: x["revision"])

    ok = not errors and not file_errors
    return {
        "ok": ok,
        "count": len(migrations),
        "head": (heads[0] if len(heads) == 1 else None),
        "heads": sorted(heads),
        "bases": sorted(bases),
        "chain_ok": chain_ok,
        "errors": errors + file_errors,
        "warnings": warnings,
        "irreversible": sorted(irreversible, key=lambda x: x["revision"]),
        "destructive_upgrade": sorted(destructive_upgrade, key=lambda x: x["revision"]),
        "revisions": ordered,
    }


# --------------------------------------------------------------------------- #
# 真实库版本比对（可选；需要 sqlalchemy + 驱动）
# --------------------------------------------------------------------------- #
def check_db(versions_dir: str | os.PathLike[str], db_url: str, *,
             allow_pending: bool = False, lock_timeout: int = 0) -> dict[str, Any]:
    """比对 DB 当前 alembic 版本与静态 head；返回结构化结果。

    ``lock_timeout>0`` 时尝试 MySQL advisory lock（GET_LOCK）以证明迁移串行化；
    获取失败=另一个迁移进程持锁 → 失败（no concurrent uncoordinated migrations）。
    """
    tree = scan_tree(versions_dir)
    result: dict[str, Any] = {
        "ok": False,
        "tree_ok": tree["ok"],
        "static_head": tree.get("head"),
        "db_current": None,
        "db_versions": [],
        "pending": None,
        "errors": list(tree.get("errors", [])),
        "warnings": [],
        "lock": {"requested": lock_timeout > 0, "acquired": None},
    }
    if not tree["ok"]:
        return result

    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:  # pragma: no cover - sqlalchemy present in backend env
        result["errors"].append(f"sqlalchemy unavailable: {exc}")
        return result

    engine = create_engine(db_url, future=True)
    lock_name = "crossborder:alembic"
    try:
        with engine.connect() as conn:
            if lock_timeout > 0:
                got = conn.execute(text("SELECT GET_LOCK(:n, :t)"), {"n": lock_name, "t": int(lock_timeout)}).scalar()
                result["lock"]["acquired"] = bool(got == 1)
                if not result["lock"]["acquired"]:
                    result["errors"].append(
                        f"advisory lock '{lock_name}' not acquired within {lock_timeout}s: "
                        f"another migration appears to be running (not coordinated)"
                    )
                    return result
            try:
                rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                db_versions = [r[0] for r in rows]
            except Exception as exc:  # noqa: BLE001 - table may be absent on fresh DB
                result["errors"].append(f"cannot read alembic_version: {exc}")
                return result
            if lock_timeout > 0:
                conn.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": lock_name})
    finally:
        engine.dispose()

    result["db_versions"] = db_versions
    head = tree.get("head")
    known = {r["revision"] for r in tree["revisions"]}
    if not db_versions:
        result["pending"] = [head] if head else []
        if not allow_pending:
            result["errors"].append("database has no alembic version (uninitialized) while migrations exist")
        else:
            result["warnings"].append("database uninitialized; pending full migration")
        return result

    if len(db_versions) > 1:
        result["errors"].append(f"database rows show multiple versions {db_versions} (branching in DB)")
        return result

    current = db_versions[0]
    result["db_current"] = current
    if current not in known:
        result["errors"].append(f"database version '{current}' not present in migration tree (drift/unknown)")
        return result
    if current != head:
        # 计算从 current 起还有多少待应用
        result["pending"] = _pending_after(tree, current, head)
        if not allow_pending:
            result["errors"].append(
                f"PENDING migrations: db={current} head={head} — refusing to start (fail-stop)"
            )
        else:
            result["warnings"].append(f"pending migrations db={current} head={head} (allowed)")

    result["ok"] = not result["errors"]
    return result


def _pending_after(tree: dict[str, Any], current: str, head: str | None) -> list[str]:
    """沿线性链返回 current 之后到 head 的迁移（含 head）。"""
    chain = [r["revision"] for r in tree["revisions"]]
    try:
        idx = chain.index(current)
    except ValueError:
        return []
    return chain[idx + 1:]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _default_versions_dir() -> str:
    # scripts/db/migration_guard.py -> repo root -> backend/alembic/versions
    root = Path(__file__).resolve().parents[2]
    return str(root / "backend" / "alembic" / "versions")


def _emit(result: dict[str, Any], as_json: bool, label: str) -> int:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if label == "check-tree":
            print(f"[migration_guard] revisions={result.get('count')} head={result.get('head')} "
                  f"heads={result.get('heads')} bases={result.get('bases')} chain_ok={result.get('chain_ok')}")
            print(f"[migration_guard] irreversible={len(result.get('irreversible', []))} "
                  f"destructive_upgrade={len(result.get('destructive_upgrade', []))}")
            for w in result.get("warnings", []):
                print(f"[migration_guard] WARN  {w}")
            for e in result.get("errors", []):
                print(f"[migration_guard] FAIL  {e}")
        else:
            print(f"[migration_guard] static_head={result.get('static_head')} db_current={result.get('db_current')} "
                  f"pending={result.get('pending')} lock={result.get('lock')}")
            for w in result.get("warnings", []):
                print(f"[migration_guard] WARN  {w}")
            for e in result.get("errors", []):
                print(f"[migration_guard] FAIL  {e}")
        print(f"[migration_guard] RESULT: {'PASS' if result.get('ok') else 'FAIL'}")
    return 0 if result.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Alembic migration release-safety guard (TASK-09)")
    sub = p.add_subparsers(dest="command", required=True)

    t = sub.add_parser("check-tree", help="static analysis of the migration tree")
    t.add_argument("--versions-dir", default=None)
    t.add_argument("--strict-irreversible", action="store_true",
                   help="treat missing IRREVERSIBLE annotations on data-lossy downgrades as errors")
    t.add_argument("--json", action="store_true")

    d = sub.add_parser("check-db", help="compare live DB alembic version against static head (fail-stop on pending)")
    d.add_argument("--versions-dir", default=None)
    d.add_argument("--db-url", default=None)
    d.add_argument("--allow-pending", action="store_true")
    d.add_argument("--lock-timeout", type=int, default=0)
    d.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    versions = args.versions_dir or _default_versions_dir()
    if args.command == "check-tree":
        result = scan_tree(versions, strict_irreversible=args.strict_irreversible)
        return _emit(result, args.json, "check-tree")
    if args.command == "check-db":
        db_url = args.db_url or os.environ.get("DATABASE_URL", "")
        if not db_url:
            print("[migration_guard] ERROR: --db-url or DATABASE_URL required for check-db")
            return 1
        result = check_db(versions, db_url, allow_pending=args.allow_pending, lock_timeout=args.lock_timeout)
        return _emit(result, args.json, "check-db")
    return 1


if __name__ == "__main__":
    sys.exit(main())
