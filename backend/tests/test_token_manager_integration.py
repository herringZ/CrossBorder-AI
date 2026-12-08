"""P2.12.1 D-08 · TokenManager 全链路接入 + 并发刷新 测试（合成数据）。

覆盖任务书测试矩阵（真实 Shopee / 真实 Redis / 真实 MySQL 并发 = NOT VERIFIED）：
1. 未过期：``ensure_usable`` 不触发刷新。
2. 临近过期：``needs_refresh`` 为真 -> **主动刷新**；主动刷新失败不阻断仍有效的读取。
3. 401 刷新 + 重试：Adapter ``_call`` 捕获 ``AuthenticationError`` -> 刷新 -> 重签 -> **仅幂等请求重试一次**。
4. 失败 fail-closed：刷新失败 -> 抛 ``AuthenticationError``，不无限重试。
5. 并发：同 Shop 多 worker，持锁方刷新后，等待方**重读**发现已刷新 -> ``refreshed_by_other``（不重复刷新）。
6. 锁超时：持锁方迟迟不完成 -> 等待方超时 ``skipped_locked``（有界，不无限等）。
7. 锁过期/崩溃可恢复：TTL 到期后新 worker 可重新拿锁（安全释放：token 不匹配不误释放）。
8. 轮换（并发不覆盖）：``rotated_at`` CAS —— 旧观察值不覆盖他人新写入（``skipped_stale``）。
9. 撤销重授权：``invalid_grant`` -> 凭证 + 店铺 EXPIRED + ``needs_reauth=True``（fail-closed）。
10. 多组织隔离：跨租户 store -> 404（``resolve_biz_access`` fail-closed）；不同租户凭证刷新互不影响。
11. 统一接入：``resolve_biz_access`` 注入**同一** TokenManager（临近过期经 ``ServiceTokenRefresher`` 主动刷新）。

**不伪造**：真实 OAuth 刷新未接入（D-06）时默认 ``UnconfiguredRefresher`` 返回失败；本测试用
``FakeRefresher`` 仅验证编排逻辑，绝不声称真实平台已刷新。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.adapters.platforms.shopee.adapters.base import BaseShopeeAdapter
from app.adapters.platforms.shopee.auth import StoreToken, ToolCredential
from app.adapters.platforms.shopee.client import RawResponse
from app.adapters.platforms.shopee.dto.common import ProductListQuery
from app.adapters.platforms.shopee.exceptions import (
    AuthenticationError,
    PermissionDeniedError,
)
from app.adapters.platforms.shopee.models import (
    AccessTokenRef,
    Capability,
    ShopAuthorizationContext,
    ShopIdentity,
    ShopType as AdapterShopType,
)
from app.adapters.platforms.shopee.token_manager import RefreshOutcome, TokenManager
from app.core.config import get_settings
from app.db.base import Base
from app.models.audit import AuditLog
from app.models.enums import (
    AccountStatus,
    AccountType,
    CredentialType,
    MemberRole,
    MemberStatus,
    Platform,
    ShopType as ModelShopType,
    StoreStatus,
)
from app.models.organization import Organization, OrganizationMember
from app.models.platform import PlatformAccount, PlatformCredential
from app.models.store import Store
from app.models.user import User
from app.security.tenant import TenantAccessError, TenantContext
from app.services.platform_credential_service import PlatformCredentialService
from app.services.shopee_biz_access import (
    BizCredentialUnavailable,
    BizStoreNotFound,
    resolve_biz_access,
)
from app.services.token_refresh_service import (
    InMemoryLockManager,
    InMemoryRefreshStateStore,
    RefreshResult,
    TokenRefreshService,
)

TEST_SECRET = "p2-12-1-unit-jwt-secret"
ORG_A, ORG_B = 1, 2
USER = 7
STORE_A, STORE_B = 101, 201
ACCT_A, ACCT_B = 1, 2
# 显式主键（SQLite BigInteger 不自增，用 before_flush 赋值）
CRED_A_ACCESS, CRED_A_REFRESH = 9001, 9101
CRED_B_ACCESS, CRED_B_REFRESH = 9002, 9102

_cred_id_seq = {"v": 12000}


@event.listens_for(Session, "before_flush")
def _assign_sqlite_pk(session, flush_context, instances):  # noqa: ANN001
    for obj in session.new:
        if isinstance(obj, PlatformCredential) and getattr(obj, "id", None) is None:
            _cred_id_seq["v"] += 1
            obj.id = _cred_id_seq["v"]


# ---------------------------------------------------------------------------
# Fake 刷新器 / Provider / 锁
# ---------------------------------------------------------------------------
class FakeRefresher:
    """租约内注入的刷新器（真实 OAuth 未接入，仅验证编排；绝不声称真实刷新）。"""

    def __init__(self, result: RefreshResult) -> None:
        self.result = result
        self.calls: list[str] = []

    def refresh(self, refresh_token: str) -> RefreshResult:
        self.calls.append(refresh_token)
        return self.result


class _Provider:
    """Fake CredentialProvider（Adapter / TokenManager 单测用；无 DB）。"""

    def __init__(self, *, valid=True, needs_refresh=False, access_token="PLAIN-TOKEN"):
        self.valid = valid
        self.needs = needs_refresh
        self.access = access_token
        self.refresh_calls = 0

    def validate(self, token_ref):
        return self.valid

    def needs_refresh(self, token_ref, *, skew_seconds=300):
        return self.needs

    def invalidate(self, token_ref):
        self.valid = False

    def refresh(self, token_ref):
        self.refresh_calls += 1
        self.valid = True

    def resolve_access_token(self, token_ref):
        if not self.valid:
            raise AuthenticationError("token invalid")
        return StoreToken(access_token=self.access)

    def app_credentials(self):
        return ToolCredential(partner_id=600001, partner_key="fake-key")


class _OutcomeRefresher:
    """TokenManager.refresher 协议的 Fake（返回给定 RefreshOutcome）。"""

    def __init__(self, *, ok=True, needs_reauth=False):
        self.ok = ok
        self.needs_reauth = needs_reauth
        self.calls = 0

    def refresh(self, token_ref):
        self.calls += 1
        return RefreshOutcome(ok=self.ok, needs_reauth=self.needs_reauth)


class _TtlLock:
    """进程内 TTL 锁：模拟 Redis SET NX EX（到期自动失效、按 token 安全释放）。"""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[str, float]] = {}
        self._now = 0.0
        self._seq = 0

    def _token(self) -> str:
        self._seq += 1
        return f"tok{self._seq}"

    def advance(self, seconds: float) -> None:
        self._now += seconds

    def acquire(self, key: str, ttl_seconds: int) -> str | None:
        held = self._locks.get(key)
        if held is not None and held[1] > self._now:
            return None  # 未过期，他人持有
        token = self._token()
        self._locks[key] = (token, self._now + float(ttl_seconds))
        return token

    def release(self, key: str, token: str) -> None:
        held = self._locks.get(key)
        if held is not None and held[0] == token:
            self._locks.pop(key, None)


# ---------------------------------------------------------------------------
# DB 夹具
# ---------------------------------------------------------------------------
@pytest.fixture()
def engine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "p2-12-1-enc-key")
    monkeypatch.setenv("LICENSE_CODE_PEPPER", "p2-12-1-pepper")
    monkeypatch.setenv("SHOPEE_PARTNER_ID", "600001")
    monkeypatch.setenv("SHOPEE_PARTNER_KEY", "MOCK_PARTNER_KEY_P2121_NOT_REAL")
    get_settings.cache_clear()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    now = datetime.utcnow()
    with Session(eng) as s:
        s.add_all([
            Organization(id=ORG_A, name="Org A", slug="org-a"),
            Organization(id=ORG_B, name="Org B", slug="org-b"),
            User(id=USER, email="u@example.com"),
            OrganizationMember(id=1, organization_id=ORG_A, user_id=USER,
                               role=MemberRole.ADMIN, status=MemberStatus.ACTIVE),
            Store(id=STORE_A, organization_id=ORG_A, platform=Platform.SHOPEE, name="Store A",
                  external_store_id="9001", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ModelShopType.LOCAL, merchant_id="81001"),
            Store(id=STORE_B, organization_id=ORG_B, platform=Platform.SHOPEE, name="Store B",
                  external_store_id="9002", region="TW", status=StoreStatus.AUTHORIZED,
                  shop_type=ModelShopType.LOCAL, merchant_id="81002"),
            PlatformAccount(id=ACCT_A, organization_id=ORG_A, store_id=STORE_A,
                            platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                            external_account_id="9001", status=AccountStatus.CONNECTED),
            PlatformAccount(id=ACCT_B, organization_id=ORG_B, store_id=STORE_B,
                            platform=Platform.SHOPEE, account_type=AccountType.SHOP,
                            external_account_id="9002", status=AccountStatus.CONNECTED),
            PlatformCredential(id=CRED_A_ACCESS, organization_id=ORG_A, platform_account_id=ACCT_A,
                               credential_type=CredentialType.ACCESS_TOKEN,
                               secret_value="ACCESS_A_PLAINTEXT",
                               encryption_key_version=1, expires_at=now + timedelta(hours=1),
                               rotated_at=now, status=AccountStatus.CONNECTED,
                               scopes="product,order,inventory"),
            PlatformCredential(id=CRED_A_REFRESH, organization_id=ORG_A, platform_account_id=ACCT_A,
                               credential_type=CredentialType.REFRESH_TOKEN,
                               secret_value="REFRESH_A_PLAINTEXT",
                               encryption_key_version=1, expires_at=now + timedelta(days=20),
                               rotated_at=now, status=AccountStatus.CONNECTED),
            PlatformCredential(id=CRED_B_ACCESS, organization_id=ORG_B, platform_account_id=ACCT_B,
                               credential_type=CredentialType.ACCESS_TOKEN,
                               secret_value="ACCESS_B_PLAINTEXT",
                               encryption_key_version=1, expires_at=now + timedelta(hours=1),
                               rotated_at=now, status=AccountStatus.CONNECTED,
                               scopes="product,order,inventory"),
            PlatformCredential(id=CRED_B_REFRESH, organization_id=ORG_B, platform_account_id=ACCT_B,
                               credential_type=CredentialType.REFRESH_TOKEN,
                               secret_value="REFRESH_B_PLAINTEXT",
                               encryption_key_version=1, expires_at=now + timedelta(days=20),
                               rotated_at=now, status=AccountStatus.CONNECTED),
        ])
        s.commit()
    yield eng
    eng.dispose()
    get_settings.cache_clear()


def _ctx(org=ORG_A) -> TenantContext:
    return TenantContext(organization_id=org, user_id=USER, role="admin")


def _svc(session: Session, refresher, *, lock=None, state=None) -> TokenRefreshService:
    return TokenRefreshService(
        session, refresher=refresher,
        lock=lock or InMemoryLockManager(),
        state_store=state or InMemoryRefreshStateStore(),
    )


# ===========================================================================
# 1) / 2) TokenManager 未过期 / 临近过期主动刷新 / 主动刷新失败不阻断
# ===========================================================================
def test_token_manager_not_expired_no_refresh():
    prov = _Provider(valid=True, needs_refresh=False)
    tm = TokenManager(prov, skew_seconds=300)
    tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert prov.refresh_calls == 0


def test_token_manager_proactive_refresh_when_near_expiry():
    prov = _Provider(valid=True, needs_refresh=True)
    refresher = _OutcomeRefresher(ok=True)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=300)
    tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert refresher.calls == 1  # 临近过期 -> 主动刷新一次
    assert tm.last_outcome is not None and tm.last_outcome.ok is True


def test_token_manager_proactive_refresh_failure_does_not_block_valid_read():
    prov = _Provider(valid=True, needs_refresh=True)
    refresher = _OutcomeRefresher(ok=False, needs_reauth=False)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=300)
    # 仍有效的令牌：主动刷新失败也不应 raise（读取不被阻断）
    tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert refresher.calls == 1


def test_token_manager_unusable_refresh_success_then_usable():
    prov = _Provider(valid=False, needs_refresh=False)

    class _Refresher:
        calls = 0

        def refresh(self, token_ref):
            self.calls += 1
            prov.valid = True  # 刷新成功后可用
            return RefreshOutcome(ok=True)

    refresher = _Refresher()
    tm = TokenManager(prov, refresher=refresher, skew_seconds=0)
    tm.ensure_usable(AccessTokenRef(credential_id=1))  # 不抛
    assert refresher.calls == 1


def test_token_manager_unusable_refresh_failure_fail_closed():
    prov = _Provider(valid=False, needs_refresh=False)
    refresher = _OutcomeRefresher(ok=False, needs_reauth=True)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=0)
    with pytest.raises(AuthenticationError):
        tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert tm.last_needs_reauth is True


# ===========================================================================
# 3) / 4) Adapter 401 -> 刷新 -> 重签 -> 仅幂等重试一次；失败 fail-closed
# ===========================================================================
class _FlakyClient:
    def __init__(self, error: Exception | None = None):
        self.calls = 0
        self._error = error

    def call(self, api_path, method="GET", params=None):
        self.calls += 1
        if self.calls == 1:
            raise self._error or AuthenticationError("token expired", api_name="x")
        return RawResponse(
            error="", request_id="r2",
            response={"item": [{"item_id": 1, "item_status": "NORMAL"}], "has_next_page": False},
        )


def _auth_ctx() -> ShopAuthorizationContext:
    return ShopAuthorizationContext(
        organization_id=ORG_A,
        identity=ShopIdentity(shop_id=9001, merchant_id=None, region="TW",
                              shop_type=AdapterShopType.CROSS_BORDER),
        auth_type="seller",
        granted_app_permissions=frozenset(),
        granted_capabilities=frozenset(),
        token_ref=AccessTokenRef(credential_id=CRED_A_ACCESS),
    )


def test_adapter_401_refresh_then_retry_once_idempotent():
    prov = _Provider(valid=True)
    client = _FlakyClient()
    tm = TokenManager(prov, refresher=_OutcomeRefresher(ok=True), skew_seconds=0)
    adapter = BaseShopeeAdapter(client=client, credential_provider=prov, token_manager=tm)
    resp = adapter._call(_auth_ctx(), "/api/v2/product/get_item_list", api_name="product.get_item_list")
    assert client.calls == 2, "401 -> 刷新 -> 重签重试一次"
    assert resp.response["item"][0]["item_id"] == 1


def test_adapter_non_idempotent_not_retried():
    prov = _Provider(valid=True)
    client = _FlakyClient()
    tm = TokenManager(prov, refresher=_OutcomeRefresher(ok=True), skew_seconds=0)
    adapter = BaseShopeeAdapter(client=client, credential_provider=prov, token_manager=tm)
    with pytest.raises(AuthenticationError):
        adapter._call(_auth_ctx(), "/api/v2/write", api_name="write.op", idempotent=False)
    assert client.calls == 1, "非幂等请求不重试"


def test_adapter_refresh_failure_fail_closed_no_retry():
    prov = _Provider(valid=True)
    client = _FlakyClient()
    tm = TokenManager(prov, refresher=_OutcomeRefresher(ok=False, needs_reauth=True), skew_seconds=0)
    adapter = BaseShopeeAdapter(client=client, credential_provider=prov, token_manager=tm)
    with pytest.raises(AuthenticationError):
        adapter._call(_auth_ctx(), "/api/v2/product/get_item_list", api_name="product.get_item_list")
    assert client.calls == 1, "刷新失败 fail-closed，不重试"


def test_adapter_non_auth_error_not_retried():
    prov = _Provider(valid=True)
    client = _FlakyClient(error=PermissionDeniedError("no permission", api_name="x"))
    tm = TokenManager(prov, refresher=_OutcomeRefresher(ok=True), skew_seconds=0)
    adapter = BaseShopeeAdapter(client=client, credential_provider=prov, token_manager=tm)
    with pytest.raises(PermissionDeniedError):
        adapter._call(_auth_ctx(), "/api/v2/product/get_item_list", api_name="product.get_item_list")
    assert client.calls == 1, "401 以外的错误不触发刷新/重试"


# ===========================================================================
# 5) 并发：等待重读（refreshed_by_other）
# ===========================================================================
def test_concurrent_wait_and_reread_detects_other_refresh(engine):
    with Session(engine) as s:
        lock = InMemoryLockManager()
        key = f"lock:token_refresh:{CRED_A_ACCESS}"
        assert lock.acquire(key, 60) is not None  # 模拟他 worker 持锁
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="X")), lock=lock)

        done = {"v": False}

        def fake_sleep(_seconds):
            if not done["v"]:
                # 模拟持锁方在等待期间完成刷新并提交（rotated_at 前移）
                row = s.get(PlatformCredential, CRED_A_ACCESS)
                row.rotated_at = datetime.utcnow() + timedelta(seconds=5)
                s.flush()
                done["v"] = True

        res = svc.refresh_credential(CRED_A_ACCESS, wait_seconds=1.0, poll_interval=0.0, sleep=fake_sleep)
        assert res["status"] == "refreshed_by_other"
        assert res["needs_reauth"] is False


# ===========================================================================
# 6) 锁超时（有界等待，不无限）
# ===========================================================================
def test_lock_held_timeout_returns_skipped_locked(engine):
    with Session(engine) as s:
        lock = InMemoryLockManager()
        key = f"lock:token_refresh:{CRED_A_ACCESS}"
        assert lock.acquire(key, 60) is not None  # 持锁方永远不释放（崩溃/卡死）
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="X")), lock=lock)
        t = {"v": 0.0}

        def clock():
            t["v"] += 0.02
            return t["v"]

        res = svc.refresh_credential(
            CRED_A_ACCESS, wait_seconds=0.05, poll_interval=0.0, clock=clock, sleep=lambda _s: None
        )
        assert res["status"] == "skipped_locked"


# ===========================================================================
# 7) 锁过期 / 崩溃可恢复 + 安全释放
# ===========================================================================
def test_lock_ttl_expiry_recovers_after_crash():
    lock = _TtlLock()
    tok1 = lock.acquire("k", ttl_seconds=30)
    assert tok1 is not None
    assert lock.acquire("k", ttl_seconds=30) is None  # 他人持锁，抢不到
    lock.advance(31)  # 模拟持锁 worker 崩溃，TTL 过期
    tok2 = lock.acquire("k", ttl_seconds=30)
    assert tok2 is not None and tok2 != tok1  # 过期后可恢复，新持有者


def test_lock_release_only_own_token():
    lock = _TtlLock()
    tok = lock.acquire("k", ttl_seconds=30)
    assert tok is not None
    lock.release("k", "wrong-token")  # 非持有者释放无效（不误释放）
    assert lock.acquire("k", ttl_seconds=30) is None
    lock.release("k", tok)  # 正确 token 释放
    assert lock.acquire("k", ttl_seconds=30) is not None


# ===========================================================================
# 8) 轮换：并发不覆盖（CAS rotated_at -> skipped_stale）
# ===========================================================================
def test_rotation_concurrent_no_overwrite_skipped_stale(engine):
    with Session(engine) as s:
        cred = s.get(PlatformCredential, CRED_A_ACCESS)
        observed = cred.rotated_at
        # 模拟并发：他人已把 rotated_at 前移（新版本已写入）
        cred.rotated_at = (observed or datetime.utcnow()) + timedelta(seconds=7)
        s.commit()
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="SHOULD-NOT-WIN")))
        # 抢到锁后，用旧的观察值做 CAS -> 应被拒绝（不覆盖新版本）
        applied = svc.apply_refresh_result(CRED_A_ACCESS, observed, access_token="SHOULD-NOT-WIN",
                                           access_expires_in=3600)
        s.commit()
        assert applied is False
        assert PlatformCredentialService(s, _ctx()).get_plaintext_internal(
            ACCT_A, CredentialType.ACCESS_TOKEN) == "ACCESS_A_PLAINTEXT"


# ===========================================================================
# 9) 撤销重授权：invalid_grant -> 凭证/店铺 EXPIRED + needs_reauth
# ===========================================================================
def test_invalid_grant_marks_reauth_and_expires(engine):
    with Session(engine) as s:
        svc = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="invalid_grant")))
        res = svc.refresh_credential(CRED_A_ACCESS)
        s.commit()
        assert res["status"] == "failed" and res["reason"] == "invalid_grant"
        assert res["needs_reauth"] is True
        for cid in (CRED_A_ACCESS, CRED_A_REFRESH):
            assert s.get(PlatformCredential, cid).status.value == "expired"
        assert s.get(Store, STORE_A).status == StoreStatus.EXPIRED
        acts = [a.action for a in s.execute(select(AuditLog)).scalars()]
        assert "token.refresh_failed" in acts
        # 审计不含明文 token
        import json as _json
        blob = _json.dumps([a.detail for a in s.execute(select(AuditLog)).scalars()], ensure_ascii=False)
        assert "ACCESS_A_PLAINTEXT" not in blob and "REFRESH_A_PLAINTEXT" not in blob


# ===========================================================================
# 10) 多组织隔离
# ===========================================================================
def test_resolve_biz_access_cross_org_fail_closed(engine):
    with Session(engine) as s:
        from app.adapters.platforms.shopee.mock import MockShopeeClient

        # Org B 的 context 访问 Org A 的 store -> 跨租户 403（TenantScopedRepository 拒绝）
        with pytest.raises(TenantAccessError):
            resolve_biz_access(s, _ctx(ORG_B), STORE_A, client=MockShopeeClient())


def test_refresh_isolated_between_orgs(engine):
    with Session(engine) as s:
        svc = _svc(s, FakeRefresher(RefreshResult(ok=True, access_token="A-NEW")))
        res = svc.refresh_credential(CRED_A_ACCESS)
        s.commit()
        assert res["status"] == "success"
        # A 已更新；B 未受影响
        assert PlatformCredentialService(s, _ctx(ORG_A)).get_plaintext_internal(
            ACCT_A, CredentialType.ACCESS_TOKEN) == "A-NEW"
        assert PlatformCredentialService(s, _ctx(ORG_B)).get_plaintext_internal(
            ACCT_B, CredentialType.ACCESS_TOKEN) == "ACCESS_B_PLAINTEXT"


# ===========================================================================
# 11) 统一接入：resolve_biz_access 注入同一 TokenManager；临近过期经服务刷新
# ===========================================================================
def test_resolve_biz_access_injects_unified_token_manager(engine):
    from app.adapters.platforms.shopee.mock import MockShopeeClient

    with Session(engine) as s:
        access = resolve_biz_access(s, _ctx(ORG_A), STORE_A, client=MockShopeeClient())
        assert isinstance(access.adapter.token_manager, TokenManager)


def test_resolve_biz_access_proactive_refresh_near_expiry(engine):
    """临近过期：resolve_biz_access 经 ServiceTokenRefresher 主动刷新后继续（读取不被阻断）。"""
    from app.adapters.platforms.shopee.mock import MockShopeeClient

    with Session(engine) as s:
        # 把 access token 设为临近过期（窗口内）
        cred = s.get(PlatformCredential, CRED_A_ACCESS)
        cred.expires_at = datetime.utcnow() + timedelta(seconds=30)
        s.commit()

        refresher = FakeRefresher(RefreshResult(ok=True, access_token="PROACTIVE-NEW",
                                                access_expires_in=3600))
        svc = _svc(s, refresher)
        access = resolve_biz_access(
            s, _ctx(ORG_A), STORE_A, client=MockShopeeClient(),
            refresh_service=svc, refresh_skew_seconds=300,
        )
        assert isinstance(access.adapter.token_manager, TokenManager)
        assert refresher.calls, "临近过期应触发主动刷新"
        # 刷新后的新 token 已落库（原子保存），原 token 被替换
        assert PlatformCredentialService(s, _ctx(ORG_A)).get_plaintext_internal(
            ACCT_A, CredentialType.ACCESS_TOKEN) == "PROACTIVE-NEW"


def test_resolve_biz_access_expired_refresh_invalid_grant_401_and_store_expired(engine):
    """令牌已过期且刷新 invalid_grant -> fail-closed 401 + 店铺 EXPIRED（需重授权）。"""
    from app.adapters.platforms.shopee.mock import MockShopeeClient

    with Session(engine) as s:
        cred = s.get(PlatformCredential, CRED_A_ACCESS)
        cred.expires_at = datetime.utcnow() - timedelta(seconds=1)  # 已过期
        s.commit()
        svc = _svc(s, FakeRefresher(RefreshResult(ok=False, error_type="invalid_grant")))
        with pytest.raises(BizCredentialUnavailable):
            resolve_biz_access(
                s, _ctx(ORG_A), STORE_A, client=MockShopeeClient(),
                refresh_service=svc, refresh_skew_seconds=300,
            )
        assert s.get(Store, STORE_A).status == StoreStatus.EXPIRED
