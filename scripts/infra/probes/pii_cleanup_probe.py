"""PII cleanup probe against REAL MySQL (uses the app's own task + PiiRetentionService).

Subcommands:
  seed                 Create org + store + an EXPIRED order_buyer_pii row (uses DATABASE_URL,
                       run with the MIGRATOR account because organizations is read-only for the
                       runtime account). Prints the seeded external_order_id.
  run                  Execute app.tasks.pii_cleanup.cleanup_expired_pii synchronously against the
                       real DB (uses DATABASE_URL = runtime account). Honors PII_CLEANUP_ENABLED /
                       PII_LEGAL_ACK from env. Prints the result dict, and if processed>0 verifies
                       the seeded row is DEIDENTIFIED and buyer PII columns are NULL.

Env: DATABASE_URL, CREDENTIAL_ENCRYPTION_KEY, PII_CLEANUP_ENABLED, PII_LEGAL_ACK.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta

EXTERNAL_ORDER_ID = "INFRA-PII-EXPIRED-0001"


def cmd_seed() -> None:
    from app.db.session import SessionLocal
    from app.models.organization import Organization
    from app.models.pii import OrderBuyerPII
    from app.models.store import Store

    with SessionLocal() as s:
        # clean prior probe rows (idempotent re-runs)
        from sqlalchemy import delete, select
        old = s.execute(select(OrderBuyerPII).where(OrderBuyerPII.external_order_id == EXTERNAL_ORDER_ID)).scalars().all()
        for o in old:
            s.delete(o)
        s.flush()
        org = Organization(name="infra-probe", slug=f"infra-probe-{uuid.uuid4().hex[:10]}")
        s.add(org); s.flush()
        store = Store(organization_id=org.id, name="infra-store", external_store_id=f"ext-{uuid.uuid4().hex[:8]}")
        s.add(store); s.flush()
        pii = OrderBuyerPII(
            organization_id=org.id,
            store_id=store.id,
            external_order_id=EXTERNAL_ORDER_ID,
            buyer_name="Expired Buyer",
            buyer_phone="0900000000",
            buyer_address="Taipei expired address",
            retention_expire_at=datetime.utcnow() - timedelta(days=1),
        )
        s.add(pii); s.commit()
        print(f"[pii_probe] seeded org={org.id} store={store.id} pii={pii.id} external_order_id={EXTERNAL_ORDER_ID}")


def cmd_run() -> None:
    from app.tasks.pii_cleanup import cleanup_expired_pii
    result = cleanup_expired_pii.apply().get()
    print("[pii_probe] cleanup result: " + json.dumps(result, default=str))

    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.enums import PIIStatus
    from app.models.pii import OrderBuyerPII
    with SessionLocal() as s:
        row = s.execute(select(OrderBuyerPII).where(OrderBuyerPII.external_order_id == EXTERNAL_ORDER_ID)).scalars().first()
        if row is None:
            print("[pii_probe] note: seeded row not found (expected only if not seeded)")
            return
        status = row.status.value if hasattr(row.status, "value") else row.status
        print(f"[pii_probe] seeded row status={status} buyer_name={row.buyer_name!r} buyer_phone={row.buyer_phone!r}")
        enabled = os.environ.get("PII_CLEANUP_ENABLED", "").lower() == "true"
        if enabled:
            assert result.get("processed", 0) >= 1, f"expected processed>=1 when enabled, got {result}"
            assert status == PIIStatus.DEIDENTIFIED.value, f"expected deidentified, got {status}"
            assert row.buyer_name is None and row.buyer_phone is None, "buyer PII should be nulled"
            print("[pii_probe] ENABLED path OK: expired row deidentified, PII cleared, processed>=1")
        else:
            assert result.get("skipped") is True, f"expected skipped=True when disabled, got {result}"
            assert result.get("processed", -1) == 0, f"expected processed==0 when disabled, got {result}"
            print("[pii_probe] DEFAULT-OFF path OK: cleanup skipped, processed=0, row untouched")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "seed":
        cmd_seed()
    elif cmd == "run":
        cmd_run()
    else:
        sys.exit("usage: pii_cleanup_probe.py {seed|run}")


if __name__ == "__main__":
    main()
