"""Token 刷新与失败处理（refresh_token 轮换保存、指数退避、告警占位）。

- 成功：用 refresh_token 换新 access/refresh，**轮换保存**（新 refresh 覆盖旧值，rotated_at 更新）。
- 失败：返回下一次重试时间（指数退避，带上限），达到阈值触发告警占位并把凭证置 EXPIRED。
- 告警只记录账号/次数/错误类型，**绝不包含 token 明文**。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from app.models.enums import AccountStatus

from .common import utcnow
from .config import OAuthSecurityConfig
from .exchange import TokenExchanger
from .tokens import TokenVault


class Notifier(Protocol):
    def notify(self, event: dict) -> None: ...


class LoggingNotifier:
    """告警占位实现：只记录不含凭证的告警事件（可替换为 AlertManager/Webhook）。"""

    def __init__(self) -> None:
        self._logger = logging.getLogger("crossborder_oauth.alert")

    def notify(self, event: dict) -> None:
        self._logger.warning("oauth_alert: %s", event)


@dataclass(frozen=True)
class RefreshOutcome:
    ok: bool
    attempt: int
    next_retry_at: datetime | None
    rotated: bool
    error_type: str | None
    alert_required: bool


class TokenRefresher:
    def __init__(
        self,
        vault: TokenVault,
        exchanger: TokenExchanger,
        config: OAuthSecurityConfig,
        notifier: Notifier | None = None,
    ) -> None:
        self.vault = vault
        self.exchanger = exchanger
        self.config = config
        self.notifier = notifier

    def refresh(self, account_id: int, attempt: int = 0, *, now: datetime | None = None) -> RefreshOutcome:
        from app.models.enums import CredentialType

        refresh_token = self.vault.get_token(account_id, CredentialType.REFRESH_TOKEN)
        if not refresh_token:
            return RefreshOutcome(
                ok=False, attempt=attempt, next_retry_at=None, rotated=False,
                error_type="missing_refresh_token", alert_required=True,
            )
        try:
            pair = self.exchanger.refresh(refresh_token)
            self.vault.save_tokens(
                account_id,
                access_token=pair.access_token,
                refresh_token=pair.refresh_token,
                access_expires_in=pair.access_expires_in,
                refresh_expires_in=pair.refresh_expires_in,
            )
            return RefreshOutcome(
                ok=True, attempt=0, next_retry_at=None, rotated=True,
                error_type=None, alert_required=False,
            )
        except Exception as exc:  # noqa: BLE001 - 统一转成刷新失败结果
            next_attempt = attempt + 1
            delay = min(
                self.config.refresh_backoff_base_seconds * (2 ** attempt),
                self.config.refresh_backoff_max_seconds,
            )
            base_now = now or utcnow()
            next_retry = base_now + timedelta(seconds=delay)
            alert = next_attempt >= self.config.refresh_alert_after_attempts
            if alert:
                self.vault.mark_status(account_id, AccountStatus.EXPIRED)
                if self.notifier is not None:
                    self.notifier.notify(
                        {
                            "event": "token_refresh_failed",
                            "account_id": account_id,
                            "attempt": next_attempt,
                            "error_type": type(exc).__name__,
                        }
                    )
            return RefreshOutcome(
                ok=False, attempt=next_attempt, next_retry_at=next_retry,
                rotated=False, error_type=type(exc).__name__, alert_required=alert,
            )
