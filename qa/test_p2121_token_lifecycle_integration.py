"""P2.12.1 TASK-03/09/10 · OAuth/Token 生命周期【INTEGRATION 层】（QA-OWNED）。

端到端集成（FastAPI TestClient + 内存 SQLite + Mock/Fake 组件；**无真实网络/Redis/MySQL**），
覆盖任务书要求全链路：

    发起(authorize→state) → 回调(callback) → code exchange → 加密保存 → 店铺关联
    → 业务请求(products 只读) → 过期 → 自动刷新 → 恢复

以及负向矩阵（每一项均独立断言）：

- 正常全链路（真实适配器接线 is_mock=False，加密落库，响应无明文，业务读 200）
- 拒绝(用户取消) / code 失效 / exchange 失败
- state 重放 / code 重放 / state 过期 / state 会话不符 / state 跨租户 / redirect 不符
- access 过期 → 自动刷新 → 恢复（业务路径） / refresh 失效 invalid_grant → 401 + 店铺 EXPIRED
- 轮换(rotated_at CAS 不覆盖新版本) / 多 Worker 并发(等待重读 refreshed_by_other + 线程压测)
- 撤销(revoke) / 解绑(unbind) / 成员禁用 / 跨租户 / 刷新中崩溃(异常释锁 + 锁卡死有界超时)

**分层声明（绝不把 Mock 当 REAL）**：真实 Shopee token/get、真实 OAuth 刷新、真实 Redis 锁、
真实 MySQL 并发 = NOT VERIFIED（无凭证/无基础设施；本文件全部为受控 Fake/Mock 编排验证，
真实平台验证用例见 ``test_p2121_token_lifecycle_real_platform.py``，默认 SKIP）。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import BigInteger, create_engine, event, select, text, update
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, StaticPool

import app.models  # noqa: F401 - 注册全部模型元数据
import app.api.oauth as oauth_module
from app.adapters.platforms.shopee.mock import MockShopeeClient
from app.api.biz_deps import get_shopee_client
from app.core import crypto
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    OrganizationStatus,
    Platform,
    StoreStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.jwt import encode_hs256
from app.security.tenant import TenantContext
from app.services.platform_credential_service import (
    CredentialUnusableError,
    PlatformCredentialService,
)
from app.services.shopee_biz_access import (
    BizCredentialUnavailable,
    resolve_biz_access,
)
from app.services.token_refresh_service import (
    InMemoryLockManager,
    InMemoryRefreshStateStore,
    RefreshResult,
    TokenRefreshService,
)
from crossborder_oauth.errors import TokenExchangeError

TEST_SECRET = "p2121-lifecycle-int-jwt"
REDIRECT = "https://app.example.com/oauth/callback"
REDIRECT2 = "https://app.example.com/oauth/callback2"
ORG_A, ORG_B = 1, 2
USER_A, USER_B = 7, 8


@compiles(BigInteger, "sqlite")
def _bigint_as_integer(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "INTEGER"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", crypto.generate_encryption_key())
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2121-lifecycle-pepper")
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "123456")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P2121_LIFECYCLE_NOT_REAL")
    monkeypatch.setenv("PLATFORM_OAUTH_REDIRECT_URI", REDIRECT)
    monkeypatch.setenv("PLATFORM_OAUTH_ALLOWED_REDIRECT_URIS", f"{REDIRECT},{REDIRECT2}")
    monkeypatch.setenv("PLATFORM_OAUTH_REQUIRE_HTTPS", "true")
    monkeypatch.setenv("PLATFORM_OAUTH_CODE_STORE_BACKEND", "memory")
    monkeypatch.delenv("TOKEN_REFRESH_ENABLED", raising=False)
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add_all(
            [
                Organization(id=ORG_A, name="Org A", slug="org-a", status=OrganizationStatus.ACTIVE),
                Organization(id=ORG_B, name="Org B", slug="org-b", status=OrganizationStatus.ACTIVE),
                User(id=USER_A, email="ua@example.com"),
                User(id=USER_B, email="ub@example.com"),
                OrganizationMember(id=1, organization_id=ORG_A, user_id=USER_A,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                OrganizationMember(id=2, organization_id=ORG_B, user_id=USER_B,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
                # 允许 USER_B 也在 ORG_A（用于「同 org 跨 user」state 会话不符测试）
                OrganizationMember(id=3, organization_id=ORG_A, user_id=USER_B,
                                   role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            ]
        )
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


@pytest.fixture()
def shopee_client():
    return MockShopeeClient()


@pytest.fixture()
def client(engine, shopee_client):
    from fastapi.testclient import TestClient

    def _override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_shopee_client] = lambda: shopee_client
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------
def _token(org: int = ORG_A, user: int = USER_A, role: str = "admin", exp_delta: int = 600) -> str:
    now = int(time.time())
    return encode_hs256(
        {"sub": str(user), "org": org, "role": role, "iat": now, "exp": now + exp_delta},
        TEST_SECRET,
    )


def _auth(org: int = ORG_A, user: int = USER_A) -> dict:
    return {"Authorization": f"Bearer {_token(org, user)}"}


def _code(name: str = "c") -> str:
    return f"{name}-{uuid.uuid4().hex}"


def _authorize(client, headers, redirect: str = REDIRECT) -> str:
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": redirect}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["state"]


class FakeRealExchanger:
    """受控「真实」兑换器（is_mock=False，无网络）。"""

    is_mock = False

    def __init__(self, *, pair=None, error=None):
        # 默认不携带权威 shop_id（交由 callback 传入的 shop_id 决定绑定；避免误触一致性校验）
        self.pair = pair or SimpleNamespace(
            access_token="REAL_ACCESS_1", refresh_token="REAL_REFRESH_1",
            access_expires_in=14400, refresh_expires_in=2592000,
            external_account_id="770001", shop_id=None,
        )
        self.error = error
        self.calls: list[dict] = []

    def exchange_code(self, code, redirect_uri, code_verifier=None, *, shop_id=None, main_account_id=None):
        self.calls.append({"code": code, "shop_id": shop_id, "main_account_id": main_account_id})
        if self.error is not None:
            raise self.error
        return self.pair


def _onboard(client, monkeypatch, engine, shop_id, org: int = ORG_A, user: int = USER_A,
             access="REAL_ACCESS_1", refresh="REAL_REFRESH_1"):
    """完整发起→回调→加密落库→店铺关联；返回 (store_id, exchanger)。"""
    pair = SimpleNamespace(
        access_token=access, refresh_token=refresh, access_expires_in=14400,
        refresh_expires_in=2592000, external_account_id=str(shop_id), shop_id=str(shop_id),
    )
    fake = FakeRealExchanger(pair=pair)
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: fake)
    state = _authorize(client, _auth(org, user))
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("ok"), "state": state, "shop_id": str(shop_id)},
        headers=_auth(org, user),
    )
    assert r.status_code == 200, r.text
    return r.json()["store_id"], fake


def _set_scopes(engine, shop_id, scopes="product,order,inventory", org: int = ORG_A):
    with Session(engine) as s:
        acct = s.execute(
            select(PlatformAccount).where(
                PlatformAccount.organization_id == org,
                PlatformAccount.external_account_id == str(shop_id),
            )
        ).scalar_one()
        for c in s.execute(
            select(PlatformCredential).where(PlatformCredential.platform_account_id == acct.id)
        ).scalars().all():
            c.scopes = scopes
        s.commit()


def _cred_id(engine, shop_id, ctype: CredentialType, org: int = ORG_A) -> int:
    with Session(engine) as s:
        acct = s.execute(
            select(PlatformAccount).where(
                PlatformAccount.organization_id == org,
                PlatformAccount.external_account_id == str(shop_id),
            )
        ).scalar_one()
        return s.execute(
            select(PlatformCredential.id).where(
                PlatformCredential.platform_account_id == acct.id,
                PlatformCredential.credential_type == ctype,
            )
        ).scalar_one()


class FakeRefresher:
    def __init__(self, result: RefreshResult):
        self.result = result
        self.calls = 0

    def refresh(self, refresh_token: str) -> RefreshResult:
        self.calls += 1
        return self.result


def _svc(session: Session, refresher, *, lock=None, state=None) -> TokenRefreshService:
    return TokenRefreshService(
        session, refresher=refresher,
        lock=lock or InMemoryLockManager(),
        state_store=state or InMemoryRefreshStateStore(),
    )


def _ctx(org: int = ORG_A, user: int = USER_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=user, role="admin")


# ===========================================================================
# 1) 正常全链路：发起→回调→加密保存→店铺关联→业务请求
# ===========================================================================
def test_full_chain_happy_path_encrypted_store_binding_and_business_read(
    client, engine, shopee_client, monkeypatch
):
    store_id, fake = _onboard(client, monkeypatch, engine, "770001",
                              access="REAL_ACCESS_1", refresh="REAL_REFRESH_1")
    # 真实适配器接线：参数透传 shop_id，且非 Mock
    assert fake.calls and fake.calls[0]["shop_id"] == "770001"

    # 加密落库 + 店铺/账号关联
    with Session(engine) as s:
        store = s.execute(select(Store).where(Store.external_store_id == "770001")).scalar_one()
        assert store.organization_id == ORG_A
        assert store.status.value == StoreStatus.AUTHORIZED.value
        acct = s.execute(
            select(PlatformAccount).where(PlatformAccount.external_account_id == "770001")
        ).scalar_one()
        assert acct.store_id == store.id
        creds = s.execute(
            select(PlatformCredential).where(PlatformCredential.platform_account_id == acct.id)
        ).scalars().all()
        assert len(creds) >= 2
        for c in creds:
            raw = s.execute(
                text("SELECT secret_value FROM platform_credentials WHERE id=:i"), {"i": c.id}
            ).scalar_one()
            assert "REAL_ACCESS_1" not in str(raw) and "REAL_REFRESH_1" not in str(raw)  # 库内密文
            assert c.secret_value.startswith(("REAL_ACCESS", "REAL_REFRESH"))  # ORM 内部明文

    # 业务请求（只读）——需能力快照，注入 scopes（能力快照来源真实 Shopee = NOT VERIFIED）
    _set_scopes(engine, "770001")
    r = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert "items" in body and "page" in body
    assert any(c["api_path"] == "/api/v2/product/get_item_list" for c in shopee_client.calls)
    # 响应无 token 明文
    assert "REAL_ACCESS_1" not in r.text and "REAL_REFRESH_1" not in r.text


def test_business_read_fail_closed_when_capability_snapshot_empty(
    client, engine, shopee_client, monkeypatch
):
    """店铺能力快照为空（未授权 scope）-> 只读能力 fail-closed（403 capability_not_supported）。"""
    store_id, _ = _onboard(client, monkeypatch, engine, "770002")
    # 不注入 scopes -> 快照为空 -> 能力集为空
    r = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth())
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "capability_not_supported"


# ===========================================================================
# 2) 拒绝(用户取消) / code 失效 / exchange 失败
# ===========================================================================
def test_user_denied_callback_cannot_create_store(client, engine):
    """用户拒绝授权：Shopee 回调不带 code -> 校验失败(422)，且**绝不**创建店铺/凭证。

    P3 观察：当前拒绝回调返回通用 422（未映射为清晰的 400 authorization_denied），
    但安全属性成立（拒绝无法绑定店铺/落库 token）。
    """
    state = _authorize(client, _auth())
    r = client.get(
        "/api/v1/oauth/callback",
        params={"state": state, "error": "access_denied"},
        headers=_auth(),
    )
    assert r.status_code == 422, r.text
    with Session(engine) as s:
        assert s.execute(select(Store)).scalars().all() == []  # 未建店
        assert s.execute(select(PlatformCredential)).scalars().all() == []  # 未落 token


def test_code_invalid_exchange_failure_no_leak(client, engine, monkeypatch):
    fake = FakeRealExchanger(error=TokenExchangeError("boom-secret-should-not-leak"))
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: fake)
    state = _authorize(client, _auth())
    r = client.get(
        "/api/v1/oauth/callback",
        params={"code": _code("bad"), "state": state, "shop_id": "781001"},
        headers=_auth(),
    )
    assert r.status_code == 502 and r.json()["code"] == "exchange_failed"
    assert "boom-secret-should-not-leak" not in r.text
    assert "ACCESS" not in r.text and "REFRESH" not in r.text
    with Session(engine) as s:
        assert s.execute(select(Store).where(Store.external_store_id == "781001")).scalar_one_or_none() is None


# ===========================================================================
# 3) state / code 重放、过期、会话不符、跨租户、redirect 不符
# ===========================================================================
def test_state_replay_409_and_code_replay_409(client, monkeypatch):
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: FakeRealExchanger())

    # state 重放
    state = _authorize(client, _auth())
    r1 = client.get("/api/v1/oauth/callback",
                    params={"code": _code("s1"), "state": state, "shop_id": "782001"}, headers=_auth())
    assert r1.status_code == 200, r1.text
    r2 = client.get("/api/v1/oauth/callback",
                    params={"code": _code("s2"), "state": state, "shop_id": "782001"}, headers=_auth())
    assert r2.status_code == 409 and r2.json()["code"] == "state_replayed"

    # code 重放（不同 state，同 code）
    code = _code("samecode")
    s1 = _authorize(client, _auth())
    assert client.get("/api/v1/oauth/callback",
                      params={"code": code, "state": s1, "shop_id": "782002"},
                      headers=_auth()).status_code == 200
    s2 = _authorize(client, _auth())
    r3 = client.get("/api/v1/oauth/callback",
                    params={"code": code, "state": s2, "shop_id": "782002"}, headers=_auth())
    assert r3.status_code == 409 and r3.json()["code"] == "code_replayed"


def test_state_expired_400(client, engine, monkeypatch):
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: FakeRealExchanger())
    state = _authorize(client, _auth())
    with Session(engine) as s:
        from app.models.oauth import OAuthState

        s.execute(update(OAuthState).values(expires_at=datetime.utcnow() - timedelta(seconds=5)))
        s.commit()
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("exp"), "state": state, "shop_id": "783001"}, headers=_auth())
    assert r.status_code == 400 and r.json()["code"] == "state_expired"


def test_state_session_mismatch_cross_user_and_cross_tenant_400(client, monkeypatch):
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: FakeRealExchanger())

    # 同 org 跨 user：state 绑定 user，另一个 user 无法消费
    state = _authorize(client, _auth(ORG_A, USER_A))
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("xu"), "state": state, "shop_id": "784001"},
                   headers=_auth(ORG_A, USER_B))
    assert r.status_code == 400 and r.json()["code"] == "invalid_state"

    # 跨租户：org B 用户消费 org A state
    state2 = _authorize(client, _auth(ORG_A, USER_A))
    r2 = client.get("/api/v1/oauth/callback",
                    params={"code": _code("xt"), "state": state2, "shop_id": "784002"},
                    headers=_auth(ORG_B, USER_B))
    assert r2.status_code == 400 and r2.json()["code"] == "invalid_state"


def test_state_redirect_mismatch_400(client, monkeypatch):
    monkeypatch.setattr(oauth_module, "_build_exchanger", lambda: FakeRealExchanger())
    state = _authorize(client, _auth(), redirect=REDIRECT)
    # 回调携带另一个（白名单内但与绑定不一致）的 redirect -> 拒绝
    r = client.get("/api/v1/oauth/callback",
                   params={"code": _code("rd"), "state": state, "shop_id": "785001",
                           "redirect_uri": REDIRECT2},
                   headers=_auth())
    assert r.status_code == 400 and r.json()["code"] == "invalid_redirect_uri"


# ===========================================================================
# 4) 过期 → 自动刷新 → 恢复（业务路径）；refresh 失效 → 401 + 店铺 EXPIRED
# ===========================================================================
def test_access_token_near_expiry_auto_refresh_then_business_read_recovers(
    client, engine, shopee_client, monkeypatch
):
    store_id, _ = _onboard(client, monkeypatch, engine, "786001")
    _set_scopes(engine, "786001")
    rid = _cred_id(engine, "786001", CredentialType.ACCESS_TOKEN)
    # 置为临近过期（进入 skew 窗口）
    with Session(engine) as s:
        cred = s.get(PlatformCredential, rid)
        cred.expires_at = datetime.utcnow() + timedelta(seconds=30)
        s.commit()

    refresher = FakeRefresher(RefreshResult(ok=True, access_token="REFRESHED_ACCESS_1",
                                            refresh_token="REFRESHED_REFRESH_1",
                                            access_expires_in=14400, refresh_expires_in=2592000))
    with Session(engine) as s:
        svc = _svc(s, refresher)
        access = resolve_biz_access(
            s, _ctx(), store_id, client=shopee_client,
            refresh_service=svc, refresh_skew_seconds=300,
        )
        s.commit()
        assert access.adapter.token_manager is not None
        assert refresher.calls >= 1, "临近过期应经 ServiceTokenRefresher 主动刷新"
        # 新 token 已原子落库
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(
            access.account.id, CredentialType.ACCESS_TOKEN) == "REFRESHED_ACCESS_1"

    # 刷新后业务读仍 200（满血恢复）
    r = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth())
    assert r.status_code == 200, r.text


def test_refresh_invalid_grant_marks_credential_and_store_expired_409(
    client, engine, shopee_client, monkeypatch
):
    store_id, _ = _onboard(client, monkeypatch, engine, "786002")
    _set_scopes(engine, "786002")
    rid = _cred_id(engine, "786002", CredentialType.ACCESS_TOKEN)
    with Session(engine) as s:
        cred = s.get(PlatformCredential, rid)
        cred.expires_at = datetime.utcnow() - timedelta(seconds=1)  # 已过期
        s.commit()

    with Session(engine) as s:
        svc = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="invalid_grant")))
        with pytest.raises(BizCredentialUnavailable):
            resolve_biz_access(s, _ctx(), store_id, client=shopee_client,
                               refresh_service=svc, refresh_skew_seconds=300)
        s.commit()
        # 授权失效：凭证 EXPIRED + 店铺 EXPIRED（需重授权）
        assert s.get(PlatformCredential, rid).status.value == "expired"
        assert s.get(Store, store_id).status == StoreStatus.EXPIRED

    # 业务读 fail-closed（店铺已 EXPIRED、需重授权 -> 409 store_not_authorized，默认不伪造刷新成功）
    r = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth())
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "store_not_authorized"


# ===========================================================================
# 5) 轮换（rotated_at CAS 不覆盖新版本）
# ===========================================================================
def test_rotation_cas_stale_observed_cannot_overwrite_newer(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "787001")
    rid = _cred_id(engine, "787001", CredentialType.ACCESS_TOKEN)
    with Session(engine) as s:
        cred = s.get(PlatformCredential, rid)
        observed = cred.rotated_at
        # 模拟并发：另一 worker 已写入新版本（rotated_at 前移）
        cred.rotated_at = (observed or datetime.utcnow()) + timedelta(seconds=9)
        s.commit()

        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="SHOULD-NOT-WIN")))
        applied = svc.apply_refresh_result(rid, observed, access_token="SHOULD-NOT-WIN",
                                           access_expires_in=3600)
        s.commit()
        assert applied is False  # 旧观察值不覆盖新版本
        # 用最新 rotated_at 才能更新
        s.expire_all()
        current = s.get(PlatformCredential, rid).rotated_at
        assert svc.apply_refresh_result(rid, current, access_token="NEW-WIN", access_expires_in=3600) is True
        s.commit()


# ===========================================================================
# 6) 多 Worker 并发（确定性交错：等待重读 refreshed_by_other；有界超时 skipped_locked）
# ===========================================================================
def test_multiworker_wait_reread_detects_other_refresh(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "788001")
    rid = _cred_id(engine, "788001", CredentialType.ACCESS_TOKEN)
    with Session(engine) as s:
        lock = InMemoryLockManager()
        key = f"lock:token_refresh:{rid}"
        assert lock.acquire(key, 60) is not None  # 模拟他 worker 持锁
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="X")), lock=lock)
        done = {"v": False}

        def fake_sleep(_seconds):
            if not done["v"]:
                # 持锁方在等待期间完成刷新并提交（rotated_at 前移）
                row = s.get(PlatformCredential, rid)
                row.rotated_at = datetime.utcnow() + timedelta(seconds=5)
                s.flush()
                done["v"] = True

        res = svc.refresh_credential(rid, wait_seconds=1.0, poll_interval=0.0, sleep=fake_sleep)
        assert res["status"] == "refreshed_by_other" and res["needs_reauth"] is False


def test_multiworker_lock_stuck_bounded_skipped_locked(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "788002")
    rid = _cred_id(engine, "788002", CredentialType.ACCESS_TOKEN)
    with Session(engine) as s:
        lock = InMemoryLockManager()
        assert lock.acquire(f"lock:token_refresh:{rid}", 60) is not None  # 持锁方永不释放（卡死）
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="X")), lock=lock)
        t = {"v": 0.0}

        def clock():
            t["v"] += 0.02
            return t["v"]

        res = svc.refresh_credential(rid, wait_seconds=0.05, poll_interval=0.0,
                                     clock=clock, sleep=lambda _s: None)
        assert res["status"] == "skipped_locked"  # 有界返回，不无限等待


class _ThreadSafeLock:
    """线程安全 TTL 锁（模拟 Redis SET NX EX）。"""

    def __init__(self) -> None:
        self._d: dict[str, tuple[str, float]] = {}
        self._m = threading.Lock()
        self._seq = 0

    def acquire(self, key, ttl_seconds):  # noqa: ANN001
        with self._m:
            if key in self._d:
                return None
            self._seq += 1
            tok = f"t{self._seq}"
            self._d[key] = (tok, time.monotonic() + float(ttl_seconds))
            return tok

    def release(self, key, token):  # noqa: ANN001
        with self._m:
            held = self._d.get(key)
            if held is not None and held[0] == token:
                self._d.pop(key, None)


def test_multiworker_threads_no_corruption(tmp_path):
    """多线程 Worker 压测（真实并发线程）：无崩溃/死锁，最终状态一致且为某次刷新的有效 token。

    说明：真实 Redis + 真实 MySQL 并发 = NOT VERIFIED（此处 SQLite 文件 + 进程内锁）。
    """
    db_path = tmp_path / "conc.db"
    eng = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(eng, "connect")
    def _set_pragma(dbapi_conn, _rec):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    Base.metadata.create_all(eng)
    now = datetime.utcnow()
    with Session(eng) as s:
        s.add_all([
            Organization(id=10, name="O", slug="o"),
            User(id=70, email="u@x.com"),
            OrganizationMember(id=10, organization_id=10, user_id=70,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            Store(id=500, organization_id=10, platform=Platform.SHOPEE, name="S",
                  external_store_id="500", region="TW", status=StoreStatus.AUTHORIZED),
            PlatformAccount(id=50, organization_id=10, store_id=500, platform=Platform.SHOPEE,
                            account_type=AccountType.SHOP, external_account_id="500",
                            status=AccountStatus.CONNECTED),
            PlatformCredential(id=5000, organization_id=10, platform_account_id=50,
                               credential_type=CredentialType.ACCESS_TOKEN,
                               secret_value="OLD_ACCESS", encryption_key_version=1,
                               expires_at=now + timedelta(seconds=30), rotated_at=now,
                               status=AccountStatus.CONNECTED, scopes="product"),
            PlatformCredential(id=5001, organization_id=10, platform_account_id=50,
                               credential_type=CredentialType.REFRESH_TOKEN,
                               secret_value="OLD_REFRESH", encryption_key_version=1,
                               expires_at=now + timedelta(days=20), rotated_at=now,
                               status=AccountStatus.CONNECTED),
        ])
        s.commit()

    lock = _ThreadSafeLock()
    state = InMemoryRefreshStateStore()
    produced: list[str] = []
    produced_lock = threading.Lock()

    class SlowRefresher:
        def refresh(self, refresh_token):  # noqa: ANN001
            time.sleep(0.15)  # 放大持锁窗口，制造真实并发竞争
            tok = f"REFRESHED_{uuid.uuid4().hex[:8]}"
            with produced_lock:
                produced.append(tok)
            return RefreshResult(ok=True, access_token=tok, access_expires_in=14400)

    results: list[dict] = []
    results_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def worker():
        sess = Session(eng)
        try:
            svc = TokenRefreshService(sess, refresher=SlowRefresher(),
                                      lock=lock, state_store=state)
            barrier.wait()
            r = svc.refresh_credential(5000, wait_seconds=5.0)
            sess.commit()
            with results_lock:
                results.append(r)
        except Exception as exc:  # noqa: BLE001
            with results_lock:
                results.append({"status": "exception", "error": type(exc).__name__})
        finally:
            sess.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "worker 线程不应挂起（无死锁）"

    # 无崩溃/无异常泄露
    assert all(r.get("status") != "exception" for r in results), results
    statuses = {r.get("status") for r in results}
    assert statuses <= {"success", "refreshed_by_other", "skipped_locked", "skipped_stale"}, statuses
    assert "success" in statuses, f"应至少有一个刷新成功: {statuses}"

    # 最终状态一致：最终 token 为某次真实刷新产生的有效 token（不是旧值）
    with Session(eng) as s:
        final = PlatformCredentialService(s, _ctx(10, 70)).get_plaintext_internal(
            50, CredentialType.ACCESS_TOKEN)
    assert final != "OLD_ACCESS"
    assert final in produced, (final, produced)
    # 审计不含明文 token
    with Session(eng) as s:
        blob = json.dumps([a.detail for a in s.execute(select(AuditLog)).scalars()], ensure_ascii=False)
    assert "OLD_ACCESS" not in blob and all(tok not in blob for tok in produced)
    eng.dispose()


# ===========================================================================
# 7) 刷新中崩溃：异常释放锁（不永久卡死）；后续可恢复
# ===========================================================================
def test_crash_during_refresh_releases_lock_and_recovers(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "789001")
    rid = _cred_id(engine, "789001", CredentialType.ACCESS_TOKEN)

    class _FlakyRefresher:
        def __init__(self):
            self.calls = 0

        def refresh(self, refresh_token):  # noqa: ANN001
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("simulated worker crash mid-refresh")
            return RefreshResult(ok=True, access_token="RECOVERED_ACCESS",
                                 access_expires_in=14400)

    flaky = _FlakyRefresher()
    with Session(engine) as s:
        acct_id = s.execute(
            select(PlatformAccount.id).where(PlatformAccount.external_account_id == "789001")
        ).scalar_one()
        lock = InMemoryLockManager()
        svc = _svc(s, flaky, lock=lock)
        # 第一次：刷新器崩溃 -> 异常向上传播，但 finally 应释放锁
        with pytest.raises(RuntimeError):
            svc.refresh_credential(rid)
        # 锁已释放：新一次可重新获取并成功（未永久卡死）
        res = svc.refresh_credential(rid)
        s.commit()
        assert res["status"] == "success"
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(
            acct_id, CredentialType.ACCESS_TOKEN) == "RECOVERED_ACCESS"


# ===========================================================================
# 8) 撤销(revoke) / 解绑(unbind) / 成员禁用 / 跨租户
# ===========================================================================
def test_revoked_credential_unusable_and_business_read_401(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "790001")
    _set_scopes(engine, "790001")
    with Session(engine) as s:
        acct = s.execute(
            select(PlatformAccount).where(PlatformAccount.external_account_id == "790001")
        ).scalar_one()
        svc = PlatformCredentialService(s, _ctx())
        n = svc.revoke_account_credentials(acct.id, purge_secret=True)
        s.commit()
        assert n >= 2
        with pytest.raises(CredentialUnusableError):
            svc.get_plaintext_internal(acct.id, CredentialType.ACCESS_TOKEN)
    r = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth())
    assert r.status_code == 401 and r.json()["code"] == "credential_unavailable"


def test_unbind_store_unauthorized_and_business_409(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "791001")
    _set_scopes(engine, "791001")
    r = client.post(f"/api/v1/stores/{store_id}/unbind", headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unauthorized"
    assert body["credentials_revoked"] >= 2
    assert body["platform_revoke"] == "NOT_VERIFIED"  # 官方 revoke 未确认，不声称
    # 解绑后业务读 -> 409 store_not_authorized
    r2 = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth())
    assert r2.status_code == 409 and r2.json()["code"] == "store_not_authorized"
    with Session(engine) as s:
        assert s.get(Store, store_id).status == StoreStatus.UNAUTHORIZED


def test_member_disabled_immediately_forbidden(client, engine):
    # 禁用 USER_A 在 ORG_A 的成员关系 -> 即时 403（SEC-1 每请求实时校验）
    with Session(engine) as s:
        m = s.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == ORG_A,
                OrganizationMember.user_id == USER_A,
            )
        ).scalar_one()
        m.status = MemberStatus.DISABLED
        s.commit()
    r = client.get("/api/v1/oauth/authorize", params={"redirect_uri": REDIRECT}, headers=_auth(ORG_A, USER_A))
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "forbidden"


def test_cross_tenant_store_access_403(client, engine, monkeypatch):
    store_id, _ = _onboard(client, monkeypatch, engine, "792001", org=ORG_A, user=USER_A)
    _set_scopes(engine, "792001", org=ORG_A)
    # Org B 用户访问 Org A 的 store -> 跨租户 403
    r = client.get(f"/api/v1/stores/{store_id}/products", headers=_auth(ORG_B, USER_B))
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "forbidden"
