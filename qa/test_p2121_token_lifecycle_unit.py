"""P2.12.1 TASK-03/09/10 · OAuth/Token 生命周期【UNIT 层】（QA-OWNED）。

本文件为**纯组件单元测试**（无 DB / 无 HTTP / 无网络），验证生命周期各「原子能力」：

- OAuth 安全原语：state 哈希绑定（user+org）、code 一次性存储（内存 / Redis 共享 / 回退）；
- TokenExchanger 工厂：Mock/Live 二选一、**生产 fail-closed**（缺凭证/显式 mock 均拒绝，不回退）；
- 统一 TokenManager：未过期不刷新 / 临近过期主动刷新 / 主动刷新失败不阻断仍有效读取 /
  不可用刷新 fail-closed；
- ``_resolve_bound_shop_id``：shop_id 权威优先 + 一致性校验；
- 锁崩溃恢复：持锁方崩溃后 TTL 过期可被新 worker 接管（安全释放，不误删他人锁）。

**分层声明（绝不把 Mock 当 REAL）**：本层全部为确定性单元验证，真实 Shopee / 真实 Redis /
真实 MySQL = NOT VERIFIED（见 ``test_p2121_token_lifecycle_real_platform.py`` 与 TEST_REPORT）。
"""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

# 需要 backend / platform 在 sys.path（由 qa/conftest.py 注入）
from crossborder_oauth.code_store import (
    InMemoryCodeConsumptionStore,
    RedisCodeConsumptionStore,
    hash_code,
)
from crossborder_oauth.exchange import MockShopeeTokenExchanger
from crossborder_oauth.exchange_factory import (
    TokenExchangerConfigError,
    build_token_exchanger,
)
from crossborder_oauth.state import hash_state


# ===========================================================================
# 1) OAuth state 安全原语：只存哈希 + 会话绑定（user+org）
# ===========================================================================
def test_state_hash_is_hmac_and_binds_session():
    secret = "s3cr3t-state"
    h1 = hash_state("raw-state-A", "user:7:org:1", secret)
    # 只存哈希：原始 state 不出现在哈希中，且不可逆（形状为十六进制摘要）
    assert "raw-state-A" not in h1
    assert len(h1) == 64 and all(c in "0123456789abcdef" for c in h1)
    # 会话绑定：同 state 不同 user/org -> 不同哈希（防跨 user / 跨 org 复用）
    assert h1 != hash_state("raw-state-A", "user:8:org:1", secret)
    assert h1 != hash_state("raw-state-A", "user:7:org:2", secret)
    # 确定性：同输入幂等
    assert h1 == hash_state("raw-state-A", "user:7:org:1", secret)


def test_binding_scopes_user_and_org():
    from app.api import oauth
    from app.security.tenant import TenantContext

    b = oauth._binding(TenantContext(organization_id=1, user_id=7))
    assert b != oauth._binding(TenantContext(organization_id=1, user_id=8))  # 跨 user
    assert b != oauth._binding(TenantContext(organization_id=2, user_id=7))  # 跨 org
    assert b == oauth._binding(TenantContext(organization_id=1, user_id=7))  # 幂等


# ===========================================================================
# 2) Authorization code 一次性消费存储（防同码重放）
# ===========================================================================
def test_inmemory_code_store_one_time():
    store = InMemoryCodeConsumptionStore()
    h = hash_code("code-xyz")
    assert store.try_consume(h) is True     # 首次
    assert store.try_consume(h) is False    # 同码重放被拒
    assert store.try_consume(hash_code("code-abc")) is True  # 不同码独立


class _FakeRedis:
    """最小 SET NX EX 语义的假 Redis（仅验证 code 去重接线；真实 Redis = NOT VERIFIED）。"""

    def __init__(self) -> None:
        self.d: dict[str, str] = {}

    def set(self, key, val, nx=False, ex=None):  # noqa: ANN001
        if nx and key in self.d:
            return None
        self.d[key] = val
        return True


def test_redis_code_store_shared_dedup():
    store = RedisCodeConsumptionStore(_FakeRedis())
    h = hash_code("code-shared")
    assert store.try_consume(h) is True
    assert store.try_consume(h) is False  # 多实例共享去重（同码只处理一次）


# ===========================================================================
# 3) TokenExchanger 工厂：Mock/Live 二选一 + 生产 fail-closed
# ===========================================================================
def _settings(**kw) -> SimpleNamespace:
    base = dict(
        app_env="development", shopee_client_mode=None,
        shopee_partner_id=None, shopee_partner_key=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_factory_non_production_defaults_to_mock():
    ex = build_token_exchanger(settings=_settings(app_env="development"))
    assert isinstance(ex, MockShopeeTokenExchanger)
    assert ex.is_mock is True  # Mock 明确标记（绝不冒充真实）


def test_factory_production_missing_credentials_fail_closed():
    # 生产 + 缺 partner_key -> 拒绝构造（不回退 Mock）
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(
            settings=_settings(app_env="production", shopee_partner_id="123456",
                               shopee_partner_key=None),
        )


def test_factory_production_explicit_mock_forbidden():
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(mode="mock", settings=_settings(app_env="production"))


def test_factory_live_missing_credentials_fail_closed():
    with pytest.raises(TokenExchangerConfigError):
        build_token_exchanger(
            mode="live",
            settings=_settings(app_env="development", shopee_partner_id="123456",
                               shopee_partner_key=None),
        )


# ===========================================================================
# 4) _resolve_bound_shop_id：权威优先 + 一致性校验（防 token 绑错店铺）
# ===========================================================================
def test_resolve_bound_shop_id_authoritative_and_consistency():
    from app.api import oauth

    pair = SimpleNamespace(shop_id="123", external_account_id="123")
    assert oauth._resolve_bound_shop_id("123", pair) == ("123", None)   # 一致
    assert oauth._resolve_bound_shop_id(None, pair) == ("123", None)    # 权威优先
    assert oauth._resolve_bound_shop_id("999", pair) == (None, "shop_id_mismatch")  # 不一致拒绝

    pair_no_shop = SimpleNamespace(external_account_id="9000")  # 兑换结果无 shop_id
    assert oauth._resolve_bound_shop_id("777", pair_no_shop) == ("777", None)
    assert oauth._resolve_bound_shop_id(None, pair_no_shop) == ("9000", None)

    pair_empty = SimpleNamespace(shop_id=None, external_account_id=None)
    assert oauth._resolve_bound_shop_id(None, pair_empty) == (None, None)


# ===========================================================================
# 5) TokenManager 语义（Fake Provider，无 DB/网络）
# ===========================================================================
class _Provider:
    def __init__(self, *, valid=True, needs_refresh=False):
        self.valid = valid
        self.needs = needs_refresh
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


class _OutcomeRefresher:
    def __init__(self, *, ok=True, needs_reauth=False):
        self.ok = ok
        self.needs_reauth = needs_reauth
        self.calls = 0

    def refresh(self, token_ref):
        self.calls += 1
        from app.adapters.platforms.shopee.token_manager import RefreshOutcome

        return RefreshOutcome(ok=self.ok, needs_reauth=self.needs_reauth)


def test_token_manager_not_expired_no_refresh():
    from app.adapters.platforms.shopee.models import AccessTokenRef
    from app.adapters.platforms.shopee.token_manager import TokenManager

    prov = _Provider(valid=True, needs_refresh=False)
    refresher = _OutcomeRefresher(ok=True)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=300)
    tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert refresher.calls == 0  # 未过期且未临近 -> 不刷新


def test_token_manager_near_expiry_proactive_refresh():
    from app.adapters.platforms.shopee.models import AccessTokenRef
    from app.adapters.platforms.shopee.token_manager import TokenManager

    prov = _Provider(valid=True, needs_refresh=True)
    refresher = _OutcomeRefresher(ok=True)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=300)
    tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert refresher.calls == 1  # 临近过期 -> 主动刷新一次


def test_token_manager_proactive_refresh_failure_does_not_block_read():
    from app.adapters.platforms.shopee.models import AccessTokenRef
    from app.adapters.platforms.shopee.token_manager import TokenManager

    prov = _Provider(valid=True, needs_refresh=True)
    refresher = _OutcomeRefresher(ok=False, needs_reauth=False)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=300)
    # 仍有效 -> 主动刷新失败也不应 raise（读取不被阻断）
    tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert refresher.calls == 1


def test_token_manager_unusable_refresh_failure_fail_closed():
    from app.adapters.platforms.shopee.exceptions import AuthenticationError
    from app.adapters.platforms.shopee.models import AccessTokenRef
    from app.adapters.platforms.shopee.token_manager import TokenManager

    prov = _Provider(valid=False, needs_refresh=False)
    refresher = _OutcomeRefresher(ok=False, needs_reauth=True)
    tm = TokenManager(prov, refresher=refresher, skew_seconds=0)
    with pytest.raises(AuthenticationError):
        tm.ensure_usable(AccessTokenRef(credential_id=1))
    assert tm.last_needs_reauth is True


def test_token_manager_unusable_refresh_success_recovers():
    from app.adapters.platforms.shopee.models import AccessTokenRef
    from app.adapters.platforms.shopee.token_manager import RefreshOutcome, TokenManager

    prov = _Provider(valid=False, needs_refresh=False)

    class _R:
        calls = 0

        def refresh(self, token_ref):
            self.calls += 1
            prov.valid = True
            return RefreshOutcome(ok=True)

    r = _R()
    tm = TokenManager(prov, refresher=r, skew_seconds=0)
    tm.ensure_usable(AccessTokenRef(credential_id=1))  # 不抛
    assert r.calls == 1


# ===========================================================================
# 6) 锁崩溃恢复：TTL 过期可接管 + 安全释放（不误删他人锁）
# ===========================================================================
class _TtlLock:
    """进程内 TTL 锁（模拟 Redis SET NX EX：到期失效、按 token 安全释放）。"""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[str, float]] = {}
        self._now = 0.0
        self._seq = 0

    def _token(self) -> str:
        self._seq += 1
        return f"tok{self._seq}"

    def advance(self, seconds: float) -> None:
        self._now += seconds

    def acquire(self, key, ttl_seconds):  # noqa: ANN001
        held = self._locks.get(key)
        if held is not None and held[1] > self._now:
            return None
        token = self._token()
        self._locks[key] = (token, self._now + float(ttl_seconds))
        return token

    def release(self, key, token):  # noqa: ANN001
        held = self._locks.get(key)
        if held is not None and held[0] == token:
            self._locks.pop(key, None)


def test_lock_ttl_expiry_recovers_after_worker_crash():
    lock = _TtlLock()
    tok1 = lock.acquire("lock:token_refresh:1", ttl_seconds=30)
    assert tok1 is not None
    assert lock.acquire("lock:token_refresh:1", ttl_seconds=30) is None  # 他人持锁
    lock.advance(31)  # 持锁 worker 崩溃，TTL 过期
    tok2 = lock.acquire("lock:token_refresh:1", ttl_seconds=30)
    assert tok2 is not None and tok2 != tok1  # 新 worker 接管


def test_lock_release_only_own_token():
    lock = _TtlLock()
    tok = lock.acquire("k", ttl_seconds=30)
    lock.release("k", "wrong-token")  # 非持有者释放无效
    assert lock.acquire("k", ttl_seconds=30) is None
    lock.release("k", tok)  # 正确 token 释放
    assert lock.acquire("k", ttl_seconds=30) is not None


def test_unconfigured_refresher_never_fakes_success():
    from app.services.token_refresh_service import UnconfiguredRefresher

    r = UnconfiguredRefresher().refresh("any-token")
    assert r.ok is False and r.error_type == "refresher_not_configured"  # 默认 fail-closed
