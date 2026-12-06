"""平台级应用凭证管理（Partner ID / Partner Key）。

- **平台统一管理**（环境变量/配置），**不要求卖家提供**；与店铺 Token 完全分离。
- 对外仅返回掩码/存在布尔；`require()` 供服务端内部使用（返回密钥，不得日志/响应外传）。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings, get_settings


class PlatformAppCredentialError(Exception):
    """平台应用凭证缺失/错误（消息不含明文）。"""


def _mask(value: str | None) -> str:
    if not value:
        return ""
    return "***" + value[-4:] if len(value) > 4 else "***"


@dataclass(frozen=True)
class AppCredentialDTO:
    partner_id_masked: str
    has_partner_id: bool
    has_partner_key: bool

    def as_dict(self) -> dict:
        return {
            "partner_id_masked": self.partner_id_masked,
            "has_partner_id": self.has_partner_id,
            "has_partner_key": self.has_partner_key,
        }


class PlatformAppCredentialService:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def _s(self) -> Settings:
        return self._settings or get_settings()

    def get_masked(self) -> AppCredentialDTO:
        s = self._s()
        return AppCredentialDTO(
            partner_id_masked=_mask(s.shopee_partner_id),
            has_partner_id=bool(s.shopee_partner_id),
            has_partner_key=bool(s.shopee_partner_key),
        )

    def require(self) -> tuple[str, str]:
        """内部使用：返回 (partner_id, partner_key)。缺失 fail-closed。"""
        s = self._s()
        if not s.shopee_partner_id or not s.shopee_partner_key:
            raise PlatformAppCredentialError("平台应用凭证未配置")
        return s.shopee_partner_id, s.shopee_partner_key
