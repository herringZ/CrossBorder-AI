"""P2.8-05 真实 MySQL 8 并发一致性探针（存储层并发保证）。

在做完 alembic upgrade head 的真实 MySQL 8 上验证「并发设备配对 / 撤销 / DSR 并发删除」
所依赖的存储层保证（这是 Infra 能真实验证的部分；应用层服务级并发正确性由 Identity/QA 覆盖）：

  1) 唯一索引存在：devices.device_ref / devices.credential_hash / device_pairing_codes.code_hash 唯一。
  2) 并发设备登记（同 device_ref，8 线程）：唯一约束保证**恰好 1 个成功**，其余 1062 冲突。
  3) 并发配对码消费（compare-and-set：WHERE status='pending'）：**恰好 1 个线程**把 pending→consumed。
  4) 并发设备撤销（compare-and-set：WHERE status='active'）：**恰好 1 个线程**把 active→revoked（撤销幂等）。
  5) 并发 DSR 删除领取（compare-and-set：WHERE status='approved'）：**恰好 1 个线程**进入 executing，
     避免重复删除；已终态再领取影响 0 行（幂等/不可重放）。

说明：探针在**一次性本地验证库**上运行，插入时关闭外键检查以隔离并发语义本身
（外键/索引存在性另行由 mysql_schema_audit 校验）。测试行以 infra-race- 前缀，前后清理。

环境：DATABASE_URL=mysql+pymysql://...（需 DML 权限）。exit 0 = PASS。
"""
from __future__ import annotations

import os
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

PREFIX = "infra-race-"
N = 8


def fail(msg: str) -> None:
    print(f"[mysql_concurrency] FAIL: {msg}")
    sys.exit(1)


def _new_conn(engine):
    conn = engine.connect()
    conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
    return conn


def _cleanup(engine) -> None:
    with _new_conn(engine) as c:
        c.execute(text("DELETE FROM devices WHERE device_ref LIKE :p"), {"p": PREFIX + "%"})
        c.execute(text("DELETE FROM device_pairing_codes WHERE code_hash LIKE :p"), {"p": PREFIX + "%"})
        c.execute(text("DELETE FROM pii_dsr_requests WHERE external_order_id LIKE :p"), {"p": PREFIX + "%"})
        c.commit()


def _race(engine, fn, n=N):
    """Run fn(conn) in n threads behind a barrier; return list of results."""
    barrier = threading.Barrier(n)

    def runner(_i):
        conn = _new_conn(engine)
        try:
            barrier.wait(timeout=30)
            return fn(conn)
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(runner, range(n)))


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        fail("DATABASE_URL missing")
    engine = create_engine(url, pool_size=N + 2, max_overflow=N + 2, pool_pre_ping=True)
    if engine.dialect.name != "mysql":
        fail(f"dialect must be mysql, got {engine.dialect.name}")

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    for t in ("devices", "device_pairing_codes", "pii_dsr_requests"):
        if t not in tables:
            fail(f"missing table {t} (run alembic upgrade head first)")

    # ---- 1) unique indexes ----
    def _unique_cols(table: str) -> set[tuple]:
        out: set[tuple] = set()
        for ix in insp.get_indexes(table):
            if ix.get("unique"):
                out.add(tuple(ix.get("column_names") or []))
        for uc in insp.get_unique_constraints(table):
            out.add(tuple(uc.get("column_names") or []))
        return out

    dev_uniq = _unique_cols("devices")
    pc_uniq = _unique_cols("device_pairing_codes")
    if ("device_ref",) not in dev_uniq:
        fail("devices.device_ref must be UNIQUE")
    if ("credential_hash",) not in dev_uniq:
        fail("devices.credential_hash must be UNIQUE")
    if ("code_hash",) not in pc_uniq:
        fail("device_pairing_codes.code_hash must be UNIQUE")
    print("[mysql_concurrency] unique indexes OK: devices.device_ref/credential_hash + pairing.code_hash")

    _cleanup(engine)
    try:
        # ---- 2) concurrent device insert, same device_ref ----
        race_ref = PREFIX + uuid.uuid4().hex[:16]
        ins_sql = text(
            "INSERT INTO devices "
            "(user_id, organization_id, device_ref, device_name, platform, credential_hash, "
            " credential_version, status, failed_attempts, expires_at, created_at, updated_at) "
            "VALUES (:uid, NULL, :ref, :name, 'dsh', :cred, 1, 'active', 0, "
            " DATE_ADD(NOW(), INTERVAL 90 DAY), NOW(), NOW())"
        )

        def do_insert(conn):
            try:
                conn.execute(ins_sql, {
                    "uid": 999001,
                    "ref": race_ref,
                    "name": PREFIX + "dev",
                    "cred": PREFIX + "cred-" + uuid.uuid4().hex,
                })
                conn.commit()
                return "ok"
            except IntegrityError:
                conn.rollback()
                return "dup"

        res = _race(engine, do_insert)
        ok = res.count("ok")
        dup = res.count("dup")
        if ok != 1 or dup != (N - 1):
            fail(f"concurrent device insert: expected exactly 1 ok, {N-1} dup; got ok={ok} dup={dup}")
        print(f"[mysql_concurrency] concurrent device insert (same device_ref): exactly 1 succeeded, "
              f"{dup} blocked by UNIQUE (no double-register)")

        # ---- 3) concurrent pairing-code consume (compare-and-set) ----
        code_hash = PREFIX + uuid.uuid4().hex
        with _new_conn(engine) as c:
            c.execute(text(
                "INSERT INTO device_pairing_codes "
                "(user_id, organization_id, code_hash, code_prefix, status, attempts, max_attempts, "
                " expires_at, created_at, updated_at) "
                "VALUES (999001, NULL, :h, 'xxxx', 'pending', 0, 5, DATE_ADD(NOW(), INTERVAL 5 MINUTE), NOW(), NOW())"
            ), {"h": code_hash})
            c.commit()
            pc_id = c.execute(text(
                "SELECT id FROM device_pairing_codes WHERE code_hash=:h"), {"h": code_hash}
            ).scalar()

        def do_consume(conn):
            r = conn.execute(text(
                "UPDATE device_pairing_codes SET status='consumed', consumed_at=NOW() "
                "WHERE id=:id AND status='pending'"), {"id": pc_id})
            conn.commit()
            return r.rowcount

        wins = sum(_race(engine, do_consume))
        if wins != 1:
            fail(f"concurrent pairing consume: expected exactly 1 winner, got {wins}")
        print("[mysql_concurrency] concurrent pairing-code consume: exactly 1 winner (single-use enforced)")

        # ---- 4) concurrent device revoke (compare-and-set) ----
        dev_ref2 = PREFIX + uuid.uuid4().hex[:16]
        with _new_conn(engine) as c:
            c.execute(ins_sql, {
                "uid": 999001, "ref": dev_ref2, "name": PREFIX + "revoke",
                "cred": PREFIX + "cred-" + uuid.uuid4().hex,
            })
            c.commit()
            dev_id = c.execute(text("SELECT id FROM devices WHERE device_ref=:r"), {"r": dev_ref2}).scalar()

        def do_revoke(conn):
            r = conn.execute(text(
                "UPDATE devices SET status='revoked', revoked_at=NOW(), revoked_reason='race' "
                "WHERE id=:id AND status='active'"), {"id": dev_id})
            conn.commit()
            return r.rowcount

        rev = sum(_race(engine, do_revoke))
        if rev != 1:
            fail(f"concurrent device revoke: expected exactly 1 transition, got {rev}")
        print("[mysql_concurrency] concurrent device revoke: exactly 1 transition (idempotent, no double-revoke)")

        # ---- 5) concurrent DSR delete claim (compare-and-set) ----
        ext = PREFIX + uuid.uuid4().hex
        with _new_conn(engine) as c:
            c.execute(text(
                "INSERT INTO pii_dsr_requests "
                "(organization_id, store_id, external_order_id, action, status, requested_by_user_id, "
                " reason, scope, requested_at, created_at, updated_at) "
                "VALUES (999001, 999002, :ext, 'delete', 'approved', 999003, 'race test', NULL, NOW(), NOW(), NOW())"
            ), {"ext": ext})
            c.commit()
            dsr_id = c.execute(text(
                "SELECT id FROM pii_dsr_requests WHERE external_order_id=:e"), {"e": ext}).scalar()

        def do_dsr_claim(conn):
            r = conn.execute(text(
                "UPDATE pii_dsr_requests SET status='executing' "
                "WHERE id=:id AND status='approved'"), {"id": dsr_id})
            conn.commit()
            return r.rowcount

        claims = sum(_race(engine, do_dsr_claim))
        if claims != 1:
            fail(f"concurrent DSR delete claim: expected exactly 1 claim, got {claims}")
        # 终态后再领取 -> 0（不可重放删除）
        with _new_conn(engine) as c:
            c.execute(text("UPDATE pii_dsr_requests SET status='completed' WHERE id=:id"), {"id": dsr_id})
            c.commit()
            again = c.execute(text(
                "UPDATE pii_dsr_requests SET status='executing' WHERE id=:id AND status='approved'"),
                {"id": dsr_id}).rowcount
            c.commit()
        if again != 0:
            fail(f"DSR re-claim after terminal state must affect 0 rows, got {again}")
        print("[mysql_concurrency] concurrent DSR delete claim: exactly 1 claim; terminal state not replayable")

        print("[mysql_concurrency] RESULT: PASS - real MySQL 8 concurrency guarantees verified "
              "(unique device_ref / single-use pairing / idempotent revoke / single DSR delete claim)")
    finally:
        _cleanup(engine)


if __name__ == "__main__":
    main()
