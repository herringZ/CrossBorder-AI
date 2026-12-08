"""TASK-08 备份产物离线校验 + 保留策略 —— `scripts/db/verify_backup.py` 测试。

纯本地（无 MySQL / 无 Docker）：构造 dump 文件、篡改、加密声明、binlog 缺失、保留策略，
覆盖 schema / sha256 / gzip 完整性 / 加密强制 / binlog 坐标 / GFS 保留 / CLI 退出码。
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "db"))

import verify_backup as vb  # noqa: E402


def _write_gz(path: Path, payload: bytes) -> None:
    path.write_bytes(gzip.compress(payload))


# --------------------------------------------------------------------------- #
# build + verify 正常路径
# --------------------------------------------------------------------------- #
def test_build_and_verify_gzip_pass(tmp_path: Path):
    dump = tmp_path / "crossborder-20261208.sql.gz"
    _write_gz(dump, b"CREATE TABLE t (id INT);\n" * 100)
    m = vb.build_manifest(
        dump, database="crossborder", binlog_file="mysql-bin.000003", binlog_pos=15728640,
        server_version="8.0.37", mysqldump_version="8.0.37",
    )
    assert m["schema_version"] == vb.SCHEMA_VERSION
    assert m["files"][0]["sha256"] == vb.sha256_file(dump)
    assert m["binlog"]["file"] == "mysql-bin.000003"
    res = vb.verify_manifest(m, tmp_path, require_encryption=False)
    assert res["ok"] is True
    assert all(c["status"] == "PASS" for c in res["checks"])


def test_verify_plain_sql_pass(tmp_path: Path):
    dump = tmp_path / "plain.sql"
    dump.write_text("-- dump\nSELECT 1;\n", encoding="utf-8")
    m = vb.build_manifest(dump, backup_mode="full", binlog_file=None)
    res = vb.verify_manifest(m, tmp_path, require_binlog=False)
    assert res["ok"] is True


# --------------------------------------------------------------------------- #
# 失败路径
# --------------------------------------------------------------------------- #
def test_sha256_mismatch_fails(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    _write_gz(dump, b"original")
    m = vb.build_manifest(dump, binlog_file="b.000001", binlog_pos=4)
    # 篡改文件内容（大小不改则只挂 sha；大小改则 size 也挂）
    dump.write_bytes(gzip.compress(b"tampered-different-length"))
    res = vb.verify_manifest(m, tmp_path)
    assert res["ok"] is False
    names = {c["name"] for c in res["checks"] if c["status"] == "FAIL"}
    assert any(n.startswith("sha256:") for n in names)


def test_missing_file_fails(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    _write_gz(dump, b"x")
    m = vb.build_manifest(dump, binlog_file="b.1", binlog_pos=4)
    dump.unlink()
    res = vb.verify_manifest(m, tmp_path)
    assert res["ok"] is False


def test_truncated_gzip_fails_integrity(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    data = gzip.compress(b"A" * 5000)
    # 截断破坏 CRC/尾部，但需同步更新 manifest 的 size/sha 让 gzip 检查成为唯一失败点
    dump.write_bytes(data[:-4])
    m = vb.build_manifest(dump, binlog_file="b.1", binlog_pos=4)
    res = vb.verify_manifest(m, tmp_path)
    assert res["ok"] is False
    assert any(c["name"].startswith("gzip:") and c["status"] == "FAIL" for c in res["checks"])


def test_require_encryption_rejects_none(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    _write_gz(dump, b"x")
    m = vb.build_manifest(dump, binlog_file="b.1", binlog_pos=4, encryption="none")
    res = vb.verify_manifest(m, tmp_path, require_encryption=True)
    assert res["ok"] is False
    assert any(c["name"].startswith("encrypted:") and c["status"] == "FAIL" for c in res["checks"])


def test_encrypted_declaration_skips_gzip(tmp_path: Path):
    # 加密后是密文，不再做 gzip 解压；sha256 仍对密文校验
    dump = tmp_path / "d.sql.gz.gpg"
    dump.write_bytes(bytes(range(256)) * 8)  # 非 gzip 密文
    m = vb.build_manifest(dump, binlog_file="b.1", binlog_pos=4, encryption="gpg")
    res = vb.verify_manifest(m, tmp_path, require_encryption=True)
    assert res["ok"] is True


def test_missing_binlog_coords_fails_when_required(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    _write_gz(dump, b"x")
    m = vb.build_manifest(dump, backup_mode="full+binlog", binlog_file=None)
    res = vb.verify_manifest(m, tmp_path, require_binlog=True)
    assert res["ok"] is False
    assert any(c["name"] == "binlog_coords" and c["status"] == "FAIL" for c in res["checks"])
    # 非 full+binlog 模式下不要求（script 中 require_binlog 只对 full+binlog 生效）
    m2 = vb.build_manifest(dump, backup_mode="full")
    assert vb.verify_manifest(m2, tmp_path, require_binlog=True)["ok"] is True


def test_schema_validation_errors():
    assert vb.validate_manifest_schema({})  # empty -> errors
    bad = {"schema_version": 999, "files": []}
    errs = vb.validate_manifest_schema(bad)
    assert any("schema_version" in e for e in errs)
    assert any("backup_id" in e for e in errs)


# --------------------------------------------------------------------------- #
# GFS 保留策略
# --------------------------------------------------------------------------- #
def test_retention_gfs_deterministic():
    entries = [
        {"backup_id": f"b{i:02d}", "created_at_utc": f"2026-{m:02d}-{d:02d}T00:00:00Z"}
        for i, (m, d) in enumerate([(1, 1), (1, 15), (2, 1), (2, 15), (3, 1), (3, 15),
                                    (4, 1), (5, 1), (6, 1), (7, 1)])
    ]
    plan = vb.retention_plan(entries, daily=2, weekly=2, monthly=2, min_keep=1)
    # 最近两个一定在 keep
    assert "b09" in plan["keep"] and "b08" in plan["keep"]
    assert set(plan["keep"]).isdisjoint(plan["delete"])
    assert plan["total"] == len(entries)


def test_retention_min_keep():
    entries = [{"backup_id": "only", "created_at_utc": "2026-12-01T00:00:00Z"}]
    plan = vb.retention_plan(entries, daily=0, weekly=0, monthly=0, min_keep=1)
    assert plan["keep"] == ["only"]
    assert plan["delete"] == []


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_cli_build_then_verify(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    _write_gz(dump, b"payload")
    out = tmp_path / "d.manifest.json"
    rc = vb.main(["build", "--dump", str(dump), "--binlog-file", "b.1", "--binlog-pos", "4",
                  "--out", str(out)])
    assert rc == 0 and out.is_file()
    rc2 = vb.main(["verify", "--manifest", str(out), "--json"])
    assert rc2 == 0
    payload = json.loads(out.read_text())
    assert payload["files"][0]["bytes"] == dump.stat().st_size


def test_cli_verify_corrupt_returns_nonzero(tmp_path: Path):
    dump = tmp_path / "d.sql.gz"
    _write_gz(dump, b"payload")
    out = tmp_path / "d.manifest.json"
    vb.main(["build", "--dump", str(dump), "--binlog-file", "b.1", "--binlog-pos", "4", "--out", str(out)])
    dump.write_bytes(gzip.compress(b"changed!"))
    assert vb.main(["verify", "--manifest", str(out)]) == 1


def test_cli_plan_retention(tmp_path: Path):
    for i, day in enumerate(["2026-12-01", "2026-12-02", "2026-12-03"]):
        (tmp_path / f"m{i}.manifest.json").write_text(json.dumps({
            "backup_id": f"b{i}", "created_at_utc": f"{day}T00:00:00Z"
        }))
    rc = vb.main(["plan-retention", "--backup-dir", str(tmp_path), "--json", "--daily", "1",
                  "--weekly", "0", "--monthly", "0", "--min-keep", "1"])
    assert rc == 0
