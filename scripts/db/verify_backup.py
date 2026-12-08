"""TASK-08 MySQL 备份产物离线校验 + 保留策略规划（纯本地，无数据库连接）。

用途
====
备份脚本（``backup_mysql.sh`` / ``backup_mysql.ps1``）在每次 ``mysqldump`` 之后调用本模块：
1. ``build``   —— 计算 dump 的字节数与 SHA-256，写入结构化 ``*.manifest.json``（不读库）；
2. ``verify``  —— 校验清单：文件存在、字节数、SHA-256、gzip 完整性、加密声明、binlog
                  坐标、保留策略合法性（可要求强制加密 / 强制 binlog）；
3. ``plan-retention`` —— 按 GFS（日/周/月）保留策略，给出应保留 / 应删除的备份 id。

设计原则（与 P2.11 一致）
========================
- **无 MySQL / 无 Docker 也能完整自检本模块**（只读文件），因此测试可在纯 CI/本机跑。
- 绝不打印密钥明文；``encryption`` 只记录算法与 key id，不记录密钥。
- 校验失败即非零退出，供备份脚本 fail-closed（备份未校验通过不得视为可用）。

清单 schema（``schema_version=1``）
----------------------------------
::

    {
      "schema_version": 1,
      "backup_id": "crossborder-20261208T072000Z",
      "created_at_utc": "2026-12-08T07:20:00Z",
      "database": "crossborder",
      "backup_mode": "full+binlog",          # full / full+binlog
      "engine": "InnoDB",
      "consistent_snapshot": true,            # mysqldump --single-transaction
      "server_version": "8.0.37",
      "mysqldump_version": "8.0.37",
      "binlog": {"file": "mysql-bin.000003", "position": 15728640, "gtid": "..."},
      "files": [
        {"path": "crossborder-...sql.gz", "bytes": 123, "sha256": "...",
         "compression": "gzip", "encryption": {"alg": "none"}}
      ],
      "tables": {"organizations": 1, "stores": 1},   # 可选：备份时刻行数
      "retention": {"daily": 7, "weekly": 4, "monthly": 6},
      "offsite": {"status": "pending|copied|failed", "target": "..."}
    }

CLI
===
::

    python verify_backup.py build   --dump PATH [--database DB] [--binlog-file F]
                                    [--binlog-pos N] [--gtid G] [--encryption ALG]
                                    [--tables-json PATH] [--out MANIFEST]
                                    [--server-version V] [--mysqldump-version V]
                                    [--backup-mode full+binlog] [--no-consistent]
    python verify_backup.py verify  --manifest MANIFEST [--require-encryption]
                                    [--require-binlog] [--json]
    python verify_backup.py plan-retention --backup-dir DIR [--daily 7]
                                    [--weekly 4] [--monthly 6] [--json]

退出码：0 = 通过；1 = 校验失败 / 参数错误。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
_CHUNK = 1024 * 1024  # 1 MiB

# 加密算法白名单（记录用；实际加密由备份脚本用 gpg/openssl 完成）。
_ENCRYPTION_ALGS = {"none", "gpg", "openssl-aes-256-cbc"}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def sha256_file(path: str | os.PathLike[str]) -> str:
    """流式计算文件 SHA-256（十六进制小写）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def gzip_integrity(path: str | os.PathLike[str]) -> tuple[bool, int, str | None]:
    """完整解压 gzip 流以验证 CRC/长度。返回 (ok, 解压字节数, 错误)。

    未压缩文件（不以 gzip magic 开头）返回 (False, 0, "not gzip")，由调用方决定是否跳过。
    """
    p = Path(path)
    try:
        with open(p, "rb") as raw:
            magic = raw.read(2)
        if magic != b"\x1f\x8b":
            return False, 0, "not gzip"
        total = 0
        with gzip.open(p, "rb") as gz:
            for chunk in iter(lambda: gz.read(_CHUNK), b""):
                total += len(chunk)
        return True, total, None
    except (OSError, EOFError, gzip.BadGzipFile) as exc:  # type: ignore[attr-defined]
        return False, 0, f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------- #
# 清单构建
# --------------------------------------------------------------------------- #
def build_manifest(
    dump_path: str | os.PathLike[str],
    *,
    database: str = "crossborder",
    backup_id: str | None = None,
    backup_mode: str = "full+binlog",
    server_version: str | None = None,
    mysqldump_version: str | None = None,
    consistent_snapshot: bool = True,
    binlog_file: str | None = None,
    binlog_pos: int | None = None,
    gtid: str | None = None,
    encryption: str = "none",
    tables: dict[str, int] | None = None,
    retention: dict[str, int] | None = None,
    offsite_target: str | None = None,
) -> dict[str, Any]:
    """为一枚 dump 产物构建清单（计算字节数与 SHA-256）。"""
    p = Path(dump_path)
    if not p.is_file():
        raise FileNotFoundError(f"dump not found: {p}")
    if encryption not in _ENCRYPTION_ALGS:
        raise ValueError(f"unknown encryption alg: {encryption}")
    now = _utc_now_iso()
    bid = backup_id or f"{database}-{now.replace(':', '').replace('-', '')}"
    binlog: dict[str, Any] | None = None
    if binlog_file or binlog_pos is not None or gtid:
        binlog = {"file": binlog_file, "position": binlog_pos, "gtid": gtid}
    compression = "gzip" if p.name.endswith(".gz") else "none"
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "backup_id": bid,
        "created_at_utc": now,
        "database": database,
        "backup_mode": backup_mode,
        "engine": "InnoDB",
        "consistent_snapshot": bool(consistent_snapshot),
        "server_version": server_version,
        "mysqldump_version": mysqldump_version,
        "binlog": binlog,
        "files": [
            {
                "path": p.name,
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
                "compression": compression,
                "encryption": {"alg": encryption},
            }
        ],
        "tables": tables or {},
        "retention": retention or {"daily": 7, "weekly": 4, "monthly": 6},
        "offsite": {"status": ("pending" if offsite_target else "disabled"), "target": offsite_target},
    }
    return manifest


def write_manifest(manifest: dict[str, Any], out_path: str | os.PathLike[str]) -> None:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# 清单校验
# --------------------------------------------------------------------------- #
def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str = "") -> None:
    checks.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": detail})


def validate_manifest_schema(manifest: dict[str, Any]) -> list[str]:
    """静态结构校验；返回错误列表（空=合法）。"""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest is not an object"]
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    for key in ("backup_id", "created_at_utc", "database", "backup_mode", "files"):
        if not manifest.get(key):
            errors.append(f"missing required field: {key}")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        errors.append("files must be a non-empty list")
    else:
        for i, f in enumerate(files):
            if not isinstance(f, dict):
                errors.append(f"files[{i}] not object")
                continue
            for k in ("path", "bytes", "sha256"):
                if k not in f:
                    errors.append(f"files[{i}] missing {k}")
            enc = f.get("encryption")
            if not isinstance(enc, dict) or enc.get("alg") not in _ENCRYPTION_ALGS:
                errors.append(f"files[{i}] encryption.alg invalid")
    ret = manifest.get("retention")
    if not isinstance(ret, dict) or not all(isinstance(ret.get(k), int) and ret.get(k) >= 0 for k in ("daily", "weekly", "monthly")):
        errors.append("retention must be {daily,weekly,monthly} non-negative ints")
    return errors


def verify_manifest(
    manifest: dict[str, Any],
    base_dir: str | os.PathLike[str],
    *,
    require_encryption: bool = False,
    require_binlog: bool = True,
    verify_hashes: bool = True,
) -> dict[str, Any]:
    """校验清单并返回结构化结果 ``{"ok": bool, "checks": [...], "errors": [...]}``。"""
    checks: list[dict[str, Any]] = []
    errors = validate_manifest_schema(manifest)
    _check(checks, "schema", not errors, "; ".join(errors))

    base = Path(base_dir)
    backup_mode = manifest.get("backup_mode", "")
    binlog = manifest.get("binlog")

    # binlog 坐标（full+binlog 策略必填）
    has_binlog = bool(binlog and (binlog.get("file") or binlog.get("gtid")))
    binlog_ok = True
    if require_binlog and backup_mode == "full+binlog":
        binlog_ok = has_binlog
        _check(checks, "binlog_coords", has_binlog,
               "" if has_binlog else "backup_mode=full+binlog but no binlog file/gtid")
    else:
        _check(checks, "binlog_coords", True,
               "not required" if not require_binlog or backup_mode != "full+binlog" else "n/a")

    files = manifest.get("files") or []
    all_files_ok = True
    for f in files:
        if not isinstance(f, dict) or "path" not in f:
            all_files_ok = False
            continue
        fp = base / f["path"]
        name = f.get("path")
        if not fp.is_file():
            _check(checks, f"exists:{name}", False, f"missing file {fp}")
            all_files_ok = False
            continue
        size = fp.stat().st_size
        size_ok = int(f.get("bytes", -1)) == size
        _check(checks, f"size:{name}", size_ok, f"manifest={f.get('bytes')} actual={size}")
        all_files_ok = all_files_ok and size_ok

        if verify_hashes:
            actual = sha256_file(fp)
            hash_ok = actual == f.get("sha256")
            _check(checks, f"sha256:{name}", hash_ok,
                   "match" if hash_ok else f"manifest={f.get('sha256')} actual={actual}")
            all_files_ok = all_files_ok and hash_ok

        enc = (f.get("encryption") or {}).get("alg", "none")
        if require_encryption and enc == "none":
            _check(checks, f"encrypted:{name}", False, "require_encryption=True but alg=none")
            all_files_ok = False
        else:
            _check(checks, f"encrypted:{name}", True, f"alg={enc}")

        # gzip 完整性（仅当声明 gzip 且未加密——加密后无法直接解压）
        if f.get("compression") == "gzip" and enc == "none":
            ok, n, err = gzip_integrity(fp)
            _check(checks, f"gzip:{name}", ok, err or f"decompressed={n}B")
            all_files_ok = all_files_ok and ok

    ok = all_files_ok and binlog_ok and not errors
    return {"ok": ok, "checks": checks, "errors": errors, "backup_id": manifest.get("backup_id")}


# --------------------------------------------------------------------------- #
# 保留策略（GFS：日/周/月 + min_keep）
# --------------------------------------------------------------------------- #
def _parse_ts(value: str) -> datetime:
    v = value.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def retention_plan(
    entries: list[dict[str, Any]],
    *,
    daily: int = 7,
    weekly: int = 4,
    monthly: int = 6,
    min_keep: int = 1,
) -> dict[str, Any]:
    """给定备份条目（``{"backup_id","created_at_utc"}``）返回应保留/删除集合。

    算法（确定性）：
    1. 按时间倒序；
    2. 保留最近 ``daily`` 个；
    3. 其余按 ISO 周分组，保留最近 ``weekly`` 个“每周最新”；
    4. 再其余按自然月分组，保留最近 ``monthly`` 个“每月最新”；
    5. 无论如何保留最近 ``min_keep`` 个。
    """
    parsed = []
    for e in entries:
        parsed.append({"backup_id": e["backup_id"], "ts": _parse_ts(e["created_at_utc"])})
    parsed.sort(key=lambda x: x["ts"], reverse=True)

    keep: set[str] = set()
    for e in parsed[: max(0, daily)]:
        keep.add(e["backup_id"])

    def _keep_period(field: str, limit: int) -> None:
        if limit <= 0:
            return
        seen_periods: list[Any] = []
        for e in parsed:
            if e["backup_id"] in keep:
                continue
            period = e["ts"].isocalendar()[:2] if field == "week" else (e["ts"].year, e["ts"].month)
            if period in seen_periods:
                continue
            if len(seen_periods) >= limit:
                continue
            seen_periods.append(period)
            keep.add(e["backup_id"])

    _keep_period("week", weekly)
    _keep_period("month", monthly)

    for e in parsed[: max(0, min_keep)]:
        keep.add(e["backup_id"])

    all_ids = [e["backup_id"] for e in parsed]
    delete = [bid for bid in all_ids if bid not in keep]
    return {"keep": sorted(keep), "delete": delete, "total": len(all_ids)}


def plan_from_dir(backup_dir: str | os.PathLike[str], **policy: int) -> dict[str, Any]:
    """扫描目录下所有 ``*.manifest.json``，返回保留计划。"""
    d = Path(backup_dir)
    entries = []
    for mf in sorted(d.glob("*.manifest.json")):
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("backup_id") and data.get("created_at_utc"):
            entries.append({"backup_id": data["backup_id"], "created_at_utc": data["created_at_utc"]})
    return retention_plan(entries, **policy)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _cmd_build(args: argparse.Namespace) -> int:
    tables = None
    if args.tables_json:
        tables = json.loads(Path(args.tables_json).read_text(encoding="utf-8"))
    manifest = build_manifest(
        args.dump,
        database=args.database,
        backup_id=args.backup_id,
        backup_mode=args.backup_mode,
        server_version=args.server_version,
        mysqldump_version=args.mysqldump_version,
        consistent_snapshot=not args.no_consistent,
        binlog_file=args.binlog_file,
        binlog_pos=args.binlog_pos,
        gtid=args.gtid,
        encryption=args.encryption,
        tables=tables,
        offsite_target=args.offsite_target,
    )
    out = args.out or (str(Path(args.dump)) + ".manifest.json")
    write_manifest(manifest, out)
    print(f"[verify_backup] built manifest -> {out} (sha256={manifest['files'][0]['sha256'][:16]}...)")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    mpath = Path(args.manifest)
    try:
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[verify_backup] cannot read manifest: {exc}")
        return 1
    base = Path(args.base_dir) if args.base_dir else mpath.parent
    result = verify_manifest(
        manifest,
        base,
        require_encryption=args.require_encryption,
        require_binlog=not args.no_require_binlog,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for c in result["checks"]:
            print(f"[verify_backup] {c['status']:4} {c['name']}: {c['detail']}")
        print(f"[verify_backup] RESULT: {'PASS' if result['ok'] else 'FAIL'} (backup_id={result.get('backup_id')})")
    return 0 if result["ok"] else 1


def _cmd_plan(args: argparse.Namespace) -> int:
    plan = plan_from_dir(args.backup_dir, daily=args.daily, weekly=args.weekly,
                         monthly=args.monthly, min_keep=args.min_keep)
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(f"[verify_backup] retention: total={plan['total']} keep={len(plan['keep'])} delete={len(plan['delete'])}")
        for bid in plan["delete"]:
            print(f"[verify_backup] DELETE {bid}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="MySQL backup manifest verifier + retention planner (TASK-08)")
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="build a manifest for a dump artifact")
    b.add_argument("--dump", required=True)
    b.add_argument("--database", default="crossborder")
    b.add_argument("--backup-id", default=None)
    b.add_argument("--backup-mode", default="full+binlog", choices=["full", "full+binlog"])
    b.add_argument("--server-version", default=None)
    b.add_argument("--mysqldump-version", default=None)
    b.add_argument("--no-consistent", action="store_true")
    b.add_argument("--binlog-file", default=None)
    b.add_argument("--binlog-pos", type=int, default=None)
    b.add_argument("--gtid", default=None)
    b.add_argument("--encryption", default="none", choices=sorted(_ENCRYPTION_ALGS))
    b.add_argument("--tables-json", default=None)
    b.add_argument("--offsite-target", default=None)
    b.add_argument("--out", default=None)
    b.set_defaults(func=_cmd_build)

    v = sub.add_parser("verify", help="verify a manifest and its artifacts")
    v.add_argument("--manifest", required=True)
    v.add_argument("--base-dir", default=None)
    v.add_argument("--require-encryption", action="store_true")
    v.add_argument("--no-require-binlog", action="store_true")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=_cmd_verify)

    r = sub.add_parser("plan-retention", help="compute GFS retention plan for a backup dir")
    r.add_argument("--backup-dir", required=True)
    r.add_argument("--daily", type=int, default=7)
    r.add_argument("--weekly", type=int, default=4)
    r.add_argument("--monthly", type=int, default=6)
    r.add_argument("--min-keep", type=int, default=1)
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=_cmd_plan)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"[verify_backup] ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
