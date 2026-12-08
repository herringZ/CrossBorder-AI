"""TASK-09 迁移发布安全检查 —— `scripts/db/migration_guard.py` 测试。

覆盖：
- 真实迁移树：单头 / 线性 / base 正确 / 不可逆标注统计；
- 合成版本树：多头、悬空 down_revision、破坏性 upgrade、不可逆 downgrade 标注、strict 模式；
- check-db：用 SQLite 构造 alembic_version，验证 current==head / pending 失败停 / allow_pending /
  未知版本漂移（无需真实 MySQL）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "db"))

import migration_guard as mg  # noqa: E402

REAL_VERSIONS = REPO_ROOT / "backend" / "alembic" / "versions"

_MIG_TMPL = '''\
"""synthetic {rev}"""
from alembic import op
import sqlalchemy as sa

revision = "{rev}"
down_revision = {down}
branch_labels = None
depends_on = None


def upgrade() -> None:
{upgrade}


def downgrade() -> None:
{downgrade}
'''


def _write_mig(d: Path, rev: str, down: str | None, upgrade: str = "    pass", downgrade: str = "    pass",
               extra_header: str = "") -> None:
    down_lit = "None" if down is None else f'"{down}"'
    body = _MIG_TMPL.format(rev=rev, down=down_lit, upgrade=upgrade, downgrade=downgrade)
    if extra_header:
        body = body.replace(f'"""synthetic {rev}"""', f'"""synthetic {rev}\n\n{extra_header}\n"""')
    (d / f"{rev}.py").write_text(body, encoding="utf-8")


# --------------------------------------------------------------------------- #
# 真实树
# --------------------------------------------------------------------------- #
def test_real_tree_single_head_linear():
    res = mg.scan_tree(REAL_VERSIONS)
    assert res["ok"] is True, res["errors"]
    assert res["chain_ok"] is True
    assert len(res["heads"]) == 1
    assert res["head"] == res["heads"][0]
    assert res["bases"] == ["0001_baseline"]
    assert res["count"] >= 15
    # 历史迁移的 downgrade 多为 drop_table（合法但数据有损）→ 应被标记不可逆
    assert len(res["irreversible"]) >= 1
    revs = [r["revision"] for r in res["revisions"]]
    # 拓扑序 base 在 head 之前
    assert revs[0] == "0001_baseline"


def test_real_tree_ordered_has_no_dangling():
    res = mg.scan_tree(REAL_VERSIONS)
    known = {r["revision"] for r in res["revisions"]}
    for r in res["revisions"]:
        for p in r["down_revision"]:
            assert p in known


# --------------------------------------------------------------------------- #
# 合成树：正常线性
# --------------------------------------------------------------------------- #
def test_synthetic_linear_ok(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None, "    op.create_table('t', sa.Column('id', sa.Integer))",
               "    op.drop_table('t')", extra_header="IRREVERSIBLE: creates/drops table t")
    _write_mig(tmp_path, "002_b", "001_a", "    op.add_column('t', sa.Column('x', sa.Integer))",
               "    op.drop_column('t', 'x')", extra_header="IRREVERSIBLE: adds/drops column x")
    res = mg.scan_tree(tmp_path)
    assert res["ok"] is True, res["errors"]
    assert res["head"] == "002_b"
    assert res["count"] == 2
    # 有 IRREVERSIBLE 标注 → 不产生“缺标注”warning
    assert res["warnings"] == []


# --------------------------------------------------------------------------- #
# 合成树：多头 / 悬空
# --------------------------------------------------------------------------- #
def test_synthetic_multiple_heads_fails(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None)
    _write_mig(tmp_path, "002_b", "001_a")
    _write_mig(tmp_path, "003_c", "001_a")  # 与 002 分支 → 2 heads
    res = mg.scan_tree(tmp_path)
    assert res["ok"] is False
    assert any("multiple heads" in e or "branch" in e for e in res["errors"])


def test_synthetic_dangling_down_revision_fails(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None)
    _write_mig(tmp_path, "002_b", "999_missing")
    res = mg.scan_tree(tmp_path)
    assert res["ok"] is False
    assert any("dangling" in e for e in res["errors"])


# --------------------------------------------------------------------------- #
# 合成树：破坏性 / 不可逆标注 / strict
# --------------------------------------------------------------------------- #
def test_destructive_upgrade_detected(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None,
               upgrade="    op.drop_table('legacy')",
               downgrade="    pass")
    res = mg.scan_tree(tmp_path)
    assert res["destructive_upgrade"], "drop_table in upgrade must be flagged"
    assert res["destructive_upgrade"][0]["ops"] == ["drop_table"]


def test_lossy_downgrade_without_marker_is_warning(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None,
               upgrade="    op.create_table('t', sa.Column('id', sa.Integer))",
               downgrade="    op.drop_table('t')")
    res = mg.scan_tree(tmp_path)
    assert res["ok"] is True  # 默认严格度下仅告警
    assert any("IRREVERSIBLE" in w for w in res["warnings"])
    assert res["irreversible"]


def test_lossy_downgrade_strict_mode_errors(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None,
               upgrade="    op.create_table('t', sa.Column('id', sa.Integer))",
               downgrade="    op.drop_table('t')")
    res = mg.scan_tree(tmp_path, strict_irreversible=True)
    assert res["ok"] is False
    assert any("IRREVERSIBLE" in e for e in res["errors"])


def test_irreversible_marker_recognized(tmp_path: Path):
    _write_mig(tmp_path, "001_a", None,
               upgrade="    op.create_table('t', sa.Column('id', sa.Integer))",
               downgrade="    op.drop_table('t')",
               extra_header="IRREVERSIBLE: drop_table loses rows")
    res = mg.scan_tree(tmp_path)
    assert res["ok"] is True
    assert res["warnings"] == []
    assert res["irreversible"][0]["reason"].startswith("annotated")


# --------------------------------------------------------------------------- #
# check-db（SQLite 构造 alembic_version，无需 MySQL）
# --------------------------------------------------------------------------- #
def _make_sqlite_with_version(tmp_path: Path, version: str | None) -> str:
    from sqlalchemy import create_engine, text

    db = tmp_path / "t.db"
    url = f"sqlite:///{db.as_posix()}"
    eng = create_engine(url, future=True)
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(64) NOT NULL)"))
        if version is not None:
            conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": version})
    eng.dispose()
    return url


def test_check_db_at_head_ok(tmp_path: Path):
    head = mg.scan_tree(REAL_VERSIONS)["head"]
    url = _make_sqlite_with_version(tmp_path, head)
    res = mg.check_db(REAL_VERSIONS, url)
    assert res["ok"] is True, res["errors"]
    assert res["db_current"] == head
    assert res["pending"] in ([], None)


def test_check_db_pending_fail_stop(tmp_path: Path):
    tree = mg.scan_tree(REAL_VERSIONS)
    head = tree["head"]
    # 找 head 的父版本（即比 head 落后一版）
    parent = None
    for r in tree["revisions"]:
        if r["revision"] == head and r["down_revision"]:
            parent = r["down_revision"][0]
    assert parent, "expected head to have a parent"
    url = _make_sqlite_with_version(tmp_path, parent)
    res = mg.check_db(REAL_VERSIONS, url)
    assert res["ok"] is False
    assert any("PENDING" in e for e in res["errors"])
    assert res["pending"] == [head]


def test_check_db_allow_pending(tmp_path: Path):
    tree = mg.scan_tree(REAL_VERSIONS)
    head = tree["head"]
    parent = next(r["down_revision"][0] for r in tree["revisions"]
                  if r["revision"] == head and r["down_revision"])
    url = _make_sqlite_with_version(tmp_path, parent)
    res = mg.check_db(REAL_VERSIONS, url, allow_pending=True)
    assert res["ok"] is True
    assert any("pending" in w.lower() for w in res["warnings"])


def test_check_db_unknown_version_drift(tmp_path: Path):
    url = _make_sqlite_with_version(tmp_path, "9999_not_in_tree")
    res = mg.check_db(REAL_VERSIONS, url)
    assert res["ok"] is False
    assert any("drift" in e or "not present" in e for e in res["errors"])
