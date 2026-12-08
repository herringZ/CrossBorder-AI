"""FastAPI 应用入口。

模块化单体后端根应用。阶段 0/1：根路由、/health、统一认证与多租户隔离、店铺只读 API。

P2.12：
- **SEC-M-02** 生产（APP_ENV=production|prod）关闭交互式 API 文档
  （``docs_url`` / ``redoc_url`` / ``openapi_url`` 均为 None）；非生产保留（便于联调）。
- **SEC-M-03** 启动期 fail-closed 校验 LLM 配额后端：生产且启用成本台账时
  ``LLM_QUOTA_BACKEND`` 必须为 redis，否则拒绝启动（不在生产静默使用进程内配额）。

为便于测试，``create_app(settings)`` 可注入确定性 Settings 构建应用；模块级
``app = create_app()`` 保持既有 ``from app.main import app`` 用法不变。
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
from app.api.platform_app_credentials import router as platform_app_credentials_router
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
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.redaction import install_secret_redaction
from app.core.security_checks import validate_security_configuration
from app.middleware.auth import AuthMiddleware

settings = get_settings()
configure_logging("DEBUG" if settings.debug else "INFO")

_PROD_ENVS = {"production", "prod"}


def _is_production(app_settings: Settings) -> bool:
    return str(getattr(app_settings, "app_env", "") or "").strip().lower() in _PROD_ENVS


def docs_urls_for(app_settings: Settings) -> dict[str, str | None]:
    """SEC-M-02：生产关闭 API 文档；非生产开启（返回 FastAPI 文档 URL 配置）。"""
    if _is_production(app_settings):
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动期：fail-closed 校验关键密钥 + LLM 配额后端；刷新日志脱敏密钥。

    读取进程级配置 ``get_settings()``（lru_cache）；测试会通过 ``cache_clear()`` +
    环境变量注入生产/测试配置，故这里必须取 fresh 值而非 import 期快照。
    """
    current = get_settings()
    install_secret_redaction(settings=current)
    validate_security_configuration(current)
    # SEC-M-03：生产且启用成本台账时，LLM 配额后端必须为 redis（否则拒绝启动）。
    from app.ai.cost_ledger import validate_quota_backend

    validate_quota_backend(current)
    yield


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """构建 FastAPI 应用（可注入 Settings 便于测试；默认取进程级配置）。"""
    app_settings = app_settings or get_settings()
    application = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description="CrossBorder AI 后端服务（阶段 0/1：认证中间件与多租户隔离）",
        lifespan=lifespan,
        **docs_urls_for(app_settings),
    )
    application.state.settings = app_settings

    # 统一安全：异常映射（401/403）+ 认证中间件（注入 TenantContext）
    register_exception_handlers(application)
    application.add_middleware(AuthMiddleware)

    application.include_router(health_router)
    application.include_router(authz_router)
    application.include_router(auth_router)
    application.include_router(organizations_router)
    application.include_router(identity_router)
    application.include_router(stores_router)
    application.include_router(store_lifecycle_router)
    application.include_router(credentials_router)
    application.include_router(platform_app_credentials_router)
    application.include_router(products_router)
    application.include_router(orders_router)
    application.include_router(inventory_router)
    application.include_router(approvals_router)
    application.include_router(oauth_router)
    application.include_router(sync_router)
    application.include_router(stats_router)
    application.include_router(analytics_router)
    application.include_router(pii_router)
    application.include_router(ai_provider_router)
    application.include_router(agent_router)
    application.include_router(operation_suggestions_router)
    application.include_router(operation_reports_router)

    @application.get("/", tags=["meta"])
    def root() -> dict:
        return {
            "service": app_settings.app_name,
            "version": app_settings.app_version,
            "environment": app_settings.app_env,
            "docs": application.docs_url,
            "health": "/health",
        }

    return application


app = create_app(settings)
