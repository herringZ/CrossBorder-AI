"""OAuth State：生成 / 校验 / 一次性消费（防 CSRF、绑定会话、防重放）。

设计要点（复用阶段 0 `oauth_states` 表，不新增列/表 -> 无迁移）：
- **只存 Hash**：``state_token_hash = HMAC_SHA256(state_secret, raw_state + "\\x1f" + session_id)``，
  原始 state 不落库；即使库被读也无法反推/重放。
- **绑定会话**：哈希输入含 ``session_id``；回调时若会话不同则哈希不同 -> 查不到 -> 拒绝。
- **一次性**：消费用「条件 UPDATE ... WHERE status='pending'」原子地把状态改为 consumed，
  ``rowcount==1`` 才算成功，并发/重放只会有一个成功（防回调重放）。
- **有效期**：``expires_at`` 过期即标记 expired 并拒绝。
"""
from __future__ import annotations

import secrets
from datetime import timedelta
from urllib.parse import urlencode

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import crypto
from app.models.enums import OAuthStateStatus
from app.models.oauth import OAuthState
from app.security.tenant import TenantContext

from .common import hmac_sha256_hex, utcnow
from .config import OAuthSecurityConfig
from .errors import InvalidStateError, StateConsumedError, StateExpiredError
from .redirect import assert_redirect_matches, validate_redirect_uri

DEFAULT_AUTHORIZE_BASE = "https://open.shopee.com/auth"


def hash_state(raw_state: str, session_id: str, secret: str) -> str:
    """state 绑定哈希（含会话绑定）。"""
    return hmac_sha256_hex(secret, f"{raw_state}\x1f{session_id}")


def build_authorize_url(
    *,
    partner_id: int,
    auth_type: str,
    redirect_uri: str,
    raw_state: str,
    base_url: str = DEFAULT_AUTHORIZE_BASE,
    code_challenge: str | None = None,
    code_challenge_method: str | None = None,
) -> str:
    """构造 Shopee 授权链接（新版，无 sign）。

    官方参数：partner_id / auth_type / redirect_uri / response_type=code / state。
    ``code_challenge`` 仅在核实 PKCE 支持后才应传入（默认不传，见 pkce.py）。
    """
    params = {
        "partner_id": partner_id,
        "auth_type": auth_type,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": raw_state,
    }
    if code_challenge:
        params["code_challenge"] = code_challenge
        params["code_challenge_method"] = code_challenge_method or "S256"
    return f"{base_url}?{urlencode(params)}"


class OAuthStateService:
    """OAuth state 生命周期服务。"""

    def __init__(self, config: OAuthSecurityConfig) -> None:
        self.config = config

    def create(
        self,
        session: Session,
        context: TenantContext,
        redirect_uri: str,
        session_id: str,
        *,
        ttl_seconds: int | None = None,
        code_verifier: str | None = None,
    ) -> tuple[str, OAuthState]:
        """创建 state，返回 (raw_state, 记录)。raw_state 只返回给调用方拼授权链接，不落库。"""
        if not session_id:
            raise InvalidStateError("创建 state 需要绑定会话 session_id")
        # 先校验回调白名单（fail-closed）
        validate_redirect_uri(redirect_uri, self.config)
        ttl = self.config.state_ttl_seconds if ttl_seconds is None else ttl_seconds
        raw_state = secrets.token_urlsafe(32)
        record = OAuthState(
            organization_id=context.organization_id,
            state_token_hash=hash_state(raw_state, session_id, self.config.state_secret),
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
            encryption_key_version=crypto.current_key_version(),
            status=OAuthStateStatus.PENDING,
            expires_at=utcnow() + timedelta(seconds=ttl),
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return raw_state, record

    def consume(
        self,
        session: Session,
        context: TenantContext,
        raw_state: str,
        session_id: str,
        callback_redirect_uri: str | None = None,
    ) -> OAuthState:
        """校验并原子消费 state（一次性）。成功返回记录，失败抛具体异常。"""
        if not raw_state or not session_id:
            raise InvalidStateError("缺少 state 或 session_id")
        h = hash_state(raw_state, session_id, self.config.state_secret)
        record = session.execute(
            select(OAuthState).where(
                OAuthState.organization_id == context.organization_id,
                OAuthState.state_token_hash == h,
            )
        ).scalar_one_or_none()
        if record is None:
            raise InvalidStateError("state 不存在或与会话不匹配")

        if callback_redirect_uri is not None and record.redirect_uri:
            assert_redirect_matches(callback_redirect_uri, record.redirect_uri)

        now = utcnow()
        if record.status == OAuthStateStatus.CONSUMED:
            raise StateConsumedError("state 已被消费（疑似重放）")
        if record.status == OAuthStateStatus.EXPIRED:
            raise StateExpiredError("state 已过期")
        if record.expires_at is not None and now > record.expires_at:
            session.execute(
                update(OAuthState)
                .where(OAuthState.id == record.id, OAuthState.status == OAuthStateStatus.PENDING)
                .values(status=OAuthStateStatus.EXPIRED)
            )
            session.commit()
            raise StateExpiredError("state 已过期")

        result = session.execute(
            update(OAuthState)
            .where(
                OAuthState.id == record.id,
                OAuthState.status == OAuthStateStatus.PENDING,
            )
            .values(status=OAuthStateStatus.CONSUMED, consumed_at=now)
        )
        if result.rowcount != 1:
            session.rollback()
            raise StateConsumedError("state 并发消费失败（疑似重放）")
        session.commit()
        session.refresh(record)
        return record
