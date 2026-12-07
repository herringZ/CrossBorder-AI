"""P2.8-01 Web 身份生产化后端自动化测试。

覆盖验收要点：
- 注册（邀请制）/ 登录 / 登出 / 当前用户 / 改密 / 刷新轮换 / 撤销 / 密码重置
- JWT 明确 iss/aud/sub/exp/typ；AUTH_JWT_AUDIENCE/ISSUER 一致性（错误 aud/iss 拒绝）
- refresh token 不可作为访问令牌；轮换后旧刷新令牌重用 → 整族撤销
- 改密后旧访问令牌即时失效（auth_epoch）
- Organization CRUD + 切换（服务端解析）；Membership 邀请/接受/角色/禁用/移除
- 邀请过期/重放/邮箱不匹配；未认证 401；跨租户 403
- 设备轮换后在途 JWT 即时失效（dev_ver，多实例一致，读 DB）
- 迁移 0010 可升级/降级
使用内存 SQLite（无 MySQL/Redis）。
"""
from __future__ import annotations

import os
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 注册所有模型
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.auth_credentials import MembershipInvite, PasswordResetToken
from app.models.device import Device
from app.models.enums import (
    MemberRole,
    MemberStatus,
    MembershipInviteStatus,
    OrganizationStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security.jwt import decode_hs256, encode_hs256
from app.security.membership import membership_cache
from app.security.password import hash_password
from app.services.identity_service import reset_pairing_attempts_for_tests
from app.services.rate_limit import InMemoryRateLimitStore, reset_rate_limit_store_for_tests

TEST_SECRET = "unit-test-jwt-secret-please-change"
ISSUER = "crossborder-ai"
PASSWORD = "Passw0rd!"

ORG_A, ORG_B = 1, 2
U_OWNER = 101      # org A owner
U_ADMIN = 102      # org A admin
U_OTHER = 103      # org B owner (cross-tenant)
U_MULTI = 104      # org A operator + org B admin


@pytest.fixture()
def env_engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("AUTH_JWT_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "web,mcp-backend")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", "unit-test-pairing-code-pepper")
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", "unit-test-device-credential-pepper")
    monkeypatch.setenv("MEMBERSHIP_CACHE_ENABLED", "false")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_WINDOW", "50")
    monkeypatch.setenv("REGISTRATION_MODE", "invite")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    pw = hash_password(PASSWORD)
    with Session(engine) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Acme Co", slug="acme", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_B, name="Beta Ltd", slug="beta", status=OrganizationStatus.ACTIVE),
                User(id=U_OWNER, email="owner@example.com", password_hash=pw),
                User(id=U_ADMIN, email="admin@example.com", password_hash=pw),
                User(id=U_OTHER, email="other@example.com", password_hash=pw),
                User(id=U_MULTI, email="multi@example.com", password_hash=pw),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=U_OWNER, member_ref="mem_owner",
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_A, user_id=U_ADMIN, member_ref="mem_admin",
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=3, organization_id=ORG_B, user_id=U_OTHER, member_ref="mem_other",
                                   role=MemberRole.OWNER, status=MemberStatus.ACTIVE),
                OrganizationMember(id=4, organization_id=ORG_A, user_id=U_MULTI, member_ref="mem_multi_a",
                                   role=MemberRole.OPERATOR, status=MemberStatus.ACTIVE),
                OrganizationMember(id=5, organization_id=ORG_B, user_id=U_MULTI, member_ref="mem_multi_b",
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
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


def bearer(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def login(client: TestClient, email: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def access_of(client: TestClient, email: str) -> str:
    r = login(client, email)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


# --------------------------------------------------------------------------- #
# 登录 / 当前用户 / JWT claims（iss/aud/typ）
# --------------------------------------------------------------------------- #
def test_login_success_and_me(client: TestClient) -> None:
    r = login(client, "owner@example.com")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "Bearer"
    assert body["user"]["email"] == "owner@example.com"
    assert body["active_org"]["org_ref"] == "acme"
    claims = decode_hs256(body["access_token"], TEST_SECRET, issuer=ISSUER, audience="web")
    assert claims["sub"] == str(U_OWNER)
    assert claims["typ"] == "access"
    assert claims["aud"] == "web"
    assert claims["iss"] == ISSUER
    assert "jti" in claims and "epo" in claims

    r = client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["user"]["email"] == "owner@example.com"
    assert {o["org_ref"] for o in me["orgs"]} == {"acme"}


def test_login_wrong_password_401(client: TestClient) -> None:
    r = login(client, "owner@example.com", "wrong-password")
    assert r.status_code == 401, r.text
    assert r.json()["code"] == "invalid_credentials"


def test_login_unknown_email_401(client: TestClient) -> None:
    r = login(client, "nobody@example.com")
    assert r.status_code == 401, r.text


def test_login_disabled_user_403(client: TestClient, env_engine) -> None:
    with Session(env_engine) as s:
        u = s.get(User, U_OWNER)
        u.is_active = False
        s.commit()
    r = login(client, "owner@example.com")
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "account_disabled"


def test_login_lockout_after_failures(client: TestClient) -> None:
    # 前 4 次密码错误 -> 401；第 5 次达到上限 -> 429 并锁定
    for _ in range(4):
        r = login(client, "admin@example.com", "bad")
        assert r.status_code == 401, r.text
    r = login(client, "admin@example.com", "bad")
    assert r.status_code == 429, r.text
    assert r.json()["code"] == "account_locked"
    # 即使密码正确也仍锁定
    r = login(client, "admin@example.com", PASSWORD)
    assert r.status_code == 429, r.text


# --------------------------------------------------------------------------- #
# JWT aud/iss 一致性：错误 aud/iss 一律拒绝
# --------------------------------------------------------------------------- #
def _craft(sub: int, *, aud="web", iss=ISSUER, typ="access", org=ORG_A, role="owner") -> str:
    now = int(time.time())
    claims = {
        "sub": str(sub), "typ": typ, "aud": aud, "iss": iss, "org": org, "role": role,
        "iat": now, "nbf": now, "exp": now + 600,
    }
    return encode_hs256(claims, TEST_SECRET)


def test_wrong_audience_rejected(client: TestClient) -> None:
    r = client.get("/api/v1/auth/me", headers=bearer(_craft(U_OWNER, aud="evil-aud")))
    assert r.status_code == 401, r.text


def test_wrong_issuer_rejected(client: TestClient) -> None:
    r = client.get("/api/v1/auth/me", headers=bearer(_craft(U_OWNER, iss="evil-issuer")))
    assert r.status_code == 401, r.text


def test_refresh_token_not_usable_as_access(client: TestClient) -> None:
    body = login(client, "owner@example.com").json()
    r = client.get("/api/v1/auth/me", headers=bearer(body["refresh_token"]))
    assert r.status_code == 401, r.text


# --------------------------------------------------------------------------- #
# 刷新轮换 + 重放检测
# --------------------------------------------------------------------------- #
def test_refresh_rotation_and_reuse_detection(client: TestClient) -> None:
    body = login(client, "owner@example.com").json()
    old_refresh = body["refresh_token"]
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r.status_code == 200, r.text
    new_body = r.json()
    assert new_body["refresh_token"] != old_refresh
    # 新访问令牌可访问
    assert client.get("/api/v1/auth/me", headers=bearer(new_body["access_token"])).status_code == 200
    # 旧刷新令牌重用 -> 整族撤销 401
    r2 = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r2.status_code == 401, r2.text
    assert r2.json()["code"] == "token_revoked"
    # 新建的刷新令牌也因整族撤销而失效
    r3 = client.post("/api/v1/auth/refresh", json={"refresh_token": new_body["refresh_token"]})
    assert r3.status_code == 401, r3.text


# --------------------------------------------------------------------------- #
# 改密 -> 旧访问令牌即时失效
# --------------------------------------------------------------------------- #
def test_change_password_invalidates_access_token(client: TestClient) -> None:
    body = login(client, "owner@example.com").json()
    access = body["access_token"]
    assert client.get("/api/v1/auth/me", headers=bearer(access)).status_code == 200
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "NewPassw0rd!"},
        headers=bearer(access),
    )
    assert r.status_code == 200, r.text
    # 旧访问令牌因 auth_epoch 递增即时 401
    assert client.get("/api/v1/auth/me", headers=bearer(access)).status_code == 401
    # 旧密码登录失败，新密码成功
    assert login(client, "owner@example.com", PASSWORD).status_code == 401
    assert login(client, "owner@example.com", "NewPassw0rd!").status_code == 200


# --------------------------------------------------------------------------- #
# 密码重置（一次性、短时）
# --------------------------------------------------------------------------- #
def test_password_reset_flow(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # P2.8 Reviewer M4：生产默认 password_reset_return_token=False（防账号接管）；
    # dev/test 显式开启以验证端到端重置流程。
    from app.core.config import get_settings as _gs

    monkeypatch.setattr(_gs(), "password_reset_return_token", True, raising=False)
    r = client.post("/api/v1/auth/password-reset/request", json={"email": "owner@example.com"})
    assert r.status_code == 202, r.text
    token = r.json().get("reset_token")
    assert token
    r = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"reset_token": token, "new_password": "ResetPass1!"},
    )
    assert r.status_code == 200, r.text
    assert login(client, "owner@example.com", "ResetPass1!").status_code == 200
    # 令牌一次性：再次使用失败
    r = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"reset_token": token, "new_password": "Another1!"},
    )
    assert r.status_code == 400, r.text


def test_password_reset_unknown_email_no_enumeration(client: TestClient) -> None:
    r = client.post("/api/v1/auth/password-reset/request", json={"email": "ghost@example.com"})
    assert r.status_code == 202, r.text
    assert "reset_token" not in r.json()


# --------------------------------------------------------------------------- #
# 注册 / 邀请：一次性、过期、重放、邮箱不匹配
# --------------------------------------------------------------------------- #
def _create_invite(client: TestClient, access: str, email: str, role: str = "operator") -> str:
    r = client.post(
        "/api/v1/orgs/acme/invites",
        json={"email": email, "role": role},
        headers=bearer(access),
    )
    assert r.status_code == 201, r.text
    return r.json()["invite_token"]


def test_register_via_invite_full_flow(client: TestClient) -> None:
    owner_access = access_of(client, "owner@example.com")
    invite_token = _create_invite(client, owner_access, "newbie@example.com", "operator")
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "newbie@example.com", "password": "NewbiePass1!", "invite_token": invite_token},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["email"] == "newbie@example.com"
    assert body["active_org"]["org_ref"] == "acme"
    assert body["active_org"]["role"] == "operator"
    # 能登录
    assert login(client, "newbie@example.com", "NewbiePass1!").status_code == 200
    # 会员列表含新成员
    r = client.get("/api/v1/orgs/acme/members", headers=bearer(owner_access))
    assert r.status_code == 200, r.text
    emails = {m.get("email") for m in r.json()["items"]}
    assert "newbie@example.com" in emails


def test_register_invite_replay_409(client: TestClient) -> None:
    owner_access = access_of(client, "owner@example.com")
    invite_token = _create_invite(client, owner_access, "replay@example.com", "viewer")
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "replay@example.com", "password": "ReplayPass1!", "invite_token": invite_token},
    )
    assert r.status_code == 201, r.text
    # 同一令牌换新邮箱重放 -> invite_replayed 409
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "replay2@example.com", "password": "ReplayPass2!", "invite_token": invite_token},
    )
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "invite_replayed"


def test_register_invite_expired_400(client: TestClient, env_engine) -> None:
    owner_access = access_of(client, "owner@example.com")
    invite_token = _create_invite(client, owner_access, "late@example.com", "viewer")
    with Session(env_engine) as s:
        inv = s.query(MembershipInvite).one()
        inv.expires_at = inv.expires_at.replace(year=2000)
        s.commit()
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "late@example.com", "password": "LatePass1!", "invite_token": invite_token},
    )
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "invalid_invite"


def test_register_invite_email_mismatch(client: TestClient) -> None:
    owner_access = access_of(client, "owner@example.com")
    invite_token = _create_invite(client, owner_access, "target@example.com", "viewer")
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "different@example.com", "password": "DiffPass1!", "invite_token": invite_token},
    )
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "invite_email_mismatch"


def test_register_requires_invite_403(client: TestClient) -> None:
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "nodinvite@example.com", "password": "NoInvite1!"},
    )
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "invite_required"


def test_open_registration_creates_personal_org(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REGISTRATION_MODE", "open")
    get_settings.cache_clear()
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "opener@example.com", "password": "OpenPass1!", "display_name": "Opener"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["active_org"] is not None
    assert body["active_org"]["role"] == "owner"
    assert login(client, "opener@example.com", "OpenPass1!").status_code == 200
    get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# 组织 CRUD + 切换（服务端解析）
# --------------------------------------------------------------------------- #
def test_org_create_and_list(client: TestClient) -> None:
    access = access_of(client, "owner@example.com")
    r = client.post("/api/v1/orgs", json={"name": "New Co"}, headers=bearer(access))
    assert r.status_code == 201, r.text
    new_ref = r.json()["org_ref"]
    r = client.get("/api/v1/orgs", headers=bearer(access))
    assert r.status_code == 200, r.text
    refs = {o["org_ref"] for o in r.json()["items"]}
    assert {"acme", new_ref}.issubset(refs)
    # 新组织角色为 owner
    detail = {o["org_ref"]: o for o in r.json()["items"]}[new_ref]
    assert detail["role"] == "owner"


def test_org_switch_server_side(client: TestClient) -> None:
    body = login(client, "multi@example.com").json()
    access = body["access_token"]
    # 多组织无活动组织 -> business 403
    assert client.get("/api/v1/whoami", headers=bearer(access)).status_code == 403
    r = client.post("/api/v1/identity/orgs/beta/switch", headers=bearer(access))
    assert r.status_code == 200, r.text
    new_access = r.json()["access_token"]
    r = client.get("/api/v1/whoami", headers=bearer(new_access))
    assert r.status_code == 200, r.text
    assert r.json()["organization_id"] == ORG_B


# --------------------------------------------------------------------------- #
# 角色权限 / 跨租户 / 未认证
# --------------------------------------------------------------------------- #
def test_admin_cannot_invite_owner(client: TestClient) -> None:
    admin_access = access_of(client, "admin@example.com")
    r = client.post(
        "/api/v1/orgs/acme/invites",
        json={"email": "x@example.com", "role": "owner"},
        headers=bearer(admin_access),
    )
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "role_not_allowed"


def test_viewer_cannot_manage_members(client: TestClient, env_engine) -> None:
    # 让 admin 变 viewer 不合适（admin 不能改自己）；改为新建 viewer 成员并尝试管理
    owner_access = access_of(client, "owner@example.com")
    invite_token = _create_invite(client, owner_access, "viewer@example.com", "viewer")
    client.post(
        "/api/v1/auth/register",
        json={"email": "viewer@example.com", "password": "ViewerPass1!", "invite_token": invite_token},
    )
    viewer_access = login(client, "viewer@example.com", "ViewerPass1!").json()["access_token"]
    r = client.post(
        "/api/v1/orgs/acme/invites",
        json={"email": "y@example.com", "role": "viewer"},
        headers=bearer(viewer_access),
    )
    assert r.status_code == 403, r.text


def test_cross_tenant_access_denied(client: TestClient) -> None:
    other_access = access_of(client, "other@example.com")  # org B owner
    assert client.get("/api/v1/orgs/acme", headers=bearer(other_access)).status_code == 403
    assert client.get("/api/v1/orgs/acme/members", headers=bearer(other_access)).status_code == 403


def test_unauthenticated_401(client: TestClient) -> None:
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/orgs", json={"name": "X"}).status_code == 401
    assert client.get("/api/v1/orgs").status_code == 401


def test_member_disable_then_denied(client: TestClient) -> None:
    owner_access = access_of(client, "owner@example.com")
    # admin 是 member id 2 / mem_admin；owner 禁用 admin
    r = client.patch(
        "/api/v1/orgs/acme/members/mem_admin",
        json={"status": "disabled"},
        headers=bearer(owner_access),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "disabled"
    # 被禁用成员登录后访问业务被拒
    admin_access = login(client, "admin@example.com").json()["access_token"]
    assert client.get("/api/v1/whoami", headers=bearer(admin_access)).status_code == 403


# --------------------------------------------------------------------------- #
# 设备轮换后在途 JWT 即时失效（dev_ver）
# --------------------------------------------------------------------------- #
def test_device_rotation_invalidates_inflight_jwt(client: TestClient) -> None:
    access = access_of(client, "owner@example.com")
    # E1 生成配对码
    r = client.post("/api/v1/identity/devices/pairing-codes", json={}, headers=bearer(access))
    assert r.status_code == 201, r.text
    code = r.json()["pairing_code"]
    # E2 配对
    r = client.post(
        "/api/v1/identity/devices/pair",
        json={"pairing_code": code, "device_name": "Dev", "platform": "dsh"},
    )
    assert r.status_code == 201, r.text
    secret = r.json()["device_credential"]
    device_ref = r.json()["device_ref"]
    # E3 换用户 JWT（含 dev_ver）
    r = client.post("/api/v1/identity/mcp/token", headers={"Authorization": f"Device {secret}"})
    assert r.status_code == 200, r.text
    mcp_token = r.json()["access_token"]
    claims = decode_hs256(mcp_token, TEST_SECRET)
    assert claims.get("dev_ver") == 1
    # 轮换前可访问
    assert client.get("/api/v1/whoami", headers=bearer(mcp_token)).status_code == 200
    # 轮换设备凭证
    r = client.post(f"/api/v1/identity/devices/{device_ref}/rotate", headers=bearer(access))
    assert r.status_code == 200, r.text
    assert r.json()["credential_version"] == 2
    # 轮换后：在途 JWT 立即失效（dev_ver 1 != 2）
    r = client.get("/api/v1/whoami", headers=bearer(mcp_token))
    assert r.status_code == 401, r.text
    assert r.json()["code"] == "device_revoked"


# --------------------------------------------------------------------------- #
# 迁移 0010 可升级 / 降级
# --------------------------------------------------------------------------- #
def test_migration_0010_upgrade_downgrade(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    from alembic import command
    from alembic.config import Config

    db_path = tmp_path / "mig.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "unit-test-encryption-passphrase")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "unit-test-license-pepper")
    monkeypatch.setenv("PAIRING_CODE_PEPPER", "unit-test-pairing-code-pepper")
    monkeypatch.setenv("DEVICE_CREDENTIAL_PEPPER", "unit-test-device-credential-pepper")
    get_settings.cache_clear()

    backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config()
    cfg.set_main_option("script_location", os.path.join(backend_root, "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    def _tables() -> set[str]:
        con = sqlite3.connect(str(db_path))
        try:
            return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        finally:
            con.close()

    def _cols(table: str) -> set[str]:
        con = sqlite3.connect(str(db_path))
        try:
            return {r[1] for r in con.execute(f"pragma table_info({table})")}
        finally:
            con.close()

    command.upgrade(cfg, "head")
    names_up = _tables()
    assert {"membership_invites", "auth_refresh_tokens", "password_reset_tokens"}.issubset(names_up)
    user_cols = _cols("users")
    assert {"failed_login_count", "locked_until", "password_changed_at", "auth_epoch"}.issubset(user_cols)
    assert "member_ref" in _cols("organization_members")

    command.downgrade(cfg, "0009_identity_devices")
    names_down = _tables()
    assert "membership_invites" not in names_down
    assert "auth_refresh_tokens" not in names_down
    assert "password_reset_tokens" not in names_down
    assert "auth_epoch" not in _cols("users")
    assert "member_ref" not in _cols("organization_members")
    get_settings.cache_clear()
