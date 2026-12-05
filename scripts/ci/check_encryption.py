"""CI: 断言平台凭证 Token 在真实 MySQL 中密文落库、ORM 读回明文。

使用真实数据库连接（DATABASE_URL，必须 MySQL）与加密密钥（CREDENTIAL_ENCRYPTION_KEY）。
"""
from __future__ import annotations

import os
import sys
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.base import Base  # noqa: F401  (确保模型注册)
import app.models  # noqa: F401
from app.models.enums import AccountType, CredentialType, Platform, StoreStatus
from app.models.organization import Organization
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.security.tenant import TenantContext


def main() -> None:
    db_url = os.environ.get("DATABASE_URL", "")
    if not db_url:
        sys.exit("[check_encryption] DATABASE_URL missing")
    engine = create_engine(db_url)
    if engine.dialect.name != "mysql":
        sys.exit(f"[check_encryption] MUST be MySQL, got {engine.dialect.name}")

    secret = "CI-ACCESS-TOKEN-" + uuid.uuid4().hex
    suffix = uuid.uuid4().hex[:8]
    with Session(engine) as s:
        org = Organization(name="CI Org", slug=f"ci-org-{suffix}")
        s.add(org)
        s.flush()
        store = Store(
            organization_id=org.id,
            platform=Platform.SHOPEE,
            name="CI Store",
            external_store_id=f"ci-store-{suffix}",
            status=StoreStatus.ACTIVE,
        )
        s.add(store)
        s.flush()
        acct = PlatformAccount(
            organization_id=org.id,
            store_id=store.id,
            platform=Platform.SHOPEE,
            account_type=AccountType.MERCHANT,
            external_account_id=f"ci-acct-{suffix}",
        )
        s.add(acct)
        s.flush()
        cred = PlatformCredential(
            organization_id=org.id,
            platform_account_id=acct.id,
            credential_type=CredentialType.ACCESS_TOKEN,
            secret_value=secret,
        )
        s.add(cred)
        s.commit()
        cred_id = cred.id

    with Session(engine) as s2:
        raw = s2.execute(
            text("SELECT secret_value FROM platform_credentials WHERE id=:i"),
            {"i": cred_id},
        ).scalar_one()
        if secret in str(raw):
            sys.exit("[check_encryption] FAIL: token stored in PLAINTEXT!")
        obj = s2.get(PlatformCredential, cred_id)
        if obj.secret_value != secret:
            sys.exit("[check_encryption] FAIL: decrypt mismatch")
        print(f"[check_encryption] raw(stored) prefix={str(raw)[:12]!r}")
        print("[check_encryption] OK: encrypted at rest, decrypts to plaintext")


if __name__ == "__main__":
    main()
