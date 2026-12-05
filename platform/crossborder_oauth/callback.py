"""OAuth 回调编排：把 ②redirect 白名单 / ①state 校验 / ③code 一次性 / ④防重放 / ⑥加密保存 串起来。

调用顺序（任一失败即拒绝，且不落 Token）：
  1. redirect_uri 白名单校验（fail-closed）
  2. state 校验 + 原子单次消费（绑定会话、防 CSRF/重放，校验回调 redirect 与绑定一致）
  3. Authorization Code 一次性消费（同码只处理一次）
  4. （若启用）取 code_verifier 传给 exchanger（PKCE 官方支持未核实，默认不启用）
  5. 兑换 Code（**Mock**，无真实授权不联网）
  6. Token 加密保存（P1-004），仅返回安全视图（无明文）
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.security.tenant import TenantContext

from .code_store import CodeConsumptionStore, hash_code
from .config import OAuthSecurityConfig
from .errors import CodeReplayError, TokenExchangeError
from .exchange import TokenExchanger
from .redirect import validate_redirect_uri
from .state import OAuthStateService
from .tokens import TokenVault, TokenView


@dataclass
class OAuthCallback:
    state: str
    code: str
    redirect_uri: str
    session_id: str


@dataclass
class OAuthCallbackResult:
    account_id: int
    saved_credentials: tuple[str, ...]
    mock: bool
    safe_tokens: list[TokenView] = field(default_factory=list)

    def as_dict(self) -> dict:
        """MCP/提示安全响应：仅元数据，绝无 token 明文。"""
        return {
            "account_id": self.account_id,
            "saved_credentials": list(self.saved_credentials),
            "mock": self.mock,
            "tokens": [v.as_dict() for v in self.safe_tokens],
        }


class OAuthCallbackHandler:
    def __init__(
        self,
        config: OAuthSecurityConfig,
        state_service: OAuthStateService,
        code_store: CodeConsumptionStore,
        exchanger: TokenExchanger,
        *,
        vault_factory=None,
    ) -> None:
        self.config = config
        self.state_service = state_service
        self.code_store = code_store
        self.exchanger = exchanger
        self._vault_factory = vault_factory or (lambda db, ctx: TokenVault(db, ctx))

    def handle(
        self,
        session: Session,
        context: TenantContext,
        callback: OAuthCallback,
        account_id: int,
    ) -> OAuthCallbackResult:
        # 1) 回调白名单（失败即拒，绝不进入兑换）
        validate_redirect_uri(callback.redirect_uri, self.config)

        # 2) state 一次性 + 会话绑定 + redirect 一致性
        record = self.state_service.consume(
            session, context, callback.state, callback.session_id,
            callback_redirect_uri=callback.redirect_uri,
        )

        # 3) code 一次性（同码只处理一次，防回调重放导致重复兑换）
        if not self.code_store.try_consume(hash_code(callback.code)):
            raise CodeReplayError("authorization code 已被消费（重放）")

        # 4) PKCE（默认不启用；官方支持未核实）
        verifier = record.code_verifier if self.config.pkce_enabled else None

        # 5) 兑换（Mock）
        try:
            pair = self.exchanger.exchange_code(callback.code, callback.redirect_uri, verifier)
        except Exception as exc:  # noqa: BLE001
            raise TokenExchangeError(f"code 兑换失败: {type(exc).__name__}") from exc

        # 6) 加密保存 + 安全视图
        vault = self._vault_factory(session, context)
        vault.save_tokens(
            account_id,
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            access_expires_in=pair.access_expires_in,
            refresh_expires_in=pair.refresh_expires_in,
        )
        return OAuthCallbackResult(
            account_id=account_id,
            saved_credentials=("access_token", "refresh_token"),
            mock=bool(getattr(self.exchanger, "is_mock", True)),
            safe_tokens=vault.safe_view(account_id),
        )
