"""CrossBorder AI MCP — 只读业务工具（P2.6-006）。

暴露 6 个**只读**工具，全部经 ``BizApiClient`` 调用后端**只读业务 REST API**
（复用业务 Service 层，MCP 不直连 DB、不自带业务逻辑）：

    list_stores   列出当前认证租户的店铺
    list_products 列出店铺商品（分页/状态/ID/关键词过滤）
    get_product   商品详情
    list_orders   列出订单（时间窗 ≤15 天；买家 PII 默认脱敏）
    get_order     订单详情（买家 PII 默认脱敏）
    get_inventory 库存详情（按 item_id，可选 model_id）

统一约定：
- **租户隔离**：工具签名**不含 org 参数**。org 由后端依服务端凭证（``BIZ_API_TOKEN``）
  实时解析；Agent 无法传 org 切换租户。店铺归属由后端校验（跨租户 403 / 不存在 404）。
- **统一结构化返回信封**（JSON 文本内容块）：::

      { "ok": true,  "tool": "...", "request_id": "<uuid>", "source": "internal-business-api",
        "mock": <bool?>, "data": { ...后端业务投影... } }
      { "ok": false, "tool": "...", "request_id": "<uuid>", "source": "internal-business-api",
        "error": { "code": "...", "message": "...", "http_status": <int|null> } }

- **请求追踪**：``request_id`` 每次调用生成，作为 ``X-Request-Id`` 发往后端并回填信封。
- **超时/错误**：超时 -> ``upstream_timeout``；上游不可达 -> ``upstream_unavailable``；
  业务错误沿用后端 ``code``（not_found/forbidden/store_not_authorized/... ）。
- **只读**：仅 GET，无任何写工具；不提供通用 execute/SQL/HTTP 绕过。
"""
from __future__ import annotations

from typing import Annotated, Any, Awaitable, Callable

from pydantic import Field

from .biz_client import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, BizApiClient, BizApiError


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
        env["data"] = data
        # 若有分页 mock 标记则上浮到信封顶层，便于 Agent 明确「Mock 通过≠真实成功」。
        if isinstance(data, dict):
            page = data.get("page")
            if isinstance(page, dict) and "mock" in page:
                env["mock"] = bool(page.get("mock"))
    else:
        env["error"] = error
    return env


async def _run(tool: str, call: Callable[[BizApiClient], Awaitable[Any]]) -> dict[str, Any]:
    client = BizApiClient()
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


# ---------------------------------------------------------------------------
# 工具实现（只读）
# ---------------------------------------------------------------------------
async def list_stores() -> dict:
    """List stores of the authenticated tenant (read-only).

    Calls the internal business REST API (shared Service layer); the organization
    is resolved server-side from the MCP service credential, so no org parameter
    is accepted. Returns {items,total} under the "data" envelope key.
    """
    return await _run("list_stores", lambda c: c.list_stores())


async def list_products(
    store_id: Annotated[
        int,
        Field(description="Store id. Must belong to the authenticated tenant (server-enforced).", ge=1),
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
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    product_id: Annotated[int, Field(description="Product (item) id.", ge=1)],
) -> dict:
    """Get one product detail (read-only). Contains no token/secret."""
    return await _run("get_product", lambda c: c.get_product(store_id, product_id))


async def list_orders(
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
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    order_id: Annotated[str, Field(description="Order SN.", min_length=1, max_length=64)],
) -> dict:
    """Get one order detail (read-only). Buyer PII is masked by default; no plaintext PII returned."""
    return await _run("get_order", lambda c: c.get_order(store_id, order_id))


async def get_inventory(
    store_id: Annotated[int, Field(description="Store id (server-enforced ownership).", ge=1)],
    item_id: Annotated[int, Field(description="Product (item) id.", ge=1)],
    model_id: Annotated[int | None, Field(description="Optional model id.", ge=1)] = None,
) -> dict:
    """Get inventory of one item (read-only). Optionally by model_id."""
    return await _run(
        "get_inventory", lambda c: c.get_inventory(store_id, item_id, model_id=model_id)
    )


#: (function, tool name, description) —— 注册到 MCP server。
TOOL_SPECS: list[tuple[Callable[..., Awaitable[dict]], str, str]] = [
    (
        list_stores,
        "list_stores",
        "List stores of the authenticated tenant (read-only). Calls the internal business "
        "REST API (shared Service layer); org is resolved server-side from the MCP service "
        "credential — no org parameter is accepted.",
    ),
    (
        list_products,
        "list_products",
        "List products of a store (read-only). Pagination/status/id/keyword filters. "
        "Store ownership, org isolation and capability gating are enforced server-side. "
        "Returns {items,page}; no token/secret.",
    ),
    (
        get_product,
        "get_product",
        "Get one product detail by id (read-only). Server-enforced store ownership; no token/secret.",
    ),
    (
        list_orders,
        "list_orders",
        "List orders of a store (read-only). Time window must be <= 15 days. Buyer PII is "
        "masked by default. Server-enforced org/store isolation.",
    ),
    (
        get_order,
        "get_order",
        "Get one order detail by order SN (read-only). Buyer PII is masked by default; "
        "plaintext PII is never returned.",
    ),
    (
        get_inventory,
        "get_inventory",
        "Get inventory of one item (read-only), optionally by model_id. Server-enforced "
        "store ownership; no token/secret.",
    ),
]


def register_biz_tools(mcp: Any) -> None:
    """把 6 个只读业务工具注册到 MCPServer 实例（schema 由函数签名自动生成）。"""
    for fn, name, description in TOOL_SPECS:
        mcp.add_tool(fn, name=name, description=description)


__all__ = [
    "list_stores",
    "list_products",
    "get_product",
    "list_orders",
    "get_order",
    "get_inventory",
    "register_biz_tools",
    "TOOL_SPECS",
]
