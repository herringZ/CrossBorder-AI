"""领域模型 / 加密 / 多租户守卫 单元测试。

使用内存 SQLite 验证：
- 12 张表注册；
- 平台凭证在库内为密文、ORM 读回为明文（透明加密）；
- 激活码仅以 Hash 形式存在；
- 多租户守卫拒绝跨租户访问。
无需 MySQL/Redis。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.models  # noqa: F401  注册全部模型
from app.core import crypto
from app.core.config import get_settings
from app.db.base import Base
from app.models.enums import CredentialType
from app.models.organization import Organization
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.security.license import (
    generate_activation_code,
    hash_activation_code,
    verify_activation_code,
)
from app.security.tenant import (
    TenantAccessError,
    TenantContext,
    assert_tenant_access,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", crypto.generate_encryption_key())
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-pepper")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


EXPECTED_TABLES = {
    "users",
    "organizations",
    "organization_members",
    "licenses",
    "license_activations",
    "stores",
    "platform_accounts",
    "platform_credentials",
    "oauth_states",
    "sync_jobs",
    "sync_cursors",
    "agent_tasks",
}


def test_metadata_has_12_core_tables() -> None:
    assert EXPECTED_TABLES.issubset(set(Base.metadata.tables))


def test_credential_encrypted_at_rest_and_decrypted_on_read() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    secret = "shopee-access-token-abc123"

    with Session(engine) as s:
        org = Organization(id=1, name="Org", slug="org")
        s.add(org)
        s.flush()
        store = Store(id=1, organization_id=1, name="Store", external_store_id="shop-1")
        s.add(store)
        s.flush()
        acct = PlatformAccount(
            id=1, organization_id=1, store_id=1, external_account_id="merchant-1"
        )
        s.add(acct)
        s.flush()
        cred = PlatformCredential(
            id=1,
            organization_id=1,
            platform_account_id=1,
            credential_type=CredentialType.ACCESS_TOKEN,
            secret_value=secret,
        )
        s.add(cred)
        s.commit()

    with Session(engine) as s2:
        raw = s2.execute(
            text("SELECT secret_value FROM platform_credentials WHERE id=1")
        ).scalar_one()
        # 库内是密文，绝不是明文
        assert raw != secret
        assert secret not in str(raw)
        # ORM 读回自动解密为明文
        obj = s2.get(PlatformCredential, 1)
        assert obj.secret_value == secret


def test_activation_code_stored_as_hash_only() -> None:
    code = generate_activation_code()
    digest = hash_activation_code(code)
    assert digest != code
    assert len(digest) == 64  # sha256 hex
    assert verify_activation_code(code, digest) is True
    assert verify_activation_code(code.lower(), digest) is True  # 大小写不敏感归一
    assert verify_activation_code("WRONG-CODE", digest) is False


def test_tenant_guard_blocks_cross_tenant() -> None:
    class _Obj:
        organization_id = 42

    ok = TenantContext(organization_id=42, user_id=1, role="operator")
    bad = TenantContext(organization_id=7, user_id=2, role="operator")
    assert_tenant_access(ok, _Obj())  # 不抛异常
    with pytest.raises(TenantAccessError):
        assert_tenant_access(bad, _Obj())
