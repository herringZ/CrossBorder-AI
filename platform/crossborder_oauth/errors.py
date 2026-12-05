"""OAuth 安全层异常类型。"""
from __future__ import annotations


class OAuthSecurityError(Exception):
    """OAuth 安全层基类异常。"""


class InvalidStateError(OAuthSecurityError):
    """state 无效（不存在 / 会话不匹配 / 已失效）。"""


class StateExpiredError(OAuthSecurityError):
    """state 已过期。"""


class StateConsumedError(OAuthSecurityError):
    """state 已被消费（重放）。"""


class RedirectUriError(OAuthSecurityError):
    """回调地址不在白名单或不安全。"""


class CodeReplayError(OAuthSecurityError):
    """Authorization Code 被重复消费。"""


class TokenExchangeError(OAuthSecurityError):
    """Code 兑换 / Token 刷新失败。"""
