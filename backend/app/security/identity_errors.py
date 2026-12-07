"""P2.7-001 多租户身份：身份端点专用异常（带 HTTP 状态码 + 机器码）。

契约见 docs/P2.7_IDENTITY.md §9.4。所有异常由 ``api/exception_handlers.py`` 中
``IdentityError`` 处理器统一映射为 ``{"detail":..., "code":...}``，且**不含内部细节**。
"""
from __future__ import annotations


class IdentityError(Exception):
    """身份端点错误基类：携带 HTTP 状态码与机器码。"""

    status_code: int = 400
    code: str = "invalid_request"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(detail or self.code)
        self.detail = detail or self.code
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class InvalidRequestError(IdentityError):
    status_code = 400
    code = "invalid_request"


class InvalidPairingCode(IdentityError):
    """配对码无效/过期/不存在（统一措辞，不区分是否存在）。"""

    status_code = 400
    code = "invalid_pairing_code"


class PairingCodeReplayed(IdentityError):
    """配对码已消费（重放/并发）。"""

    status_code = 409
    code = "pairing_code_replayed"


class TooManyAttempts(IdentityError):
    """配对/设备失败尝试超限。"""

    status_code = 429
    code = "too_many_attempts"


class InvalidDeviceCredential(IdentityError):
    """设备凭证不存在/不匹配。"""

    status_code = 401
    code = "invalid_device_credential"


class DeviceRevoked(IdentityError):
    """设备已撤销。"""

    status_code = 401
    code = "device_revoked"


class DeviceExpired(IdentityError):
    """设备凭证过期。"""

    status_code = 401
    code = "device_expired"


class DeviceLocked(IdentityError):
    """设备因失败次数被锁定。"""

    status_code = 403
    code = "device_locked"


class NotAMember(IdentityError):
    """目标组织非该用户 active 成员。"""

    status_code = 403
    code = "not_a_member"


class DeviceNotFound(IdentityError):
    """设备不存在或不属于当前用户。"""

    status_code = 404
    code = "device_not_found"


class DeviceAlreadyRevoked(IdentityError):
    """重复撤销（也可幂等 200）。"""

    status_code = 409
    code = "device_already_revoked"


class IdentityConfigError(IdentityError):
    """身份相关密钥缺失（fail-closed 配置错误，正常启动期已被拦截）。"""

    status_code = 503
    code = "identity_unavailable"
