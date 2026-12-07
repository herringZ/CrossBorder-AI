"""CrossBorder AI MCP — 只读业务工具（P2.6-006 → P2.7-001 用户级身份 → P2.8-06 同步查询/受控触发）。

暴露**只读**业务工具 + **只读同步**查询/受控触发工具，全部经 ``BizApiClient`` 调用后端
**只读业务 REST API**（复用业务 Service 层，MCP 不直连 DB、不自带业务逻辑）：

    list_stores      列出当前认证用户的店铺
    list_products    列出店铺商品（分页/状态/ID/关键词过滤）
    get_product      商品详情
    list_orders      列出订单（时间窗 ≤15 天；买家 PII 默认脱敏）
    get_order        订单详情（买家 PII 默认脱敏）
    get_inventory    库存详情（按 item_id，可选 model_id）
    list_sync_tasks  列出当前用户组织的同步任务（只读；P2.8-06）
    get_sync_task    同步任务详情（进度/结果/错误/时间；只读；P2.8-06）
    trigger_sync     **受控只读同步触发**（仅 products/orders/inventory；平台侧只读；P2.8-06）

P2.7-001 身份（关键变更，见 docs/P2.7_IDENTITY.md §7）：
- **用户身份来自设备凭证**：每次 ``tools/call`` 的 HTTP 请求头 ``Authorization: Bearer <device_credential>``
  （由 MCP Python SDK 的 ``Context.headers`` 提供）。工具用 ``server.identity.IdentityTokenProvider``
  把设备凭证换成**短期用户 JWT**，再以 ``Bearer <user JWT>`` 调后端业务 API。
- **工具签名无 org/user_id/device_id 参数**（并入自动化测试断言）；org 由后端 SEC-1 依用户 JWT
  的 ``sub`` 实时解析；Agent 传的任何 org 参数**一律无效**（schema 不含该参数）。
- **fail-closed**：无有效设备凭证 / 凭证无效-撤销-过期-锁定 / 身份服务不可达 -> 结构化错误，
  绝不匿名或回退固定 org。
- **数据最小暴露**：业务返回里的内部标识（``organization_id``/``user_id``/``device_id`` 等）
  在 MCP 边界统一剔除（纵深防御，配合 L2）；设备凭证 / 用户 JWT 绝不出现在返回值。

统一结构化返回信封（JSON 文本内容块）：::

    { "ok": true,  "tool": "...", "request_id": "<uuid>", "source": "internal-business-api",
      "mock": <bool?>, "data": { ...后端业务投影（已最小暴露）... } }
    { "ok": false, "tool": "...", "request_id": "<uuid>", "source": "internal-business-api",
      "error": { "code": "...", "message": "...", "http_status": <int|null> } }

- **请求追踪**：``request_id`` 每次调用生成，作为 ``X-Request-Id`` 发往后端并回填信封。
- **只读**：数据工具仅 GET，无写工具；``trigger_sync`` 仅创建「从平台只读拉取→本地镜像」的同步任务
  （平台侧全程只读），无通用 execute/SQL/任意 HTTP 绕过。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal

from pydantic import Field

from mcp.server.mcpserver import Context

from .biz_client import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, BizApiClient, BizApiError
from .identity import (
    IdentityError,
    extract_credential_from_headers,
    get_identity_provider,
)

#: 返回给 Agent 前统一剔除的内部标识键（纵深防御；org_ref/外部 id 不受影响）。
_FORBIDDEN_OUTPUT_KEYS = frozenset(
    {
        "organization_id",
        "organizationId",
        "org_id",
        "orgId",
        "user_id",
        "userId",
        "device_id",
        "deviceId",
        "devices_id",
        # P2.8-06：同步任务投影额外内部字段（可能含 org/user 内部标识或 org 前缀）。
        "requested_by_user_id",
        "requestedByUserId",
        "idempotency_key",
        "idempotencyKey",
    }
)


def _redact(value: Any) -> Any:
    """递归剔除内部标识键（保持其余业务投影原样；不删除 id/store_id/item_id 等业务 id）。"""
    if isinstance(value, dict):
        return {
            k: _redact(v)
            for k, v in value.items()
            if k not in _FORBIDDEN_OUTPUT_KEYS
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _envelope(
    *,
    tool: str,
    request_id: str | None,
    data: Any = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造统一结构化返回信封（成功/失败同构，机器可读）。"""
    env: dict[str, Any] = {
        "ok": error is None,
        "tool": tool,
        "request_id": request_id,
        "source": "internal-business-api",
    }
    if error is None:
        safe_data = _redact(data)
        env["data"] = safe_data
        # 若有分页 mock 标记则上浮到信封顶层，便于 Agent 明确「Mock 通过≠真实成功」。
        if isinstance(safe_data, dict):
            page = safe_data.get("page")
            if isinstance(page, dict) and "mock" in page:
                env["mock"] = bool(page.get("mock"))
    else:
        env["error"] = error
    return env


async def _run(tool: str, ctx: Context, call: Callable[[BizApiClient], Awaitable[Any]]) -> dict[str, Any]:
    """工具执行骨架：解析设备凭证 -> 换用户 JWT -> 调后端只读 API -> 结构化信封。"""
    credential = extract_credential_from_headers(getattr(ctx, "headers", None))
    if not credential:
        # fail-closed：无有效设备凭证绝不匿名/回退固定 org。
        return _envelope(
            tool=tool,
            request_id=None,
            error={
                "code": "unauthorized",
                "message": "缺少有效设备凭证，已拒绝调用（fail-closed）",
                "http_status": 401,
            },
        )

    provider = get_identity_provider()
    try:
        identity = await provider.resolve(credential)
    except IdentityError as exc:
        # 凭证无效/撤销/过期/锁定/身份服务不可达：结构化拒绝，绝不发起业务调用。
        if exc.code in ("invalid_device_credential", "device_revoked", "device_expired", "unauthorized"):
            provider.invalidate(credential)
        return _envelope(
            tool=tool,
            request_id=None,
            error={"code": exc.code, "message": exc.message, "http_status": exc.http_status},
        )

    # 多组织但无活动组织 -> 需显式切换（不在服务端“随便选一个”，I6）。
    if identity.active_org is None and len(identity.orgs) > 1:
        return _envelope(
            tool=tool,
            request_id=None,
            error={
                "code": "org_required",
                "message": "当前用户属于多个组织且未选择活动组织；请在 DSH/Web 显式切换组织后再调用。",
                "http_status": 409,
            },
        )

    client = BizApiClient(token=identity.access_token)
    try:
        data = await call(client)
    except BizApiError as exc:
        return _envelope(
            tool=tool,
            request_id=exc.request_id or client.last_request_id,
            error={
                "code": exc.code,
                "message": exc.message,
                "http_status": exc.http_status,
            },
        )
    return _envelope(tool=tool, request_id=client.last_request_id, data=data)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decorate_stats(
    payload: Any, *, store_id: int | None, last_sync_at: str | None
) -> dict[str, Any]:
    """为统计结果附加「数据来源 + 最后同步」元信息（不改变后端业务聚合口径）。

    * ``data_source``：``local-mirror`` —— 统计来自本地镜像（由 Shopee 只读同步写入，非平台实时）。
    * ``last_sync_at``：该 org/店铺最近一次成功同步完成时间（来自后端 ``/stats/sync``，可为 null）。
    * ``as_of``：本工具生成统计结果的 UTC 时间。
    """
    out: dict[str, Any] = {
        "data_source": "local-mirror",
        "data_source_note": "本地镜像（由 Shopee 只读同步写入，非平台实时）",
        "as_of": _now_iso(),
        "last_sync_at": last_sync_at,
    }
    if store_id is not None:
        out["store_id"] = int(store_id)
    if isinstance(payload, dict):
        out.update(payload)
    else:  # 正常不会发生（后端返回 dict），防御式保留原值
        out["value"] = payload
    return out


async def _ensure_store_owned(client: BizApiClient, store_id: int | None) -> None:
    """MCP 边界纵深防御：给定 store_id 时必须属于当前用户组织，否则 403（fail-closed）。

    复用后端只读 ``GET /api/v1/stores``（已按用户 org 过滤）；跨租户/不存在 ->
    ``BizApiError(403 forbidden)``，**不发起统计查询、不泄露任何跨租户聚合**。
    组织仍由后端依用户 JWT 解析（工具无 org 参数）。
    """
    if store_id is None:
        return
    stores = await client.list_stores()
    items = stores.get("items") if isinstance(stores, dict) else None
    ids = {
        int(s["id"])
        for s in (items or [])
        if isinstance(s, dict) and s.get("id") is not None
    }
    if int(store_id) not in ids:
        raise BizApiError(
            "forbidden",
            "店铺不存在或不属于当前用户组织（跨租户已拒绝）",
            http_status=403,
        )


async def _stats_last_sync(client: BizApiClient, store_id: int | None) -> str | None:
    """读取最近一次成功同步时间（只读；用于统计结果新鲜度标注）。"""
    sync = await client.stats_sync(store_id=store_id, recent_limit=1)
    if isinstance(sync, dict):
        val = sync.get("last_success_at")
        return val if isinstance(val, str) else None
    return None


# ---------------------------------------------------------------------------
# 工具实现（只读）
# ---------------------------------------------------------------------------
async def list_stores(ctx: Context) -> dict:
    """List stores of the authenticated user (read-only).

    User identity comes from the per-request device credential (resolved to a
    short-lived user JWT); the organization is resolved server-side by the
    backend SEC-1 from the user identity — no org parameter is accepted.
    Returns {items,total} under the "data" envelope key (internal ids redacted).
    """
    return await _run("list_stores", ctx, lambda c: c.list_stores())


async def list_products(
    ctx: Context,
    store_id: Annotated[
        int,
        Field(description="Store id. Must belong to the authenticated user's org (server-enforced).", ge=1),
    ],
    offset: Annotated[int, Field(description="Pagination offset (>=0).", ge=0)] = 0,
    page_size: Annotated[
        int, Field(description="Page size (1..100).", ge=1, le=MAX_PAGE_SIZE)
    ] = DEFAULT_PAGE_SIZE,
    item_status: Annotated[
        str | None,
        Field(description="Comma-separated item status filter, e.g. 'NORMAL,BANNED' (default NORMAL)."),
    ] = None,
    item_id: Annotated[int | None, Field(description="Exact item id filter.", ge=1)] = None,
    keyword: Annotated[
        str | None,
        Field(description="Keyword filter over item name or id within the current page.", max_length=200),
    ] = None,
) -> dict:
    """List products of a store (read-only). Returns {items,page}. Contains no token/secret."""
    return await _run(
        "list_products",
        ctx,
        lambda c: c.list_products(
            store_id,
            offset=offset,
            page_size=page_size,
            item_status=item_status,
            item_id=item_id,
            keyword=keyword,
        ),
    )


async def get_product(
    ctx: Context,
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    product_id: Annotated[int, Field(description="Product (item) id.", ge=1)],
) -> dict:
    """Get one product detail (read-only). Contains no token/secret."""
    return await _run("get_product", ctx, lambda c: c.get_product(store_id, product_id))


async def list_orders(
    ctx: Context,
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    time_range_field: Annotated[
        str, Field(description="Time field to filter on: 'create_time' or 'update_time'.")
    ] = "create_time",
    time_from: Annotated[
        int | None, Field(description="Start time (Unix seconds). Window must be <= 15 days.", ge=0)
    ] = None,
    time_to: Annotated[
        int | None, Field(description="End time (Unix seconds). Defaults to now; window <= 15 days.", ge=0)
    ] = None,
    page_size: Annotated[
        int, Field(description="Page size (1..100).", ge=1, le=MAX_PAGE_SIZE)
    ] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[str | None, Field(description="Pagination cursor (platform next_cursor).")] = None,
    order_status: Annotated[str | None, Field(description="Order status filter.")] = None,
) -> dict:
    """List orders of a store (read-only, time window <= 15 days). Buyer PII is masked by default."""
    return await _run(
        "list_orders",
        ctx,
        lambda c: c.list_orders(
            store_id,
            time_range_field=time_range_field,
            time_from=time_from,
            time_to=time_to,
            page_size=page_size,
            cursor=cursor,
            order_status=order_status,
        ),
    )


async def get_order(
    ctx: Context,
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    order_id: Annotated[str, Field(description="Order SN.", min_length=1, max_length=64)],
) -> dict:
    """Get one order detail (read-only). Buyer PII is masked by default; no plaintext PII returned."""
    return await _run("get_order", ctx, lambda c: c.get_order(store_id, order_id))


async def get_inventory(
    ctx: Context,
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    item_id: Annotated[int, Field(description="Product (item) id.", ge=1)],
    model_id: Annotated[int | None, Field(description="Optional model id.", ge=1)] = None,
) -> dict:
    """Get inventory of one item (read-only). Optionally by model_id."""
    return await _run(
        "get_inventory", ctx, lambda c: c.get_inventory(store_id, item_id, model_id=model_id)
    )


# ---------------------------------------------------------------------------
# P2.9-08 业务统计（只读；复用后端 /api/v1/stats/* Service 层，不在 MCP 复制业务逻辑）
# ---------------------------------------------------------------------------
async def get_store_overview(
    ctx: Context,
    store_id: Annotated[
        int | None,
        Field(
            description=(
                "Optional store id (server-enforced ownership). Omit for an org-wide overview "
                "over all stores in the user's organization."
            ),
            ge=1,
        ),
    ] = None,
) -> dict:
    """Store/org overview aggregates: products, SKUs, orders, low-stock, sync (read-only).

    Reads the local mirror via the shared business stats Service (never the platform directly).
    Returns ``{data_source, last_sync_at, as_of, store_id?, products, skus, orders, inventory, sync}``.
    No org/user_id parameter (org resolved server-side); internal ids redacted.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.stats_overview(store_id=store_id)
        last_sync = (
            ((data or {}).get("sync") or {}).get("last_success_at")
            if isinstance(data, dict)
            else None
        )
        return _decorate_stats(data, store_id=store_id, last_sync_at=last_sync)

    return await _run("get_store_overview", ctx, call)


async def get_product_statistics(
    ctx: Context,
    store_id: Annotated[
        int | None,
        Field(description="Optional store id (server-enforced ownership). Omit for org-wide.", ge=1),
    ] = None,
) -> dict:
    """Product statistics from the local mirror (read-only).

    Returns ``{data_source, last_sync_at, as_of, total, active, soft_deleted, by_status}``.
    Counts are org-scoped (server-side); no org parameter; internal ids redacted.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.stats_products(store_id=store_id)
        last_sync = await _stats_last_sync(client, store_id)
        return _decorate_stats(data, store_id=store_id, last_sync_at=last_sync)

    return await _run("get_product_statistics", ctx, call)


async def get_order_statistics(
    ctx: Context,
    store_id: Annotated[
        int | None,
        Field(description="Optional store id (server-enforced ownership). Omit for org-wide.", ge=1),
    ] = None,
) -> dict:
    """Order statistics from the local mirror (read-only).

    Returns ``{data_source, last_sync_at, as_of, total, status_distribution, amount_by_currency}``.
    ``amount_by_currency`` is a **per-currency** breakdown — amounts are NEVER summed across
    currencies (``currency_isolation=true``). Counts are org-scoped; no org parameter.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.stats_orders(store_id=store_id)
        last_sync = await _stats_last_sync(client, store_id)
        decorated = _decorate_stats(data, store_id=store_id, last_sync_at=last_sync)
        # 显式标注：金额按币种隔离，绝不跨币种合并求和。
        decorated["currency_isolation"] = True
        return decorated

    return await _run("get_order_statistics", ctx, call)


async def list_low_stock_items(
    ctx: Context,
    store_id: Annotated[
        int | None,
        Field(description="Optional store id (server-enforced ownership). Omit for org-wide.", ge=1),
    ] = None,
    offset: Annotated[int, Field(description="Pagination offset (>=0).", ge=0)] = 0,
    page_size: Annotated[
        int, Field(description="Page size (1..100).", ge=1, le=MAX_PAGE_SIZE)
    ] = DEFAULT_PAGE_SIZE,
) -> dict:
    """List low-stock items from the local mirror (read-only, paginated).

    Uses the shared low-stock stats (threshold: store default + SKU override; unset/missing are
    NOT falsely flagged) and paginates its item samples. Returns
    ``{items, page{offset,page_size,total,returned,sample_size,truncated,sample_cap}, counts,
    data_source, last_sync_at, as_of}``. ``total`` (low_stock_count) is authoritative; the backend
    exposes up to ``sample_cap`` item samples per query (``truncated=true`` when more exist).
    No org/user_id parameter; internal ids redacted.
    """
    async def call(client: BizApiClient) -> Any:
        await _ensure_store_owned(client, store_id)
        data = await client.stats_low_stock(store_id=store_id)
        last_sync = await _stats_last_sync(client, store_id)
        body = data if isinstance(data, dict) else {}
        samples = list(body.get("samples") or [])
        total = int(body.get("low_stock_count") or 0)
        page_items = samples[int(offset): int(offset) + int(page_size)]
        payload = {
            "items": page_items,
            "page": {
                "offset": int(offset),
                "page_size": int(page_size),
                "total": total,
                "returned": len(page_items),
                "sample_size": len(samples),
                "truncated": total > len(samples),
                "sample_cap": 20,
            },
            "counts": {
                "evaluated_count": body.get("evaluated_count"),
                "no_threshold_count": body.get("no_threshold_count"),
                "no_available_count": body.get("no_available_count"),
            },
        }
        return _decorate_stats(payload, store_id=store_id, last_sync_at=last_sync)

    return await _run("list_low_stock_items", ctx, call)


# ---------------------------------------------------------------------------
# 只读同步任务（P2.8-06）：查询（只读）+ 受控只读同步触发
# ---------------------------------------------------------------------------
async def list_sync_tasks(
    ctx: Context,
    store_id: Annotated[
        int | None,
        Field(description="Optional store id filter. Must belong to the authenticated user's org (server-enforced).", ge=1),
    ] = None,
    limit: Annotated[int, Field(description="Max tasks to return (1..200).", ge=1, le=200)] = 50,
) -> dict:
    """List sync tasks of the authenticated user's organization (read-only).

    Identity comes from the per-request device credential; org is resolved server-side
    (no org/user_id parameter accepted). Returns {items:[SyncTask]} (internal ids redacted).
    """
    return await _run(
        "list_sync_tasks", ctx, lambda c: c.list_sync_tasks(store_id=store_id, limit=limit)
    )


async def get_sync_task(
    ctx: Context,
    job_id: Annotated[int, Field(description="Sync task (job) id.", ge=1)],
) -> dict:
    """Get one sync task detail (progress/result/error/timestamps) — read-only.

    Cross-tenant / not-found -> not_found (404, fail-closed); internal ids redacted.
    """
    return await _run("get_sync_task", ctx, lambda c: c.get_sync_task(job_id))


async def trigger_sync(
    ctx: Context,
    store_id: Annotated[int, Field(description="Store id. Must belong to the authenticated user's org (server-enforced).", ge=1)],
    resource: Annotated[
        Literal["products", "orders", "inventory"],
        Field(description="Read-only sync resource: products | orders | inventory (no writes to the platform)."),
    ],
    job_type: Annotated[
        Literal["incremental", "full"],
        Field(description="Sync type: incremental (cursor) or full."),
    ] = "incremental",
    wait: Annotated[
        bool,
        Field(
            description=(
                "Default false: do NOT wait — create the task and immediately return its task_id "
                "(job_ref) for async execution. true: run synchronously and return the final result "
                "(legacy P2.8 behavior)."
            )
        ),
    ] = False,
) -> dict:
    """Trigger one CONTROLLED read-only sync (pull from platform -> local mirror).

    Only the three read-only catalog resources are allowed (products/orders/inventory); the
    platform is never written to. The backend (re-)validates: store belongs to the user's org,
    role is owner/admin/operator, and capability gating passes; duplicate in-flight tasks are
    de-duplicated (returns the existing task). Returns the task handle immediately (no wait) by
    default. No org/user_id parameter; no arbitrary SQL/HTTP; cannot trigger an arbitrary task id.
    """
    return await _run(
        "trigger_sync",
        ctx,
        lambda c: c.trigger_sync(store_id, resource, job_type=job_type, wait=wait),
    )


#: (function, tool name, description) —— 注册到 MCP server。
TOOL_SPECS: list[tuple[Callable[..., Awaitable[dict]], str, str]] = [
    (
        list_stores,
        "list_stores",
        "List stores of the authenticated user (read-only). User identity comes from the per-request "
        "device credential (resolved server-side to a short-lived user JWT); org is resolved by the "
        "backend — no org parameter is accepted. Internal ids are redacted.",
    ),
    (
        list_products,
        "list_products",
        "List products of a store (read-only). Pagination/status/id/keyword filters. Store ownership, "
        "org isolation and capability gating are enforced server-side (SEC-1). Returns {items,page}; "
        "no token/secret/internal ids.",
    ),
    (
        get_product,
        "get_product",
        "Get one product detail by id (read-only). Server-enforced store ownership; no token/secret.",
    ),
    (
        list_orders,
        "list_orders",
        "List orders of a store (read-only). Time window must be <= 15 days. Buyer PII is masked by "
        "default. Server-enforced org/store isolation.",
    ),
    (
        get_order,
        "get_order",
        "Get one order detail by order SN (read-only). Buyer PII is masked by default; plaintext PII "
        "is never returned.",
    ),
    (
        get_inventory,
        "get_inventory",
        "Get inventory of one item (read-only), optionally by model_id. Server-enforced store "
        "ownership; no token/secret.",
    ),
    (
        get_store_overview,
        "get_store_overview",
        "Store/org overview aggregates (read-only): products/SKUs/orders/low-stock/sync from the "
        "local mirror (built by read-only Shopee sync). Returns data_source + last_sync_at; optional "
        "store_id is ownership-checked server-side. No org/user_id parameter; internal ids redacted.",
    ),
    (
        get_product_statistics,
        "get_product_statistics",
        "Product statistics (read-only): total/active/soft_deleted/by_status from the local mirror. "
        "Org-scoped server-side; returns data_source + last_sync_at. No org/user_id parameter; "
        "internal ids redacted.",
    ),
    (
        get_order_statistics,
        "get_order_statistics",
        "Order statistics (read-only): total/status_distribution and amount_by_currency. Amounts are "
        "per-currency and NEVER summed across currencies (currency_isolation=true). Returns "
        "data_source + last_sync_at. No org/user_id parameter; internal ids redacted.",
    ),
    (
        list_low_stock_items,
        "list_low_stock_items",
        "List low-stock items (read-only, paginated) using the shared low-stock thresholds (store "
        "default + SKU override; unset/missing not falsely flagged). Returns items/page/counts + "
        "data_source + last_sync_at. No org/user_id parameter; internal ids redacted.",
    ),
    (
        list_sync_tasks,
        "list_sync_tasks",
        "List sync tasks of the authenticated user's organization (read-only). Org resolved server-side "
        "from the user identity; optional store_id filter (server-enforced ownership). No org/user_id "
        "parameter; internal ids redacted.",
    ),
    (
        get_sync_task,
        "get_sync_task",
        "Get one sync task detail (progress/result/error/timestamps) — read-only. Cross-tenant/not-found "
        "-> not_found (fail-closed); internal ids redacted.",
    ),
    (
        trigger_sync,
        "trigger_sync",
        "CONTROLLED read-only sync trigger (products|orders|inventory only; platform never written). "
        "Server re-validates store ownership, operator role and capability gating; duplicate in-flight "
        "tasks are de-duplicated. By default does NOT wait and returns the task_id (job_ref) immediately; "
        "wait=true runs synchronously. No org/user_id parameter; no arbitrary SQL/HTTP; cannot trigger "
        "an arbitrary task id.",
    ),
]


def register_biz_tools(mcp: Any) -> None:
    """把只读业务工具 + 只读同步查询/受控触发工具注册到 MCPServer 实例（schema 由函数签名自动生成；ctx 自动注入、不入 schema）。"""
    for fn, name, description in TOOL_SPECS:
        mcp.add_tool(fn, name=name, description=description)


__all__ = [
    "list_stores",
    "list_products",
    "get_product",
    "list_orders",
    "get_order",
    "get_inventory",
    "get_store_overview",
    "get_product_statistics",
    "get_order_statistics",
    "list_low_stock_items",
    "list_sync_tasks",
    "get_sync_task",
    "trigger_sync",
    "register_biz_tools",
    "TOOL_SPECS",
]
