"""店铺凭证管理 API（P2.8-02）。

端点（前缀 ``/api/v1/stores``）：

- ``POST /{store_id}/credentials``         创建/更新凭证（加密保存；只写不可回读明文）
- ``GET  /{store_id}/credentials``         凭证授权状态（掩码安全视图）
- ``GET  /{store_id}/credentials/expiry``  失效提醒（已过期 / 即将过期 / 是否应刷新）
- ``POST /{store_id}/credentials/test``     测试连接（只读探测 shop.get_shop_info，返回诊断）

安全/合规：
- 认证 + 多租户：``get_tenant_context``（org 仅服务端解析）；写操作需 ``owner``/``admin``。
- **凭证只写不可回读**：请求接收明文 token 加密落库；任何响应仅掩码/状态/到期，绝不含明文。
- 凭证仅经服务端 ``CredentialProvider`` 解引用；Secret 不进日志/响应。
- 真实 Shopee 联调 = **NOT VERIFIED**（无凭证/无网络证据）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.factory import ShopeeClientError
from app.api.schemas.credentials import CredentialUpsertIn
from app.db.session import get_db
from app.security.deps import get_tenant_context, require_role
from app.security.tenant import TenantContext
from app.services.credential_management_service import (
    DEFAULT_EXPIRY_WINDOW_SECONDS,
    CredentialManagementError,
    CredentialManagementService,
)
from app.services.store_authorization_service import StoreNotFoundError

router = APIRouter(prefix="/api/v1/stores", tags=["store-credentials"])

_MAX_EXPIRY_WINDOW = 366 * 24 * 3600


def _svc(ctx: TenantContext, db: Session) -> CredentialManagementService:
    return CredentialManagementService(db, ctx)


@router.post("/{store_id}/credentials")
def upsert_credentials(
    store_id: int,
    body: CredentialUpsertIn,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    """创建/更新店铺凭证（加密保存）。响应仅返回掩码安全视图，不回读明文。"""
    try:
        result = _svc(ctx, db).upsert_credentials(
            store_id,
            access_token=body.access_token,
            refresh_token=body.refresh_token,
            access_expires_in=body.access_expires_in,
            refresh_expires_in=body.refresh_expires_in,
            scopes=body.scopes,
        )
        db.commit()
    except StoreNotFoundError:
        db.rollback()
        raise HTTPException(status_code=404, detail="店铺不存在")
    except CredentialManagementError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    return result


@router.get("/{store_id}/credentials")
def get_credentials(
    store_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """凭证授权状态（仅状态/到期/掩码，无明文）。"""
    try:
        return _svc(ctx, db).get_credential_status(store_id)
    except StoreNotFoundError:
        raise HTTPException(status_code=404, detail="店铺不存在")


@router.get("/{store_id}/credentials/expiry")
def get_credentials_expiry(
    store_id: int,
    within_seconds: int = Query(
        DEFAULT_EXPIRY_WINDOW_SECONDS,
        ge=0,
        le=_MAX_EXPIRY_WINDOW,
        description="临期提醒窗口（秒），默认 24h",
    ),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """凭证失效提醒：已过期 / 即将过期（窗口内）/ 是否应刷新。"""
    try:
        return _svc(ctx, db).get_expiry_status(store_id, within_seconds=within_seconds)
    except StoreNotFoundError:
        raise HTTPException(status_code=404, detail="店铺不存在")


@router.post("/{store_id}/credentials/test")
def test_credentials(
    store_id: int,
    ctx: TenantContext = Depends(require_role("owner", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    """测试连接（只读探测）。返回 request_id/耗时/状态码/平台错误码/限流/Retry-After/Token刷新状态。"""
    try:
        return _svc(ctx, db).test_connection(store_id)
    except StoreNotFoundError:
        raise HTTPException(status_code=404, detail="店铺不存在")
    except CredentialManagementError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ShopeeClientError as exc:
        # Live 配置不完整 / 模式非法：服务端配置问题（fail-closed，绝不静默回退 Mock）。
        raise HTTPException(
            status_code=503,
            detail=f"Shopee 客户端配置不可用（{type(exc).__name__}）",
        )
