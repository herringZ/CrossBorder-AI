"""异常处理器：把安全异常映射为统一 HTTP 状态码。

- AuthenticationError -> 401
- TenantAccessError / AuthorizationError -> 403
"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.adapters.platforms.shopee.exceptions import (
    AuthenticationError as AdapterAuthenticationError,
)
from app.adapters.platforms.shopee.exceptions import (
    CapabilityNotSupportedError,
    CapabilityRequiresApprovalError,
    NotFoundError as AdapterNotFoundError,
)
from app.adapters.platforms.shopee.exceptions import (
    PermissionDeniedError as AdapterPermissionDeniedError,
)
from app.adapters.platforms.shopee.exceptions import (
    RateLimitError as AdapterRateLimitError,
)
from app.adapters.platforms.shopee.exceptions import ShopeeAdapterError
from app.adapters.platforms.shopee.exceptions import (
    TransientError as AdapterTransientError,
)
from app.adapters.platforms.shopee.exceptions import (
    ValidationError as AdapterValidationError,
)
from app.security.approval import ApprovalRequiredError
from app.security.errors import (
    AuditFailedError,
    AuthenticationError,
    AuthorizationError,
)
from app.security.identity_errors import IdentityError
from app.security.membership import OrganizationNotFoundError
from app.security.tenant import TenantAccessError
from app.services.approval_service import InvalidApprovalTransition
from app.services.rate_limit import RateLimitedError, RateLimitUnavailableError
from app.services.shopee_biz_access import (
    BizCredentialUnavailable,
    BizResourceNotFound,
    BizStoreNotAuthorized,
    BizStoreNotFound,
)


def _adapter_error_response(exc: ShopeeAdapterError) -> JSONResponse:
    """把 Adapter 语义异常映射为 HTTP 状态码（优先级从具体到宽泛；无敏感细节）。"""
    if isinstance(exc, CapabilityNotSupportedError):
        status, code = 403, "capability_not_supported"
    elif isinstance(exc, CapabilityRequiresApprovalError):
        status, code = 403, "capability_requires_approval"
    elif isinstance(exc, AdapterPermissionDeniedError):
        status, code = 403, "permission_denied"
    elif isinstance(exc, AdapterAuthenticationError):
        status, code = 401, "credential_invalid"
    elif isinstance(exc, AdapterValidationError):
        status, code = 422, "validation_error"
    elif isinstance(exc, AdapterNotFoundError):
        status, code = 404, "not_found"
    elif isinstance(exc, AdapterRateLimitError):
        status, code = 429, "rate_limited"
    elif isinstance(exc, AdapterTransientError):
        status, code = 503, "upstream_unavailable"
    else:
        status, code = 502, "upstream_error"
    # P2.8-02：保留非敏感诊断 —— request_id（报障用）与 Retry-After（限流退避）。
    headers: dict[str, str] = {}
    if getattr(exc, "request_id", None):
        headers["X-Request-Id"] = str(exc.request_id)
    if isinstance(exc, AdapterRateLimitError) and exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(
        status_code=status,
        content={"detail": exc.message or code, "code": code},
        headers=headers or None,
    )


def register_exception_handlers(app: FastAPI) -> None:
    # P2.11-07：本函数是 main.py 启动期唯一接收 app 的既有关口；在此装配可观测性
    # （HTTP 指标/请求上下文中间件 + Celery 指标接线），避免改动 main.py。
    from app.core.observability import install_observability

    install_observability(app)

    @app.exception_handler(AuthenticationError)
    async def _handle_authentication(
        request: Request, exc: AuthenticationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={"detail": str(exc) or "未认证", "code": "unauthorized"},
        )

    @app.exception_handler(TenantAccessError)
    async def _handle_tenant(
        request: Request, exc: TenantAccessError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"detail": str(exc) or "越权访问", "code": "forbidden"},
        )

    @app.exception_handler(AuthorizationError)
    async def _handle_authorization(
        request: Request, exc: AuthorizationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"detail": str(exc) or "权限不足", "code": "forbidden"},
        )

    @app.exception_handler(ApprovalRequiredError)
    async def _handle_approval_required(
        request: Request, exc: ApprovalRequiredError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"detail": str(exc) or "需要有效审批", "code": "approval_required"},
        )

    @app.exception_handler(InvalidApprovalTransition)
    async def _handle_invalid_transition(
        request: Request, exc: InvalidApprovalTransition
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc) or "非法状态流转", "code": "invalid_transition"},
        )

    @app.exception_handler(OrganizationNotFoundError)
    async def _handle_org_not_found(
        request: Request, exc: OrganizationNotFoundError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": str(exc) or "组织不存在", "code": "organization_not_found"},
        )

    @app.exception_handler(AuditFailedError)
    async def _handle_audit_failed(
        request: Request, exc: AuditFailedError
    ) -> JSONResponse:
        # fail-closed：审计写入失败 -> 503 audit_failed，且未执行 PII 操作
        return JSONResponse(
            status_code=503,
            content={"detail": "审计写入失败，操作已拒绝", "code": "audit_failed"},
        )

    @app.exception_handler(RateLimitedError)
    async def _handle_rate_limited(
        request: Request, exc: RateLimitedError
    ) -> JSONResponse:
        # P2.11-02：429 + Retry-After（客户端退避提示）；附带 limit 便于客户端自节流。
        headers: dict[str, str] = {}
        if getattr(exc, "retry_after", None) is not None:
            headers["Retry-After"] = str(max(0, int(exc.retry_after)))
        content: dict = {"detail": str(exc) or "请求过于频繁", "code": "rate_limited"}
        if getattr(exc, "limit", None) is not None:
            content["limit"] = int(exc.limit)
        return JSONResponse(status_code=429, content=content, headers=headers or None)

    @app.exception_handler(RateLimitUnavailableError)
    async def _handle_rate_limit_unavailable(
        request: Request, exc: RateLimitUnavailableError
    ) -> JSONResponse:
        # 敏感端 / 生产：限流器不可用即拒绝（fail-closed，禁静默退化）。
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc) or "限流服务不可用", "code": "rate_limit_unavailable"},
            headers={"Retry-After": "5"},
        )

    # --- P2.7-001 多租户身份专用错误（契约 §9.4）---
    @app.exception_handler(IdentityError)
    async def _handle_identity_error(
        request: Request, exc: IdentityError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, "code": exc.code},
        )

    # --- P2.6-BIZ 只读业务 API 错误映射 ---
    @app.exception_handler(BizStoreNotFound)
    async def _handle_biz_store_not_found(
        request: Request, exc: BizStoreNotFound
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404, content={"detail": str(exc) or "店铺不存在", "code": "not_found"}
        )

    @app.exception_handler(BizResourceNotFound)
    async def _handle_biz_resource_not_found(
        request: Request, exc: BizResourceNotFound
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404, content={"detail": str(exc) or "资源不存在", "code": "not_found"}
        )

    @app.exception_handler(BizStoreNotAuthorized)
    async def _handle_biz_store_not_authorized(
        request: Request, exc: BizStoreNotAuthorized
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "detail": str(exc) or "店铺未授权", "code": "store_not_authorized",
            },
        )

    @app.exception_handler(BizCredentialUnavailable)
    async def _handle_biz_credential_unavailable(
        request: Request, exc: BizCredentialUnavailable
    ) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={
                "detail": str(exc) or "店铺凭证不可用", "code": "credential_unavailable",
            },
        )

    @app.exception_handler(ShopeeAdapterError)
    async def _handle_shopee_adapter_error(
        request: Request, exc: ShopeeAdapterError
    ) -> JSONResponse:
        return _adapter_error_response(exc)
