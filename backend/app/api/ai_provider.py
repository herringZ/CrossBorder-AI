"""P2.10-01 LLM Provider 管理 API（测试连接 / 启用禁用 / 按组织用量与成本）。

端点（前缀 ``/api/v1/ai``，全部需认证；写操作需 owner/admin）：

- ``GET  /ai/providers``                provider 列表（**掩码安全视图**，无明文密钥）+ 全局开关
- ``POST /ai/providers/{name}/test``    测试连接（只读探测，返回非敏感诊断）
- ``POST /ai/providers/{name}/enabled`` 启用/禁用某个 provider
- ``GET  /ai/usage``                    当前组织 LLM 调用量 / token / 成本估算 / 平均耗时

安全/合规：
- 认证 + 多租户：``get_tenant_context``（org 仅服务端解析，绝不信任客户端 org）；
- 响应**绝不含明文 API Key**（仅 ``api_key_masked``），也不含 Prompt/响应正文；
- 供应商错误不原样暴露（``test`` 仅返回安全 ``error_code``/安全消息）；
- 只读业务：本 API 不触发任何平台写操作；仅管理 AI provider 运行时开关与观测用量。

说明：本路由器为 AI provider 运行时的管理面；集成到主应用（``app/main.py`` include_router）
由后续 AI 工作台/Agent Runtime 任务接线（避免跨任务文件冲突）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.ai.errors import LLMError, LLMUnavailableError
from app.ai.registry import ProviderRegistry, get_provider_registry, get_usage_ledger
from app.ai.usage import UsageLedger
from app.security.deps import get_tenant_context, require_role
from app.security.tenant import TenantContext
from app.services.rate_limit import ai_rate_limit

router = APIRouter(prefix="/api/v1/ai", tags=["ai-provider"])


def _require_platform_admin(ctx: TenantContext) -> None:
    """REV-AI-03：LLM Provider 是部署级全局配置，管理（test/enabled）需**平台管理员**，
    不按单一租户 owner/admin 授权（防任一租户跨租户关停 provider 或用平台密钥触发真实调用）。
    未配置平台管理员时：生产 fail-closed(403)；非生产允许（本地/测试）。
    """
    from app.core.config import get_settings

    s = get_settings()
    raw = (getattr(s, "ai_platform_admin_user_ids", "") or "").replace(";", ",")
    allowed = {int(x) for x in raw.split(",") if x.strip().isdigit()}
    prod = str(getattr(s, "app_env", "")).strip().lower() in ("production", "prod")
    if ctx.user_id is not None and ctx.user_id in allowed:
        return
    if prod or allowed:
        raise HTTPException(status_code=403, detail="需要平台管理员权限（LLM Provider 为全局配置）")
    # 非生产且未配置平台管理员 → 允许（本地/测试）


class ProviderToggleIn(BaseModel):
    """启用/禁用开关请求体。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


@router.get("/providers")
def list_providers(
    ctx: TenantContext = Depends(get_tenant_context),
    registry: ProviderRegistry = Depends(get_provider_registry),
) -> dict:
    """列出 provider（无明文密钥）与全局 AI 开关状态。"""
    return {
        "global_enabled": registry.global_enabled,
        "default_provider": registry.default_name,
        "providers": registry.list_providers(),
    }


@router.post("/providers/{name}/test")
def test_provider(
    name: str,
    ctx: TenantContext = Depends(get_tenant_context),
    registry: ProviderRegistry = Depends(get_provider_registry),
) -> dict:
    """测试连接（只读探测；返回非敏感诊断，供应商错误不原样暴露）。"""
    _require_platform_admin(ctx)
    # P2.10-11：测试连接会触发一次真实上游 LLM 调用，按 org+user 限流（超限 429）。
    ai_rate_limit(organization_id=ctx.organization_id, user_id=ctx.user_id, scope="ai_provider:test")
    provider = registry.peek(name)
    if provider is None:
        raise HTTPException(status_code=404, detail="provider 不存在")
    result = provider.test_connection()
    # 额外附加掩码信息，确保不含明文密钥
    result["api_key_masked"] = provider.config.masked_api_key()
    return result


@router.post("/providers/{name}/enabled")
def set_provider_enabled(
    name: str,
    body: ProviderToggleIn,
    ctx: TenantContext = Depends(get_tenant_context),
    registry: ProviderRegistry = Depends(get_provider_registry),
) -> dict:
    """启用/禁用指定 provider（运行时切换）。"""
    _require_platform_admin(ctx)
    if not registry.set_enabled(name, body.enabled):
        raise HTTPException(status_code=404, detail="provider 不存在")
    view = registry.peek(name).config.to_safe_dict()  # type: ignore[union-attr]
    return {"name": name, "enabled": bool(body.enabled), "provider": view}


@router.get("/usage")
def get_usage(
    ctx: TenantContext = Depends(get_tenant_context),
    ledger: UsageLedger = Depends(get_usage_ledger),
) -> dict:
    """当前组织 LLM 用量与成本估算（按 provider 细分）。"""
    summary = ledger.summary(ctx.organization_id)
    return {"organization_id": ctx.organization_id, **summary}


__all__ = ["router"]
