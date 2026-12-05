"""Phase 1 OAuth 安全策略 回归（QA-OWNED，策略/纯函数级，无需 DB）。

复用 P1-006 的 ``platform/crossborder_oauth`` 实现，独立复验五项安全不变量：
- state 只存 Hash 且绑定会话（不同会话哈希不同、不可逆）；
- redirect_uri 白名单 fail-closed、https 强制、回环例外；
- authorization code 一次性（同码只消费一次）；
- PKCE：官方支持性未核实 → unverified，授权链接默认不发送 code_challenge；
- Token 加密往返（复用 P1-004 crypto）+ 安全视图无 secret。

DB 级的一次性/重放/回调编排由 ``platform/crossborder_oauth/tests`` 全量套件（26 条）
另行回归并通过（见运行记录）。
"""
from __future__ import annotations

import pytest

from crossborder_oauth.code_store import InMemoryCodeConsumptionStore, hash_code
from crossborder_oauth.config import OAuthSecurityConfig
from crossborder_oauth.errors import RedirectUriError
from crossborder_oauth.pkce import shopee_pkce_support
from crossborder_oauth.redirect import validate_redirect_uri
from crossborder_oauth.state import build_authorize_url, hash_state
from crossborder_oauth.tokens import TokenView, mask_secret, secure_decrypt, secure_encrypt

REDIRECT_OK = "https://app.example.com/oauth/callback"


@pytest.fixture()
def config() -> OAuthSecurityConfig:
    return OAuthSecurityConfig(
        state_secret="qa-oauth-state-secret",
        allowed_redirect_uris=(REDIRECT_OK,),
        allowed_redirect_hosts=("app.example.com",),
        require_https=True,
    )


# ---------------- ① state：只存 Hash + 会话绑定 ----------------

def test_state_hash_is_one_way_and_session_bound() -> None:
    h = hash_state("RAWSTATE", "sess-1", "secret")
    assert len(h) == 64 and h != "RAWSTATE"
    # 不同会话 -> 不同哈希（绑定 session，回调会话不符则查不到）
    assert hash_state("RAWSTATE", "sess-2", "secret") != h
    # 不同密钥 -> 不同哈希
    assert hash_state("RAWSTATE", "sess-1", "other") != h


# ---------------- ② redirect 白名单 fail-closed ----------------

def test_redirect_accept_whitelisted(config) -> None:
    assert validate_redirect_uri(REDIRECT_OK, config) == REDIRECT_OK


def test_redirect_reject_bad_host(config) -> None:
    with pytest.raises(RedirectUriError):
        validate_redirect_uri("https://evil.example.net/cb", config)


def test_redirect_reject_http_non_loopback(config) -> None:
    with pytest.raises(RedirectUriError):
        validate_redirect_uri("http://app.example.com/cb", config)


def test_redirect_empty_whitelist_fail_closed() -> None:
    strict = OAuthSecurityConfig(state_secret="x")  # 无白名单
    with pytest.raises(RedirectUriError):
        validate_redirect_uri(REDIRECT_OK, strict)


def test_redirect_loopback_http_allowed() -> None:
    cfg = OAuthSecurityConfig(state_secret="x", allowed_redirect_hosts=("localhost",), require_https=True)
    assert validate_redirect_uri("http://localhost:8000/cb", cfg).startswith("http://localhost")


# ---------------- ③ code 一次性 ----------------

def test_code_consumption_once() -> None:
    store = InMemoryCodeConsumptionStore()
    h = hash_code("AUTH_CODE_1")
    assert store.try_consume(h) is True
    assert store.try_consume(h) is False


# ---------------- ⑤ PKCE 结论（官方未明确 → 待验证）----------------

def test_pkce_unverified_and_authorize_url_no_challenge() -> None:
    info = shopee_pkce_support()
    assert info["status"] == "unverified" and info["found"] is False
    assert info["official_url"].startswith("https://open.shopee.com")
    url = build_authorize_url(
        partner_id=10090, auth_type="seller", redirect_uri=REDIRECT_OK, raw_state="S1"
    )
    assert "response_type=code" in url and "state=S1" in url
    assert "code_challenge" not in url  # 默认不发送（PKCE 未核实）


# ---------------- ⑥ Token 加密往返 + 安全视图无 secret ----------------

def test_token_encryption_roundtrip_and_no_secret_field() -> None:
    plain = "shopee-access-token-plain"
    cipher = secure_encrypt(plain)
    assert cipher != plain and plain not in cipher
    assert secure_decrypt(cipher) == plain
    names = {f.name for f in TokenView.__dataclass_fields__.values()}
    assert not any("secret" in n or n in ("token", "access_token") for n in names)
    assert mask_secret(plain) == "***"
