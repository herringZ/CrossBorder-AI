"""P2.7-001 多租户身份后端自动化测试（TASK-02）。

覆盖（对应 P2.7_IDENTITY §14 TASK-02 验收要点）：
- 身份/多组织/切换/设备撤销/配对过期/重放/未认证/跨租户
- 一次性配对码（重放 409）、过期 400、限次 429
- 设备凭证换用户 JWT、撤销即时 401、轮换旧凭证失效
- 响应无内部主键（最小暴露）、无明文 secret 落库
- SEC-1 实时成员校验（切换后降权即 403）
- 迁移 0009 可升级/降级
使用内存 SQLite（无需 MySQL/Redis）。真实 MySQL 并发原子性 = NOT VERIFIED。
"""
from __future__ import annotations

import os
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  注册全部模型
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.device import Device, DevicePairingCode
from app.models.enums import MemberRole, MemberStatus, OrganizationStatus
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.jwt import decode_hs256, encode_hs256
from app.security.membership import membership_cache
from app.services.identity_service import reset_pairing_attempts_for_tests
from app.services.rate_limit import InMemoryRateLimitStore, reset_rate_limit_store_for_tests

TEST_SECRET = "unit-test-jwt-secret-please-change"
PAIRING_PEPPER = "unit-test-pairing-code-pepper"
DEVICE_PEPPER = "unit-test-device-credential-pepper"

ORG_A, ORG_B, ORG_C = 1, 2, 4
USER_SINGLE = 11  # 仅在 ORG_A（owner）
USER_MULTI = 12   # ORG_A(operator) + ORG_B(admin)
USER_OTHER = 13   # 仅在 ORG_B（owner）

FORBIDDEN_KEYS = {
    "organization_id",
    "user_id",
    "device_id",
    "password_hash",
    "credential_hash",
}


@pytest.fixture()
def env_engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", PAIRING_PEPPER)
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", DEVICE_PEPPER)
    monkeypatch.setenv("MEMBERSHIP_CACHE_ENABLED", "false")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Acme Co", slug="acme", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_B, name="Beta Ltd", slug="beta", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_C, name="Gamma", slug="gamma", status=OrganizationStatus.ACTIVE),
                User(id=USER_SINGLE, email="single@example.com"),
                User(id=USER_MULTI, email="multi@example.com"),
                User(id=USER_OTHER, email="other@example.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_SINGLE,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=USER_MULTI,
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_B, user_id=USER_MULTI,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=4, organization_id=ORG_B, user_id=USER_OTHER,
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
            ]
        )
        s.commit()

    membership_cache.clear()
    reset_pairing_attempts_for_tests()
    reset_rate_limit_store_for_tests(InMemoryRateLimitStore())

    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    yield engine
    app.dependency_overrides.clear()
    membership_cache.clear()
    reset_pairing_attempts_for_tests()
    engine.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def client(env_engine):
    with TestClient(app) as c:
        yield c


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def user_token(user: int, org: int | None = None, role: str = "operator") -> str:
    now = int(time.time())
    claims = {"sub": str(user), "typ": "user", "aud": "web", "iat": now, "nbf": now, "exp": now + 600}
    if org is not None:
        claims["org"] = org
    claims["role"] = role
    return encode_hs256(claims, TEST_SECRET)


def bearer(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def device_auth(secret: str) -> dict:
    return {"Authorization": f"Device {secret}"}


def make_code(client: TestClient, *, user: int, org: int | None = None) -> str:
    r = client.post(
        "/api/v1/identity/devices/pairing-codes", json={}, headers=bearer(user_token(user, org))
    )
    assert r.status_code == 201, r.text
    return r.json()["pairing_code"]


def pair(client: TestClient, code: str, *, platform: str = "dsh"):
    return client.post(
        "/api/v1/identity/devices/pair",
        json={"pairing_code": code, "device_name": "TestDev", "platform": platform},
    )


def assert_no_internal_keys(obj) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k not in FORBIDDEN_KEYS, f"泄露内部字段: {k}"
            assert_no_internal_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_internal_keys(item)


# --------------------------------------------------------------------------- #
# 全链路：配对 -> 换用户 JWT -> 自省 -> 访问业务（SEC-1）
# --------------------------------------------------------------------------- #
def test_full_flow_single_org(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    r = pair(client, code)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["device_ref"].startswith("dev_")
    assert body["credential_type"] == "device"
    assert body["credential_version"] == 1
    assert body["user"]["email"] == "single@example.com"
    # 单组织用户：配对时自动设为活动组织（I6 允许）
    assert body["active_org"]["org_ref"] == "acme"
    assert {o["org_ref"] for o in body["orgs"]} == {"acme"}
    assert_no_internal_keys(body)

    device_ref = body["device_ref"]
    secret = body["device_credential"]

    # E3：设备凭证换用户 JWT
    r = client.post("/api/v1/identity/mcp/token", headers=device_auth(secret))
    assert r.status_code == 200, r.text
    tok = r.json()
    assert tok["token_type"] == "Bearer"
    assert tok["active_org"]["org_ref"] == "acme"
    assert tok["device_ref"] == device_ref
    assert_no_internal_keys(tok)

    claims = decode_hs256(tok["access_token"], TEST_SECRET)
    assert claims["sub"] == str(USER_SINGLE)
    assert claims["org"] == ORG_A
    assert claims["aud"] == "mcp-backend"
    assert claims["typ"] == "user"
    assert "dev" in claims

    # E9：自省
    r = client.get("/api/v1/identity/me", headers=bearer(tok["access_token"]))
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["user"]["email"] == "single@example.com"
    assert me["active_org"]["org_ref"] == "acme"
    assert_no_internal_keys(me)

    # 用换发的用户 JWT 访问受保护业务路由（SEC-1 复核 + dev 设备校验）
    r = client.get("/api/v1/whoami", headers=bearer(tok["access_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["organization_id"] == ORG_A


def test_pair_no_secret_persisted_in_plaintext(client: TestClient, env_engine) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    r = pair(client, code)
    secret = r.json()["device_credential"]
    with Session(env_engine) as s:
        device = s.query(Device).one()
        assert device.credential_hash != secret
        assert secret not in (device.credential_hash or "")
        # 配对码明文不落库
        pc = s.query(DevicePairingCode).one()
        assert pc.code_hash != code
        assert code not in (pc.code_hash or "")


# --------------------------------------------------------------------------- #
# 配对：无效 / 过期 / 重放 / 限次
# --------------------------------------------------------------------------- #
def test_pair_invalid_code_400(client: TestClient) -> None:
    r = pair(client, "ZZZZZ-ZZZZZ")
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "invalid_pairing_code"


def test_pair_expired_400(client: TestClient, env_engine) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    with Session(env_engine) as s:
        pc = s.query(DevicePairingCode).one()
        pc.expires_at = pc.expires_at.replace(year=2000)
        s.commit()
    r = pair(client, code)
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "invalid_pairing_code"


def test_pair_replay_409(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    r1 = pair(client, code)
    assert r1.status_code == 201, r1.text
    r2 = pair(client, code)
    assert r2.status_code == 409, r2.text
    assert r2.json()["code"] == "pairing_code_replayed"


def test_pair_too_many_attempts_429(client: TestClient) -> None:
    statuses = []
    codes = []
    for _ in range(8):
        resp = pair(client, "AAAAA-AAAAA")
        statuses.append(resp.status_code)
        codes.append(resp.json().get("code"))
    assert 429 in statuses
    assert "too_many_attempts" in codes


# --------------------------------------------------------------------------- #
# 未认证 / 越权
# --------------------------------------------------------------------------- #
def test_unauthenticated_401(client: TestClient) -> None:
    assert client.post("/api/v1/identity/devices/pairing-codes", json={}).status_code == 401
    assert client.get("/api/v1/identity/devices").status_code == 401
    assert client.get("/api/v1/identity/orgs").status_code == 401
    assert client.get("/api/v1/identity/me").status_code == 401


def test_device_credential_rejected_on_user_only_endpoints(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    secret = pair(client, code).json()["device_credential"]
    # E1 仅接受用户 JWT，设备凭证应被拒
    r = client.post("/api/v1/identity/devices/pairing-codes", json={}, headers=device_auth(secret))
    assert r.status_code == 401


def test_list_devices_no_secret(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    pair(client, code)
    r = client.get("/api/v1/identity/devices", headers=bearer(user_token(USER_SINGLE, ORG_A, "owner")))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["device_ref"].startswith("dev_")
    assert "credential_hash" not in item
    assert "device_credential" not in item
    assert_no_internal_keys(item)


# --------------------------------------------------------------------------- #
# 撤销即时 / 轮换
# --------------------------------------------------------------------------- #
def test_revoke_device_immediate(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    secret = pair(client, code).json()["device_credential"]
    device_ref = None
    # 换发用户 JWT（带 dev）
    r = client.post("/api/v1/identity/mcp/token", headers=device_auth(secret))
    assert r.status_code == 200
    tok = r.json()["access_token"]
    device_ref = r.json()["device_ref"]
    # 撤销前：token 可访问
    assert client.get("/api/v1/whoami", headers=bearer(tok)).status_code == 200
    # 撤销
    r = client.delete(f"/api/v1/identity/devices/{device_ref}", headers=bearer(user_token(USER_SINGLE, ORG_A, "owner")))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "revoked"
    # 撤销后：设备凭证换 token 立即 401（rejected）
    r = client.post("/api/v1/identity/mcp/token", headers=device_auth(secret))
    assert r.status_code == 401, r.text
    # 已签发的用户 JWT（带 dev）逐请求被拒 401（device_revoked）
    r = client.get("/api/v1/whoami", headers=bearer(tok))
    assert r.status_code == 401, r.text
    assert r.json()["code"] == "device_revoked"


def test_rotate_invalidates_old_credential(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    old_secret = pair(client, code).json()["device_credential"]
    device_ref = client.get(
        "/api/v1/identity/devices", headers=bearer(user_token(USER_SINGLE, ORG_A, "owner"))
    ).json()["items"][0]["device_ref"]
    # 旧凭证可用
    assert client.post("/api/v1/identity/mcp/token", headers=device_auth(old_secret)).status_code == 200
    # 轮换
    r = client.post(
        f"/api/v1/identity/devices/{device_ref}/rotate",
        headers=bearer(user_token(USER_SINGLE, ORG_A, "owner")),
    )
    assert r.status_code == 200, r.text
    new_secret = r.json()["device_credential"]
    assert new_secret != old_secret
    assert r.json()["credential_version"] == 2
    # 旧凭证失效
    assert client.post("/api/v1/identity/mcp/token", headers=device_auth(old_secret)).status_code == 401
    # 新凭证可用
    assert client.post("/api/v1/identity/mcp/token", headers=device_auth(new_secret)).status_code == 200


# --------------------------------------------------------------------------- #
# 多组织 / 切换 / 跨租户 / 实时成员校验
# --------------------------------------------------------------------------- #
def test_orgs_list_and_active_flag(client: TestClient) -> None:
    r = client.get("/api/v1/identity/orgs", headers=bearer(user_token(USER_MULTI, ORG_A, "operator")))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    refs = {i["org_ref"]: i for i in items}
    assert set(refs) == {"acme", "beta"}
    assert refs["acme"]["is_active"] is True
    assert refs["beta"]["is_active"] is False
    assert_no_internal_keys(items)


def test_switch_org_member_ok(client: TestClient) -> None:
    r = client.post(
        "/api/v1/identity/orgs/beta/switch",
        headers=bearer(user_token(USER_MULTI, ORG_A, "operator")),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["active_org"]["org_ref"] == "beta"
    assert body["active_org"]["role"] == "admin"  # 以 DB 为准
    claims = decode_hs256(body["access_token"], TEST_SECRET)
    assert claims["org"] == ORG_B
    assert claims["role"] == "admin"


def test_switch_org_non_member_403(client: TestClient) -> None:
    # USER_SINGLE 不是 gamma 成员
    r = client.post(
        "/api/v1/identity/orgs/gamma/switch",
        headers=bearer(user_token(USER_SINGLE, ORG_A, "owner")),
    )
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "not_a_member"


def test_switch_org_not_found_404(client: TestClient) -> None:
    r = client.post(
        "/api/v1/identity/orgs/does-not-exist/switch",
        headers=bearer(user_token(USER_SINGLE, ORG_A, "owner")),
    )
    assert r.status_code == 404, r.text
    assert r.json()["code"] == "organization_not_found"


def test_multi_org_no_arbitrary_active_org(client: TestClient) -> None:
    # 多组织用户配对：不随便选活动组织（active_org=None）
    code = make_code(client, user=USER_MULTI, org=ORG_A)
    r = pair(client, code)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["active_org"] is None
    assert {o["org_ref"] for o in body["orgs"]} == {"acme", "beta"}
    secret = body["device_credential"]

    # 换 token：无活动组织 -> active_org=None，token 无 org 提示 -> 业务路由 403（无单组织兜底）
    r = client.post("/api/v1/identity/mcp/token", headers=device_auth(secret))
    assert r.status_code == 200, r.text
    tok_body = r.json()
    assert tok_body["active_org"] is None
    claims = decode_hs256(tok_body["access_token"], TEST_SECRET)
    assert "org" not in claims
    assert client.get("/api/v1/whoami", headers=bearer(tok_body["access_token"])).status_code == 403

    # 设备模式切换组织后，活动组织生效
    r = client.post("/api/v1/identity/orgs/beta/switch", headers=device_auth(secret))
    assert r.status_code == 200, r.text
    assert r.json()["active_org"]["org_ref"] == "beta"
    r = client.post("/api/v1/identity/mcp/token", headers=device_auth(secret))
    assert r.json()["active_org"]["org_ref"] == "beta"


def test_membership_realtime_after_switch(client: TestClient, env_engine) -> None:
    r = client.post(
        "/api/v1/identity/orgs/beta/switch",
        headers=bearer(user_token(USER_MULTI, ORG_A, "operator")),
    )
    tok = r.json()["access_token"]
    assert client.get("/api/v1/whoami", headers=bearer(tok)).status_code == 200
    # 实时禁用成员 -> 旧 token 立即 403
    with Session(env_engine) as s:
        m = s.query(OrganizationMember).filter_by(organization_id=ORG_B, user_id=USER_MULTI).one()
        m.status = MemberStatus.DISABLED
        s.commit()
    r = client.get("/api/v1/whoami", headers=bearer(tok))
    assert r.status_code == 403, r.text


def test_cross_user_device_access_denied(client: TestClient) -> None:
    code = make_code(client, user=USER_SINGLE, org=ORG_A)
    r = pair(client, code)
    device_ref = r.json()["device_ref"]
    # USER_OTHER 试图轮换/撤销 USER_SINGLE 的设备 -> 404（不泄露存在性）
    other = bearer(user_token(USER_OTHER, ORG_B, "owner"))
    assert client.post(f"/api/v1/identity/devices/{device_ref}/rotate", headers=other).status_code == 404
    assert client.delete(f"/api/v1/identity/devices/{device_ref}", headers=other).status_code == 404


# --------------------------------------------------------------------------- #
# 配置：启动期要求身份 pepper（fail-closed）
# --------------------------------------------------------------------------- #
def test_startup_requires_identity_peppers(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings
    from app.core.security_checks import SecurityConfigError, validate_security_configuration

    monkeypatch.delenv("PAIRING_CODE_PEPPER", raising=False)
    monkeypatch.delenv("DEVICE_CREDENTIAL_PEPPER", raising=False)
    get_settings.cache_clear()
    s = Settings(
        _env_file=None,
        credential_encryption_key="k",
        license_code_pepper="p",
        auth_jwt_secret="j",
    )
    with pytest.raises(SecurityConfigError) as ei:
        validate_security_configuration(s)
    msg = str(ei.value)
    assert "PAIRING_CODE_PEPPER" in msg
    assert "DEVICE_CREDENTIAL_PEPPER" in msg
    get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# 迁移 0009 可升级 / 降级
# --------------------------------------------------------------------------- #
def test_migration_upgrade_downgrade(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    from alembic import command
    from alembic.config import Config

    db_path = tmp_path / "mig.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", PAIRING_PEPPER)
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", DEVICE_PEPPER)
    get_settings.cache_clear()

    backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    # 使用内存 Config（不读取 alembic.ini），避免 env.py 的 fileConfig() 重配全局 logging
    # （fileConfig 默认 disable_existing_loggers=True，会破坏其它测试模块的 logger）。
    cfg = Config()
    cfg.set_main_option("script_location", os.path.join(backend_root, "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    def _tables() -> set[str]:
        con = sqlite3.connect(str(db_path))
        try:
            return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        finally:
            con.close()

    command.upgrade(cfg, "head")
    names_up = _tables()
    assert "devices" in names_up
    assert "device_pairing_codes" in names_up

    command.downgrade(cfg, "base")
    names_down = _tables()
    assert "devices" not in names_down
    assert "device_pairing_codes" not in names_down
    get_settings.cache_clear()
