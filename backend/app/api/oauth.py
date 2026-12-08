"""OAuth HTTP 路由（P2.6-002-04，Platform）。

将既有 `platform/crossborder_oauth/**` 安全能力接入 FastAPI：
- ``GET /api/v1/oauth/authorize``：生成一次性 state（绑定 user+org，**只存 Hash**），返回
  ``{authorize_url, state}``——**不返回任何 Token**。
- ``GET /api/v1/oauth/callback``：构造 TokenExchanger（生产真实 Adapter / 非生产 Mock）→ 校验 state
  （一次性/未过期/绑定一致）→ code 一次性 → code exchange → 用 P2.6-002-03
  ``PlatformCredentialService`` **加密保存 Token** → 绑定/更新 Store → 返回 ``{store_id, status, mock}``。
- ``GET /api/v1/oauth/status``：授权过程状态。

安全/合规（对应契约 §0/§4/§7）：
- 回调域名白名单校验；state/code 防重放（复用 crossborder_oauth）。
- 任何响应/日志**不含明文 Token/Secret**；错误信息不泄露内部细节。
- **生产 fail-closed**：回调按环境构造真实 ``RealShopeeTokenExchanger``；缺 ``SHOPEE_PARTNER_ID`` /
  ``SHOPEE_PARTNER_KEY`` 或环境非法 → **503**（绝不静默回退 Mock）。非生产默认 Mock 并带
  ``"mock": true`` 明示。
- 真实 Shopee OAuth = **NOT VERIFIED**（无凭证不联调；adapter 已按官方协议实现）。
"""
from __future__ import annotations

import os
import re
import sys
import datetime as _dt
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.enums import (
    AccountStatus,
    AccountType,
    OAuthStateStatus,
    Platform,
    ShopType,
    StoreStatus,
)
from app.models.oauth import OAuthState
from app.models.platform import PlatformAccount
from app.models.store import Store
from app.security.deps import get_tenant_context
from app.security.tenant import TenantContext
from app.services.platform_credential_service import PlatformCredentialService

# --- 复用 platform/crossborder_oauth（把 platform/ 目录加入 sys.path，import 包名 crossborder_oauth）---
_REPO_ROOT = Path(__file__).resolve().parents[3]
_PLATFORM_DIR = _REPO_ROOT / "platform"
if _PLATFORM_DIR.is_dir() and str(_PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(_PLATFORM_DIR))

from crossborder_oauth.code_store import (  # noqa: E402
    InMemoryCodeConsumptionStore,
    RedisCodeConsumptionStore,
    hash_code,
)
from crossborder_oauth.config import OAuthSecurityConfig  # noqa: E402
from crossborder_oauth.errors import (  # noqa: E402
    CodeReplayError,
    InvalidStateError,
    RedirectUriError,
    StateConsumedError,
    StateExpiredError,
    TokenExchangeError,
)
from crossborder_oauth.exchange_factory import (  # noqa: E402
    TokenExchangerConfigError,
    build_token_exchanger,
)
from crossborder_oauth.redirect import validate_redirect_uri  # noqa: E402
from crossborder_oauth.state import OAuthStateService, build_authorize_url, hash_state  # noqa: E402

router = APIRouter(prefix="/api/v1/oauth", tags=["oauth"])

# code 一次性消费存储（防同码重放，纵深防御；Shopee 侧 code 本身一次性为主防线）。
# - 默认：进程级 InMemoryCodeConsumptionStore（单实例/测试）。
# - 生产多实例：设置 ``PLATFORM_OAUTH_CODE_STORE_BACKEND=redis`` 使用共享 RedisCodeConsumptionStore，
#   使不同实例共享去重（Redis SETNX EX）。真实 Redis 真跑 = NOT VERIFIED（无 Redis 环境不伪造）。
_CODE_STORE = InMemoryCodeConsumptionStore()
_REDIS_CODE_STORE = None


def _code_consumption_store():
    """选择 code 一次性消费存储：默认进程内；显式配置 redis 时用共享去重（构建失败回退进程内）。"""
    backend = (os.environ.get("PLATFORM_OAUTH_CODE_STORE_BACKEND") or "memory").strip().lower()
    if backend == "redis":
        global _REDIS_CODE_STORE
        if _REDIS_CODE_STORE is None:
            try:
                from app.redis_client import get_redis

                _REDIS_CODE_STORE = RedisCodeConsumptionStore(get_redis())
            except Exception:  # noqa: BLE001 - Redis 不可用回退进程内（不多实例共享，但不下线回调）
                return _CODE_STORE
        return _REDIS_CODE_STORE
    return _CODE_STORE


def _config() -> OAuthSecurityConfig:
    return OAuthSecurityConfig.from_env()


def _build_exchanger():
    """构造 TokenExchanger（Mock/Live 由环境与设置决定；生产 fail-closed）。

    - 非生产且未显式配置：默认 Mock（NOT VERIFIED，仅测试/显式开发）。
    - 生产：默认真实 Adapter；缺 ``SHOPEE_PARTNER_ID`` / ``SHOPEE_PARTNER_KEY`` 或环境非法
      直接抛 ``TokenExchangerConfigError``（**绝不静默回退 Mock**）。
    测试可 monkeypatch 本函数注入受控 exchanger。
    """
    return build_token_exchanger()


def _resolve_app_credentials(db: Session, ctx: TenantContext):
    """P2.13 凭证产品化：从数据库解析本组织的应用凭证 (partner_id, partner_key)。

    未配置 -> None（由调用方回退到环境变量，保持既有行为）。
    """
    try:
        from app.services.platform_app_credential_service import (
            PlatformApplicationCredentialService as _PAC,
        )

        return _PAC(db, ctx).resolve()
    except Exception:  # noqa: BLE001 - 解析失败视为未配置，回退环境
        return None


def _build_exchanger_for_org(db: Session, ctx: TenantContext):
    """优先使用数据库产品化的应用凭证构造真实兑换器；未配置则回退到环境（既有行为）。

    生产 fail-closed 语义沿用 ``build_token_exchanger``。
    """
    creds = _resolve_app_credentials(db, ctx)
    if creds and creds[0] and creds[1]:
        from crossborder_oauth.exchange_factory import (
            TokenExchangerConfigError as _CfgErr,
        )
        from crossborder_oauth.real_exchange import RealShopeeTokenExchanger

        try:
            from app.adapters.platforms.shopee.factory import build_live_config

            api_config = build_live_config(get_settings())
        except Exception as exc:  # noqa: BLE001 - 配置不完整 -> fail-closed
            raise _CfgErr(f"应用凭证已配置但 API 环境不完整: {type(exc).__name__}") from exc
        return RealShopeeTokenExchanger(
            partner_id=creds[0], partner_key=creds[1], api_config=api_config
        )
    return _build_exchanger()


def _binding(ctx: TenantContext) -> str:
    """state 绑定的会话标识：绑定 user + org（服务端派生，非客户端传入）。"""
    return f"user:{ctx.user_id}:org:{ctx.organization_id}"


def _default_redirect_uri() -> str | None:
    return os.environ.get("PLATFORM_OAUTH_REDIRECT_URI") or None


def _err(status: int, code: str, detail: str) -> JSONResponse:
    # 统一错误结构；detail 不含敏感信息/内部细节
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _normalize_scopes(raw) -> str | None:
    """规范化授权 scope 快照（P2.12.2 TASK-01）。

    接受 ``None`` / ``str`` / ``list[str]``（如 token 响应 ``scope``、回调 ``scope`` 参数）。
    按逗号或任意空白切分、去重并保序、以逗号连接（与 ``PlatformCredential.scopes`` 约定一致：
    逗号分隔，如 ``product,order``；读取侧 ``parse_permissions`` 同时兼容空格/逗号）。
    空值/仅分隔符 -> ``None``（**不伪造**：无 scope 来源时保持 fail-closed 空集，绝不默认放权）。
    """
    if raw is None:
        return None
    if isinstance(raw, (list, tuple, set, frozenset)):
        parts = [str(p) for p in raw]
    else:
        parts = re.split(r"[,\s]+", str(raw))
    seen: list[str] = []
    for part in parts:
        token = part.strip()
        if token and token not in seen:
            seen.append(token)
    return ",".join(seen) if seen else None


def _resolve_shop_profile(shop_id: str) -> tuple[ShopType, str | None]:
    """解析店铺经营形态/merchant_id。

    真实实现应调用官方 ``v2.shop.get_shop_info``（is_cb/region/merchant_id）——**当前无授权，
    NOT VERIFIED**；此处 Mock 一律返回 UNKNOWN / None（契约：取不到则 UNKNOWN，禁止猜测）。
    """
    return ShopType.UNKNOWN, None


def _resolve_bound_shop_id(requested_shop_id, pair) -> tuple[str | None, str | None]:
    """解析并校验用于绑定 Store 的 shop_id（防把 token 绑到错误店铺）。

    - **权威优先**：优先采用 Shopee 兑换结果里的 ``shop_id``（真实 token/get 返回），
      仅在缺失时才回落到客户端回传的 ``shop_id`` 或兑换结果的 ``external_account_id``。
    - **一致性校验（纵深防御）**：当客户端回传 ``shop_id`` 与兑换结果的权威 ``shop_id``
      同时存在且不一致时 -> 返回错误码 ``shop_id_mismatch``，不落库。
    返回 ``(resolved_shop_id, error_code_or_None)``。
    """
    authoritative = getattr(pair, "shop_id", None)
    external = getattr(pair, "external_account_id", None)
    if requested_shop_id and authoritative and str(requested_shop_id) != str(authoritative):
        return None, "shop_id_mismatch"
    resolved = requested_shop_id or authoritative or external
    return (str(resolved) if resolved is not None else None), None


def _get_or_create_store(db: Session, ctx: TenantContext, shop_id: str) -> Store:
    store = db.execute(
        select(Store).where(
            Store.organization_id == ctx.organization_id,
            Store.platform == Platform.SHOPEE,
            Store.external_store_id == shop_id,
        )
    ).scalar_one_or_none()
    if store is None:
        store = Store(
            organization_id=ctx.organization_id,
            platform=Platform.SHOPEE,
            name=f"Shopee {shop_id}",
            external_store_id=shop_id,
            status=StoreStatus.UNAUTHORIZED,
        )
        db.add(store)
        db.flush()
    return store


def _get_or_create_account(db: Session, ctx: TenantContext, store: Store, shop_id: str) -> PlatformAccount:
    account = db.execute(
        select(PlatformAccount).where(
            PlatformAccount.organization_id == ctx.organization_id,
            PlatformAccount.platform == Platform.SHOPEE,
            PlatformAccount.external_account_id == shop_id,
        )
    ).scalar_one_or_none()
    if account is None:
        account = PlatformAccount(
            organization_id=ctx.organization_id,
            store_id=store.id,
            platform=Platform.SHOPEE,
            account_type=AccountType.SHOP,
            external_account_id=shop_id,
            status=AccountStatus.CONNECTED,
        )
        db.add(account)
        db.flush()
    elif account.store_id is None:
        account.store_id = store.id
    return account


def _mark_store_authorized(
    db: Session, ctx: TenantContext, store: Store, shop_type: ShopType, merchant_id: str | None
) -> Store:
    from app.services.store_authorization_service import StoreAuthorizationService as _SAS

    svc = _SAS(db, ctx)
    current = store.status.value if hasattr(store.status, "value") else str(store.status)
    if current != StoreStatus.AUTHORIZED.value:
        if current != StoreStatus.AUTHORIZING.value:
            svc.begin_authorization(store.id)  # -> AUTHORIZING
        svc.mark_authorized(store.id, merchant_id=merchant_id, shop_type=shop_type)
    else:
        # 已授权：仅按解析结果回填，不重复非法流转
        if merchant_id is not None:
            store.merchant_id = merchant_id
        store.shop_type = shop_type
        db.flush()
    return store


@router.get("/authorize")
def authorize(
    redirect_uri: str | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """生成一次性 state，返回授权链接与 state（不含任何 Token）。"""
    config = _config()
    redirect = redirect_uri or _default_redirect_uri()
    if not redirect:
        return _err(400, "missing_redirect_uri", "缺少回调地址或未配置默认回调")

    settings = get_settings()
    app_cred = _resolve_app_credentials(db, ctx)
    partner_id_raw = app_cred[0] if (app_cred and app_cred[0]) else settings.shopee_partner_id
    if not partner_id_raw:
        return _err(400, "config_missing", "平台 Partner ID 未配置")
    try:
        partner_id = int(partner_id_raw)
    except (TypeError, ValueError):
        return _err(400, "config_invalid", "平台 Partner ID 配置非法")

    service = OAuthStateService(config)
    try:
        raw_state, _record = service.create(db, ctx, redirect, _binding(ctx))
    except RedirectUriError:
        return _err(400, "invalid_redirect_uri", "回调地址不在白名单")
    except InvalidStateError:
        return _err(400, "invalid_request", "无法创建授权状态")

    authorize_url = build_authorize_url(
        partner_id=partner_id,
        auth_type="seller",
        redirect_uri=redirect,
        raw_state=raw_state,
        base_url=os.environ.get("PLATFORM_OAUTH_AUTHORIZE_BASE", "https://open.shopee.com/auth"),
    )
    return {"authorize_url": authorize_url, "state": raw_state}


@router.get("/callback")
def callback(
    code: str,
    state: str,
    shop_id: str | None = None,
    main_account_id: str | None = None,
    scope: str | None = None,
    scopes: str | None = None,
    redirect_uri: str | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """OAuth 回调：校验 state → 兑换 code（真实 Adapter/Mock）→ 加密保存 Token → 绑定/更新 Store。

    **P2.12.2 TASK-01（D-06 遗留）**：授权 scope 快照写入 ``PlatformCredential.scopes``
    （供能力判定/审计）。scope 来源优先级：① token/授权响应里的 ``scope``/``scopes`` 字段
    （经 ``getattr(pair, "scopes", None)`` 提取，真实适配器提供时即生效）；② 回调查询参数
    ``scope``（部分 OAuth 提供方在重定向时回带授权 scope，空格/逗号分隔均可）。均缺失 -> 不写入
    （保持 fail-closed 空快照，绝不默认放权）。

    **生产 fail-closed**：兑换器构造失败（缺配置/环境非法）→ 503，绝不回退 Mock；
    在消费 state / code 之前完成构造，避免误配置烧毁一次性 state/code。
    """
    config = _config()

    # 0) 构造兑换器（生产 fail-closed；缺配置直接 503，绝不静默回退 Mock）
    try:
        exchanger = _build_exchanger_for_org(db, ctx)
    except TokenExchangerConfigError:
        return _err(503, "exchange_not_configured", "真实平台 OAuth 未配置或配置不完整（fail-closed）")

    # 回调域名白名单（若显式提供 redirect_uri 则校验；授权时已校验绑定的 redirect）
    if redirect_uri is not None:
        try:
            validate_redirect_uri(redirect_uri, config)
        except RedirectUriError:
            return _err(400, "invalid_redirect_uri", "回调地址不在白名单")

    service = OAuthStateService(config)
    try:
        record = service.consume(
            db, ctx, state, _binding(ctx),
            callback_redirect_uri=redirect_uri,
        )
    except InvalidStateError:
        return _err(400, "invalid_state", "state 非法或与会话不匹配")
    except StateExpiredError:
        return _err(400, "state_expired", "state 已过期")
    except StateConsumedError:
        return _err(409, "state_replayed", "state 已被使用（疑似重放）")
    except RedirectUriError:
        return _err(400, "invalid_redirect_uri", "回调地址与授权绑定不一致")

    # code 一次性（防重放）。存储可配置（默认进程内；生产多实例可置 redis 共享去重）。
    try:
        consumed = _code_consumption_store().try_consume(hash_code(code))
    except Exception:  # noqa: BLE001 - 去重存储不可用：Shopee 侧 code 一次性仍是主防线，不阻断合法回调
        consumed = True
    if not consumed:
        return _err(409, "code_replayed", "authorization code 已被使用")

    # 兑换 code（真实 Adapter 联网；非生产默认 Mock = NOT VERIFIED）
    try:
        pair = exchanger.exchange_code(
            code,
            redirect_uri or record.redirect_uri or "",
            shop_id=shop_id,
            main_account_id=main_account_id,
        )
    except TokenExchangeError as exc:  # 下游错误 -> 502，不泄露细节/不泄露 token
        return _err(502, "exchange_failed", f"code 兑换失败: {type(exc).__name__}")

    resolved_shop_id, shop_err = _resolve_bound_shop_id(shop_id, pair)
    if shop_err:
        # 客户端 shop_id 与兑换结果的权威 shop_id 不一致 -> 拒绝（防 token 绑定错误店铺）
        return _err(400, shop_err, "shop_id 与授权兑换结果不一致")
    if not resolved_shop_id:
        return _err(400, "missing_shop_id", "无法确定 shop_id")

    shop_type, merchant_id = _resolve_shop_profile(str(resolved_shop_id))

    # 授权 scope 快照：token/授权响应（pair.scopes）优先，其次回调 scope 参数；均缺失则 None（fail-closed）。
    granted_scopes = _normalize_scopes(getattr(pair, "scopes", None) or scope or scopes)

    try:
        store = _get_or_create_store(db, ctx, str(resolved_shop_id))
        account = _get_or_create_account(db, ctx, store, str(resolved_shop_id))
        # 加密保存 Token（P2.6-002-03 service；库内密文，DTO/响应无明文）
        PlatformCredentialService(db, ctx).save_tokens(
            account.id,
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            access_expires_in=pair.access_expires_in,
            refresh_expires_in=pair.refresh_expires_in,
            scopes=granted_scopes,
        )
        _mark_store_authorized(db, ctx, store, shop_type, merchant_id)
        # P2.13 回填店铺授权概要（拿到店铺表即可见授权方式/状态/过期；token 密文在 PlatformCredential）
        store.auth_method = "oauth"
        store.auth_status = "authorized"
        store.token_status = "valid"
        try:
            _exp = getattr(pair, "access_expires_in", None)
            if _exp:
                store.token_expires_at = _dt.datetime.utcnow() + _dt.timedelta(seconds=int(_exp))
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    except Exception as exc:  # noqa: BLE001 - 统一 502，避免泄露内部细节
        db.rollback()
        return _err(502, "persist_failed", f"保存授权结果失败: {type(exc).__name__}")

    return {
        "store_id": store.id,
        "status": store.status.value if hasattr(store.status, "value") else str(store.status),
        "mock": bool(getattr(exchanger, "is_mock", False)),  # 真实接入为 False；Mock 明示 True
    }


@router.get("/status")
def oauth_status(
    state: str,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
) -> dict:
    """查询授权过程状态（仅返回状态，不含敏感信息）。"""
    config = _config()
    h = hash_state(state, _binding(ctx), config.state_secret)
    record = db.execute(
        select(OAuthState).where(
            OAuthState.organization_id == ctx.organization_id,
            OAuthState.state_token_hash == h,
        )
    ).scalar_one_or_none()
    if record is None:
        return _err(404, "state_not_found", "state 不存在")
    status = record.status.value if hasattr(record.status, "value") else str(record.status)
    return {
        "state_status": status,
        "authorized": status == OAuthStateStatus.CONSUMED.value,
        "expires_at": record.expires_at.isoformat() if record.expires_at else None,
    }
