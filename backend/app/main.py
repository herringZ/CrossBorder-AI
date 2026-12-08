"""FastAPI 应用入口。

模块化单体后端根应用。阶段 0/1：根路由、/health、统一认证与多租户隔离、店铺只读 API。
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.agent import router as agent_router
from app.api.ai_provider import router as ai_provider_router
from app.api.analytics import router as analytics_router
from app.api.approvals import router as approvals_router
from app.api.auth import router as auth_router
from app.api.authz import router as authz_router
from app.api.credentials import router as credentials_router
from app.api.exception_handlers import register_exception_handlers
from app.api.health import router as health_router
from app.api.identity import router as identity_router
from app.api.inventory import router as inventory_router
from app.api.oauth import router as oauth_router
from app.api.operation_reports import router as operation_reports_router
from app.api.operation_suggestions import router as operation_suggestions_router
from app.api.orders import router as orders_router
from app.api.organizations import router as organizations_router
from app.api.pii import router as pii_router
from app.api.products import router as products_router
from app.api.store_lifecycle import router as store_lifecycle_router
from app.api.stores import router as stores_router
from app.api.sync import router as sync_router
from app.api.stats import router as stats_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.redaction import install_secret_redaction
from app.core.security_checks import validate_security_configuration
from app.middleware.auth import AuthMiddleware

settings = get_settings()
configure_logging("DEBUG" if settings.debug else "INFO")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动期：fail-closed 校验关键密钥；刷新日志脱敏密钥。"""
    current = get_settings()
    install_secret_redaction(settings=current)
    validate_security_configuration(current)
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="CrossBorder AI 后端服务（阶段 0/1：认证中间件与多租户隔离）",
    lifespan=lifespan,
)

# 统一安全：异常映射（401/403）+ 认证中间件（注入 TenantContext）
register_exception_handlers(app)
app.add_middleware(AuthMiddleware)

app.include_router(health_router)
app.include_router(authz_router)
app.include_router(auth_router)
app.include_router(organizations_router)
app.include_router(identity_router)
app.include_router(stores_router)
app.include_router(store_lifecycle_router)
app.include_router(credentials_router)
app.include_router(products_router)
app.include_router(orders_router)
app.include_router(inventory_router)
app.include_router(approvals_router)
app.include_router(oauth_router)
app.include_router(sync_router)
app.include_router(stats_router)
app.include_router(analytics_router)
app.include_router(pii_router)
app.include_router(ai_provider_router)
app.include_router(agent_router)
app.include_router(operation_suggestions_router)
app.include_router(operation_reports_router)


@app.get("/", tags=["meta"])
def root() -> dict:
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
        "docs": "/docs",
        "health": "/health",
    }
