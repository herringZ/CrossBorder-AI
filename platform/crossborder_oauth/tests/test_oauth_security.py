"""P1-006 OAuth 安全加固 单元测试（真实运行，内存 SQLite）。

覆盖：state 只存 Hash / 一次性 / 会话绑定 / 过期 / 跨租户；
redirect 白名单（https / 空白名单 fail-closed / 回环例外）；
code 一次性；回调编排（Mock 兑换 + Token 加密落库 + 防重放）；
Token 加密（P1-004 接口）/ 防泄漏视图；刷新轮换 / 退避 / 告警占位；PKCE 结论。
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app.models.enums import CredentialType, OAuthStateStatus
from app.models.platform import PlatformCredential
from app.security.tenant import TenantAccessError, TenantContext

from crossborder_oauth.callback import OAuthCallback, OAuthCallbackHandler
from crossborder_oauth.code_store import InMemoryCodeConsumptionStore, hash_code
from crossborder_oauth.common import utcnow
from crossborder_oauth.config import OAuthSecurityConfig
from crossborder_oauth.errors import (
    CodeReplayError,
    InvalidStateError,
    RedirectUriError,
    StateConsumedError,
    StateExpiredError,
)
from crossborder_oauth.exchange import MockShopeeTokenExchanger
from crossborder_oauth.pkce import shopee_pkce_support
from crossborder_oauth.refresh import TokenRefresher
from crossborder_oauth.redirect import validate_redirect_uri
from crossborder_oauth.state import OAuthStateService, build_authorize_url
from crossborder_oauth.tokens import TokenVault, mask_secret, secure_decrypt, secure_encrypt

# 与 conftest 中种子数据保持一致
ORG_A = 1
ORG_B = 2
ACCOUNT_A = 100
ACCOUNT_B = 200

REDIRECT_OK = "https://app.example.com/oauth/callback"
REDIRECT_OK2 = "https://app.example.com/oauth/other"
REDIRECT_BAD_HOST = "https://evil.example.net/oauth/callback"

CTX_A = TenantContext(organization_id=ORG_A, user_id=7, role="operator")
CTX_B = TenantContext(organization_id=ORG_B, user_id=8, role="operator")


@pytest.fixture()
def config() -> OAuthSecurityConfig:
    return OAuthSecurityConfig(
        state_secret="unit-state-secret",
        allowed_redirect_uris=(REDIRECT_OK, REDIRECT_OK2),
        allowed_redirect_hosts=("app.example.com",),
        require_https=True,
        refresh_backoff_base_seconds=30,
        refresh_alert_after_attempts=3,
    )


@pytest.fixture()
def state_service(config) -> OAuthStateService:
    return OAuthStateService(config)


# ---------------- ① state：只存 Hash / 一次性 / 会话绑定 / 过期 ----------------

def test_state_stored_as_hash_only(db, state_service):
    raw, rec = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    assert raw and rec.state_token_hash != raw
    assert raw not in rec.state_token_hash
    assert len(rec.state_token_hash) == 64  # HMAC-SHA256 hex
    raw_db = db.execute(
        text("SELECT state_token_hash FROM oauth_states WHERE id=:i"), {"i": rec.id}
    ).scalar_one()
    assert raw_db == rec.state_token_hash
    assert raw not in str(raw_db)


def test_state_random_and_unique(db, state_service):
    raw1, rec1 = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    raw2, rec2 = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    assert raw1 != raw2
    assert rec1.state_token_hash != rec2.state_token_hash


def test_state_consume_once(db, state_service):
    raw, rec = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    consumed = state_service.consume(db, CTX_A, raw, "sess-1", callback_redirect_uri=REDIRECT_OK)
    assert consumed.status == OAuthStateStatus.CONSUMED
    assert consumed.consumed_at is not None


def test_state_replay_second_consume_rejected(db, state_service):
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    state_service.consume(db, CTX_A, raw, "sess-1")
    with pytest.raises(StateConsumedError):
        state_service.consume(db, CTX_A, raw, "sess-1")


def test_state_wrong_session_rejected(db, state_service):
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    with pytest.raises(InvalidStateError):
        state_service.consume(db, CTX_A, raw, "sess-OTHER")


def test_state_cross_tenant_rejected(db, state_service):
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    with pytest.raises(InvalidStateError):
        state_service.consume(db, CTX_B, raw, "sess-1")


def test_state_expired_rejected(db, state_service):
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1", ttl_seconds=-1)
    with pytest.raises(StateExpiredError):
        state_service.consume(db, CTX_A, raw, "sess-1")


def test_state_redirect_mismatch_rejected(db, state_service):
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    with pytest.raises(RedirectUriError):
        state_service.consume(db, CTX_A, raw, "sess-1", callback_redirect_uri=REDIRECT_OK2)


# ---------------- ② redirect 白名单 ----------------

def test_redirect_whitelist_accept(config):
    assert validate_redirect_uri(REDIRECT_OK, config) == REDIRECT_OK


def test_redirect_whitelist_reject_host(config):
    with pytest.raises(RedirectUriError):
        validate_redirect_uri(REDIRECT_BAD_HOST, config)


def test_redirect_reject_http(config):
    with pytest.raises(RedirectUriError):
        validate_redirect_uri("http://app.example.com/oauth/callback", config)


def test_redirect_empty_whitelist_fail_closed():
    strict = OAuthSecurityConfig(state_secret="x")  # 无任何白名单
    with pytest.raises(RedirectUriError):
        validate_redirect_uri(REDIRECT_OK, strict)


def test_redirect_loopback_http_allowed():
    cfg = OAuthSecurityConfig(
        state_secret="x", allowed_redirect_hosts=("localhost",), require_https=True
    )
    assert validate_redirect_uri("http://localhost:8000/cb", cfg).startswith("http://localhost")


# ---------------- ③ code 一次性 ----------------

def test_code_consumption_once():
    store = InMemoryCodeConsumptionStore()
    h = hash_code("AUTH_CODE_X")
    assert store.try_consume(h) is True
    assert store.try_consume(h) is False


# ---------------- ⑥ Token 加密（P1-004 接口）/ 防泄漏 ----------------

def test_secure_encrypt_calls_p1_004_roundtrip():
    plaintext = "shopee-access-token-plain"
    cipher = secure_encrypt(plaintext)
    assert cipher != plaintext
    assert secure_decrypt(cipher) == plaintext


def test_token_encrypted_at_rest_and_safe_view(db):
    vault = TokenVault(db, CTX_A)
    vault.save_tokens(ACCOUNT_A, access_token="ACCESS_PLAIN_1", refresh_token="REFRESH_PLAIN_1")

    cred = db.execute(
        select(PlatformCredential).where(
            PlatformCredential.platform_account_id == ACCOUNT_A,
            PlatformCredential.credential_type == CredentialType.ACCESS_TOKEN,
        )
    ).scalar_one()
    plain = cred.secret_value  # ORM 解密后明文
    raw_db = db.execute(
        text("SELECT secret_value FROM platform_credentials WHERE id=:i"), {"i": cred.id}
    ).scalar_one()
    assert raw_db != plain and plain not in str(raw_db)
    assert secure_decrypt(raw_db) == plain  # 密文确由 P1-004 加密接口产生

    # 安全视图不含明文
    summary = json.dumps(vault.safe_summary(ACCOUNT_A))
    assert plain not in summary and "ACCESS_PLAIN_1" not in summary
    assert mask_secret(plain) == "***"


def test_token_tenant_isolation(db):
    vault_b = TokenVault(db, CTX_B)
    with pytest.raises(TenantAccessError):
        vault_b.get_token(ACCOUNT_A, CredentialType.ACCESS_TOKEN)


# ---------------- 回调编排：Mock 兑换 + 防重放 ----------------

def _handler(config, state_service, exchanger=None):
    return OAuthCallbackHandler(
        config,
        state_service,
        InMemoryCodeConsumptionStore(),
        exchanger or MockShopeeTokenExchanger(),
    )


def test_callback_happy_path_mock_and_no_leak(db, config, state_service):
    handler = _handler(config, state_service)
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    cb = OAuthCallback(state=raw, code="GOOD_CODE", redirect_uri=REDIRECT_OK, session_id="sess-1")
    res = handler.handle(db, CTX_A, cb, ACCOUNT_A)

    assert res.mock is True
    assert res.saved_credentials == ("access_token", "refresh_token")
    payload = json.dumps(res.as_dict())
    assert "MOCK_ACCESS" not in payload  # 安全视图无明文 token

    vault = TokenVault(db, CTX_A)
    access = vault.get_token(ACCOUNT_A, CredentialType.ACCESS_TOKEN)
    assert access and access.startswith("MOCK_ACCESS")
    assert access not in payload


def test_callback_replay_rejected(db, config, state_service):
    handler = _handler(config, state_service)
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    cb = OAuthCallback(state=raw, code="GOOD_CODE", redirect_uri=REDIRECT_OK, session_id="sess-1")
    handler.handle(db, CTX_A, cb, ACCOUNT_A)
    with pytest.raises(StateConsumedError):
        handler.handle(db, CTX_A, cb, ACCOUNT_A)


def test_callback_same_code_new_state_rejected(db, config, state_service):
    handler = _handler(config, state_service)
    raw1, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    handler.handle(
        db, CTX_A,
        OAuthCallback(state=raw1, code="SAME_CODE", redirect_uri=REDIRECT_OK, session_id="sess-1"),
        ACCOUNT_A,
    )
    raw2, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    with pytest.raises(CodeReplayError):
        handler.handle(
            db, CTX_A,
            OAuthCallback(state=raw2, code="SAME_CODE", redirect_uri=REDIRECT_OK, session_id="sess-1"),
            ACCOUNT_A,
        )


def test_callback_rejects_bad_redirect_before_exchange(db, config, state_service):
    handler = _handler(config, state_service)
    raw, _ = state_service.create(db, CTX_A, REDIRECT_OK, "sess-1")
    with pytest.raises(RedirectUriError):
        handler.handle(
            db, CTX_A,
            OAuthCallback(state=raw, code="X", redirect_uri=REDIRECT_BAD_HOST, session_id="sess-1"),
            ACCOUNT_A,
        )


# ---------------- ⑦ 刷新轮换 / 退避 / 告警 ----------------

def test_refresh_rotation_saves_new_refresh(db, config):
    vault = TokenVault(db, CTX_A)
    vault.save_tokens(ACCOUNT_A, access_token="ACCESS_OLD", refresh_token="REFRESH_OLD")
    old_access = vault.get_token(ACCOUNT_A, CredentialType.ACCESS_TOKEN)
    old_refresh = vault.get_token(ACCOUNT_A, CredentialType.REFRESH_TOKEN)

    refresher = TokenRefresher(vault, MockShopeeTokenExchanger(), config)
    outcome = refresher.refresh(ACCOUNT_A, attempt=0)

    assert outcome.ok is True and outcome.rotated is True
    new_access = vault.get_token(ACCOUNT_A, CredentialType.ACCESS_TOKEN)
    new_refresh = vault.get_token(ACCOUNT_A, CredentialType.REFRESH_TOKEN)
    assert new_refresh != old_refresh  # refresh_token 已轮换
    assert new_access != old_access


def test_refresh_failure_backoff_and_alert(db, config):
    events: list[dict] = []

    class _Recorder:
        def notify(self, event: dict) -> None:
            events.append(event)

    cfg = replace(config, refresh_alert_after_attempts=2, refresh_backoff_base_seconds=30)
    vault = TokenVault(db, CTX_A)
    vault.save_tokens(ACCOUNT_A, access_token="A", refresh_token="R")
    refresher = TokenRefresher(vault, MockShopeeTokenExchanger(fail_refresh=True), cfg, notifier=_Recorder())
    now = utcnow()

    o1 = refresher.refresh(ACCOUNT_A, attempt=0, now=now)
    assert o1.ok is False and o1.attempt == 1 and o1.alert_required is False
    assert o1.next_retry_at == now + timedelta(seconds=30)

    o2 = refresher.refresh(ACCOUNT_A, attempt=1, now=now)
    assert o2.attempt == 2 and o2.alert_required is True
    assert o2.next_retry_at == now + timedelta(seconds=60)  # 指数退避 30*2^1
    assert len(events) == 1
    assert "MOCK_" not in json.dumps(events)  # 告警不含 token

    # 达阈值后凭证置 EXPIRED
    cred = db.execute(
        select(PlatformCredential).where(
            PlatformCredential.platform_account_id == ACCOUNT_A,
            PlatformCredential.credential_type == CredentialType.ACCESS_TOKEN,
        )
    ).scalar_one()
    assert cred.status.value == "expired"


# ---------------- ⑤ PKCE 核实（官方未明确 -> 待验证） ----------------

def test_pkce_status_unverified_with_official_url():
    info = shopee_pkce_support()
    assert info["status"] == "unverified"
    assert info["found"] is False
    assert info["official_url"].startswith("https://open.shopee.com")


def test_authorize_url_default_no_pkce():
    url = build_authorize_url(
        partner_id=10090, auth_type="seller", redirect_uri=REDIRECT_OK, raw_state="STATE123"
    )
    assert "partner_id=10090" in url
    assert "auth_type=seller" in url
    assert "response_type=code" in url
    assert "state=STATE123" in url
    assert "code_challenge" not in url  # 默认不发送（PKCE 未核实）


def test_authorize_url_with_pkce_when_explicitly_enabled():
    url = build_authorize_url(
        partner_id=10090, auth_type="seller", redirect_uri=REDIRECT_OK,
        raw_state="STATE123", code_challenge="CHAL", code_challenge_method="S256",
    )
    assert "code_challenge=CHAL" in url
    assert "code_challenge_method=S256" in url
