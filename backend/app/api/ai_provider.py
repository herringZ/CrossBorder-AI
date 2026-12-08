"""P2.10-01 LLM Provider 管理 API（测试连接 / 启用禁用 / 按组织用量与成本）。

端点（前缀 ``/api/v1/ai``，全部需认证；写操作需 owner/admin）：

- ``GET  /ai/providers``                provider 列表（**平台管理员 + 最小暴露**；REV-AI-04）+ 全局开关
- ``POST /ai/providers/{name}/test``    测试连接（只读探测，返回非敏感诊断）
- ``POST /ai/providers/{name}/enabled`` 启用/禁用某个 provider
- ``GET  /ai/usage``                    当前组织 LLM 调用量 / token / 成本估算 / 平均耗时

REV-AI-04（P2.10 安全审查）：``GET /ai/providers`` 原为**任意认证成员**可读全局 ``base_url``/
``model``/``api_key_masked`` 等信息面过大的问题。修复为：
1) **平台管理员**限定（与 test/enabled 一致，生产未配置管理员时 fail-closed 403）；
2) **最小暴露**：仅返回非敏感字段（name/provider_type/enabled/available/default/has_api_key），
   **不含** base_url（内部端点拓扑）、model、api_key_masked（密钥末4位）与成本单价。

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
from sqlalchemy.orm import Session

from app.ai.errors import LLMError, LLMUnavailableError
from app.ai.registry import ProviderRegistry, get_provider_registry, get_usage_ledger
from app.ai.usage import UsageLedger
from app.db.session import get_db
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


# REV-AI-04：provider 列表「最小暴露」字段白名单。
# 仅暴露非敏感的运行态信息；**不**返回 base_url（内部端点拓扑）、model、
# api_key_masked（密钥末 4 位，仍属信息泄漏面）与成本单价等内部/敏感字段。
_MINIMAL_PROVIDER_FIELDS = (
    "name",
    "provider_type",
    "enabled",
    "available",
    "default",
    "has_api_key",
)


def _minimal_provider_view(view: dict) -> dict:
    """把 ``registry.list_providers()`` 的安全视图裁剪为最小暴露字段白名单。"""
    return {key: view.get(key) for key in _MINIMAL_PROVIDER_FIELDS if key in view}


@router.get("/providers")
def list_providers(
    ctx: TenantContext = Depends(get_tenant_context),
    registry: ProviderRegistry = Depends(get_provider_registry),
) -> dict:
    """列出 provider（**平台管理员 + 最小暴露**；REV-AI-04）与全局 AI 开关状态。

    - 仅**平台管理员**（或非生产环境）可读：LLM Provider 为部署级全局配置，
      生产未配置 ``AI_PLATFORM_ADMIN_USER_IDS`` 时 fail-closed 403（不向普通成员暴露）。
    - **最小暴露**：只返回 name/provider_type/enabled/available/default/has_api_key；
      绝不返回 base_url（内部端点拓扑）、model、api_key_masked（密钥末 4 位）、成本单价。
    """
    _require_platform_admin(ctx)
    return {
        "global_enabled": registry.global_enabled,
        "default_provider": registry.default_name,
        "providers": [_minimal_provider_view(v) for v in registry.list_providers()],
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


@router.get("/usage/ledger")
def get_ledger_usage(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """P2.11-03：组织 LLM 成本**持久化台账**（MySQL ``llm_usage_ledger``）聚合（权威账本）。

    与内存 ``/usage`` 的区别：本端点从 MySQL 台账聚合（跨进程/跨实例一致），
    并区分 ``usage_source``（provider 真实 usage / estimated / none）。
    """
    from app.ai.cost_ledger import CostLedger, InMemoryQuotaStore

    ledger = CostLedger(db, quota_store=InMemoryQuotaStore(), autocommit=False)
    try:
        summary = ledger.summary(ctx.organization_id)
    except Exception as exc:  # noqa: BLE001 - 表未迁移等场景给出可诊断信息（不 500）
        raise HTTPException(
            status_code=503,
            detail={"code": "ledger_unavailable", "reason": type(exc).__name__},
        ) from exc
    return {"organization_id": ctx.organization_id, "source": "mysql_ledger", **summary}


@router.get("/quota")
def get_quota(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """P2.11-03：组织 LLM 日/月成本配额实时占用（Redis 原子配额）。

    未启用台账（``LLM_COST_LEDGER_ENABLED`` 未设置）时返回 ``enabled=false``，
    ``realtime`` 标注为 NOT VERIFIED（无 Redis 环境无法真跑）。
    """
    from app.ai.cost_ledger import build_cost_ledger

    ledger = build_cost_ledger(db, autocommit=False)
    if ledger is None:
        return {
            "organization_id": ctx.organization_id,
            "enabled": False,
            "note": "LLM_COST_LEDGER_ENABLED 未启用；无 Redis 时实时配额 NOT VERIFIED",
        }
    try:
        status = ledger.quota_status(ctx.organization_id)
    except Exception as exc:  # noqa: BLE001 - Redis 不可用等
        raise HTTPException(
            status_code=503,
            detail={"code": "quota_unavailable", "reason": type(exc).__name__},
        ) from exc
    return {"organization_id": ctx.organization_id, "enabled": True, **status.to_dict()}


__all__ = ["router"]
