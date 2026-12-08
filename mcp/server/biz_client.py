"""CrossBorder AI MCP — 内部业务 API 客户端（P2.6-006）。

职责边界（重要）：
    本模块是一个**极薄的 HTTP 客户端**，只调用后端（FastAPI）**只读业务 REST API**
    （``/api/v1/stores...``）。MCP 侧**不含任何业务逻辑、不直连数据库、不重复造轮子**；
    商品/订单/库存的组织隔离、店铺归属、能力门控、PII 脱敏与错误语义全部由后端
    业务 Service 层（``CatalogQueryService`` → Adapter）实现并被 Web 与 MCP 共用
    （工程约束：「Web 与 MCP 共用业务 Service 层」）。

安全不变量（fail-closed）：
- **不接受客户端 org**：上游身份是**每设备凭证换来的短期用户 JWT**（P2.7-001，见
  ``server.identity``）——由调用方通过 ``token=`` 注入；后端 SEC-1 依用户 JWT 的 ``sub``
  实时解析权威 ``TenantContext``/org。Agent 传入的任何 org 一律无效。
- **不再固定单组织服务凭证**：正式路径不使用环境里的固定 ``BIZ_API_TOKEN``；每次调用都以
  当前设备对应用户的短期 JWT 身份访问后端（无有效设备凭证则工具层 fail-closed）。
- **店铺权限/越权**：只透传路径里的 ``store_id``，后端强制 store 必须属于当前 org
  （跨租户 403、不存在 404），平台调用绑定该店 ``shop_id``，无法跨店访问。
- **不泄露凭证/明文 PII**：本客户端只透传后端**已脱敏的业务投影**；绝不返回
  access_token/secret/内部加密字段；买家 PII 由后端默认脱敏。
- **请求追踪**：每次调用生成 ``request_id`` 并作为 ``X-Request-Id`` 发往后端，同时回填
  结构化响应信封，便于跨 MCP→REST 全链路追踪。
- **超时**：``BIZ_API_TIMEOUT`` 秒（默认 10s），超时映射为 ``upstream_timeout``（fail-closed）。

环境变量：
    BIZ_API_BASE_URL  后端基址，默认 ``http://127.0.0.1:8001``（REST 服务地址）。
    BIZ_API_TIMEOUT   请求超时秒数，默认 ``10``。
    （P2.7-001：不再读取固定 ``BIZ_API_TOKEN``；凭证由 ``token=`` 每请求注入，见 server.identity。）
"""
from __future__ import annotations

import os
import uuid
from typing import Any
from urllib.parse import quote

import httpx2

#: 与后端 REST API 约定一致的分页上限。
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20

#: HTTP 状态码 -> 统一错误码（后端若返回 ``code`` 字段则优先采用后端 code）。
_STATUS_CODE_MAP: dict[int, str] = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "store_not_authorized",
    422: "validation_error",
    429: "rate_limited",
    502: "upstream_error",
    503: "upstream_unavailable",
    504: "upstream_timeout",
}


class BizApiError(Exception):
    """统一业务 API 错误（供 MCP 工具层映射为结构化错误信封）。"""

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        http_status: int | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.http_status = http_status
        self.request_id = request_id


def _default_base_url() -> str:
    return os.environ.get("BIZ_API_BASE_URL", "http://127.0.0.1:8001").rstrip("/")


def _default_timeout() -> float:
    try:
        return float(os.environ.get("BIZ_API_TIMEOUT", "10"))
    except (TypeError, ValueError):
        return 10.0


class BizApiClient:
    """只读业务 API 客户端（商品 / 订单 / 库存 / 店铺）。"""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or _default_base_url()).rstrip("/")
        # P2.7-001：短期用户 JWT 由每设备凭证换取后通过 token= 注入；不读取固定 env 凭证。
        self.token = token or ""
        self.timeout = timeout if timeout is not None else _default_timeout()
        #: 最近一次调用的追踪 id（成功/失败都回填）。
        self.last_request_id: str | None = None

    # ------------------------------------------------------------------
    # 内部：统一 GET + 错误/超时映射 + 追踪
    # ------------------------------------------------------------------
    async def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
    ) -> Any:
        rid = request_id or uuid.uuid4().hex
        self.last_request_id = rid

        if not self.token:
            # fail-closed：无用户 JWT（未注入 per-request 凭证）时绝不发起匿名请求。
            raise BizApiError(
                "credential_unavailable",
                "缺少用户凭证（未注入 per-request 用户 JWT，已拒绝调用）",
                http_status=None,
                request_id=rid,
            )

        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            # 请求追踪：由 MCP 生成，后端/网关可据此串联日志。
            "X-Request-Id": rid,
            "User-Agent": "crossborder-ai-mcp/0.2",
        }
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}

        try:
            async with httpx2.AsyncClient(timeout=self.timeout) as client:
                response = await client.get(
                    f"{self.base_url}{path}", params=clean_params, headers=headers
                )
        except httpx2.TimeoutException as exc:  # 含 ConnectTimeout/ReadTimeout 等
            raise BizApiError(
                "upstream_timeout",
                f"业务内部 API 调用超时（>{self.timeout:g}s）",
                http_status=504,
                request_id=rid,
            ) from exc
        except httpx2.HTTPError as exc:  # 传输层错误（连接失败/协议错误等）
            raise BizApiError(
                "upstream_unavailable",
                "业务内部 API 不可达",
                http_status=502,
                request_id=rid,
            ) from exc
        except Exception as exc:  # noqa: BLE001 - 兜底：任何异常均 fail-closed
            raise BizApiError(
                "upstream_unavailable",
                "业务内部 API 调用失败",
                http_status=502,
                request_id=rid,
            ) from exc

        if response.status_code >= 400:
            code, message = self._error_from_response(response)
            raise BizApiError(
                code, message, http_status=response.status_code, request_id=rid
            )

        try:
            return response.json()
        except Exception as exc:  # noqa: BLE001
            raise BizApiError(
                "upstream_invalid_response",
                "业务内部 API 返回非 JSON 响应",
                http_status=502,
                request_id=rid,
            ) from exc

    @staticmethod
    def _error_from_response(response: "httpx2.Response") -> tuple[str, str]:
        """从后端统一错误体 ``{"detail","code"}`` 提取 code/message（不泄露内部细节）。"""
        code: str | None = None
        message = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                raw_code = body.get("code")
                code = raw_code if isinstance(raw_code, str) and raw_code else None
                detail = body.get("detail") or body.get("message")
                if isinstance(detail, str):
                    message = detail
        except Exception:  # noqa: BLE001 - 非 JSON 错误体
            message = (response.text or "")[:200]
        if not message:
            message = f"业务内部 API 返回 HTTP {response.status_code}"
        return code or _STATUS_CODE_MAP.get(response.status_code, "upstream_error"), message

    async def _post(
        self,
        path: str,
        json_body: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
    ) -> Any:
        """受控 POST（**仅**用于「只读同步任务触发」，见 ``trigger_sync``）。

        与 ``_get`` 的差异仅在于 HTTP 方法/请求体；**错误映射 / 超时 / 追踪语义完全一致**。
        本方法**不**用于任何对平台或业务数据的写操作：它只调用后端 ``POST /api/v1/sync/jobs``
        创建一个「从 Shopee 只读拉取 → 本地镜像」的同步任务（run_immediately），平台侧全程只读。
        """
        rid = request_id or uuid.uuid4().hex
        self.last_request_id = rid

        if not self.token:
            raise BizApiError(
                "credential_unavailable",
                "缺少用户凭证（未注入 per-request 用户 JWT，已拒绝调用）",
                http_status=None,
                request_id=rid,
            )

        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Request-Id": rid,
            "User-Agent": "crossborder-ai-mcp/0.4",
        }

        try:
            async with httpx2.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}{path}", json=json_body or {}, headers=headers
                )
        except httpx2.TimeoutException as exc:
            raise BizApiError(
                "upstream_timeout",
                f"业务内部 API 调用超时（>{self.timeout:g}s）",
                http_status=504,
                request_id=rid,
            ) from exc
        except httpx2.HTTPError as exc:
            raise BizApiError(
                "upstream_unavailable",
                "业务内部 API 不可达",
                http_status=502,
                request_id=rid,
            ) from exc
        except Exception as exc:  # noqa: BLE001 - 兜底：任何异常均 fail-closed
            raise BizApiError(
                "upstream_unavailable",
                "业务内部 API 调用失败",
                http_status=502,
                request_id=rid,
            ) from exc

        if response.status_code >= 400:
            code, message = self._error_from_response(response)
            raise BizApiError(code, message, http_status=response.status_code, request_id=rid)

        try:
            return response.json()
        except Exception as exc:  # noqa: BLE001
            raise BizApiError(
                "upstream_invalid_response",
                "业务内部 API 返回非 JSON 响应",
                http_status=502,
                request_id=rid,
            ) from exc

    # ------------------------------------------------------------------
    # 业务只读方法（仅 GET；不含写能力）
    # ------------------------------------------------------------------
    async def list_stores(self, *, request_id: str | None = None) -> Any:
        """当前认证租户的店铺列表（后端按 org 过滤）。"""
        return await self._get("/api/v1/stores", {}, request_id=request_id)

    async def list_products(
        self,
        store_id: int,
        *,
        offset: int = 0,
        page_size: int = DEFAULT_PAGE_SIZE,
        item_status: str | None = None,
        item_id: int | None = None,
        keyword: str | None = None,
        request_id: str | None = None,
    ) -> Any:
        params = {
            "offset": offset,
            "page_size": page_size,
            "item_status": item_status,
            "item_id": item_id,
            "keyword": keyword,
        }
        return await self._get(
            f"/api/v1/stores/{int(store_id)}/products", params, request_id=request_id
        )

    async def get_product(
        self, store_id: int, product_id: int, *, request_id: str | None = None
    ) -> Any:
        return await self._get(
            f"/api/v1/stores/{int(store_id)}/products/{int(product_id)}",
            {},
            request_id=request_id,
        )

    async def list_orders(
        self,
        store_id: int,
        *,
        time_range_field: str = "create_time",
        time_from: int | None = None,
        time_to: int | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        cursor: str | None = None,
        order_status: str | None = None,
        request_id: str | None = None,
    ) -> Any:
        params = {
            "time_range_field": time_range_field,
            "time_from": time_from,
            "time_to": time_to,
            "page_size": page_size,
            "cursor": cursor,
            "order_status": order_status,
        }
        return await self._get(
            f"/api/v1/stores/{int(store_id)}/orders", params, request_id=request_id
        )

    async def get_order(
        self, store_id: int, order_id: str, *, request_id: str | None = None
    ) -> Any:
        return await self._get(
            f"/api/v1/stores/{int(store_id)}/orders/{quote(str(order_id), safe='')}",
            {},
            request_id=request_id,
        )

    async def get_inventory(
        self,
        store_id: int,
        item_id: int,
        *,
        model_id: int | None = None,
        request_id: str | None = None,
    ) -> Any:
        return await self._get(
            f"/api/v1/stores/{int(store_id)}/inventory/{int(item_id)}",
            {"model_id": model_id},
            request_id=request_id,
        )

    # ------------------------------------------------------------------
    # P2.9-08 业务统计（只读 GET /api/v1/stats/*；Web 与 MCP 共用 Service 层）
    # ------------------------------------------------------------------
    async def stats_overview(
        self, *, store_id: int | None = None, request_id: str | None = None
    ) -> Any:
        """总览聚合（商品/SKU/订单/低库存/同步）。org 由后端按用户 JWT 解析。"""
        return await self._get(
            "/api/v1/stats/overview", {"store_id": store_id}, request_id=request_id
        )

    async def stats_products(
        self, *, store_id: int | None = None, request_id: str | None = None
    ) -> Any:
        """商品统计（total/active/soft_deleted/by_status）。"""
        return await self._get(
            "/api/v1/stats/products", {"store_id": store_id}, request_id=request_id
        )

    async def stats_orders(
        self, *, store_id: int | None = None, request_id: str | None = None
    ) -> Any:
        """订单统计（total/status_distribution/amount_by_currency —— 金额按币种隔离）。"""
        return await self._get(
            "/api/v1/stats/orders", {"store_id": store_id}, request_id=request_id
        )

    async def stats_low_stock(
        self, *, store_id: int | None = None, request_id: str | None = None
    ) -> Any:
        """低库存统计（low_stock_count/evaluated/no_threshold/no_available/samples）。"""
        return await self._get(
            "/api/v1/stats/inventory/low-stock", {"store_id": store_id}, request_id=request_id
        )

    async def stats_sync(
        self,
        *,
        store_id: int | None = None,
        recent_limit: int = 10,
        request_id: str | None = None,
    ) -> Any:
        """同步任务统计（total_jobs/by_status/failure_count/last_success_at/recent）。"""
        return await self._get(
            "/api/v1/stats/sync",
            {"store_id": store_id, "recent_limit": recent_limit},
            request_id=request_id,
        )

    # ------------------------------------------------------------------
    # 只读同步任务（P2.8-06）：查询（只读 GET）+ 受控触发（只读同步，POST）
    # ------------------------------------------------------------------
    async def list_sync_tasks(
        self,
        *,
        store_id: int | None = None,
        limit: int = 50,
        request_id: str | None = None,
    ) -> Any:
        """列出**当前用户组织**的同步任务（后端按 org 过滤；可选 store_id 过滤）。"""
        params = {"limit": limit, "store_id": store_id}
        return await self._get("/api/v1/sync/jobs", params, request_id=request_id)

    async def get_sync_task(self, job_id: int, *, request_id: str | None = None) -> Any:
        """读取单个同步任务（进度/结果/错误/时间）；跨租户/不存在 -> 404。"""
        return await self._get(f"/api/v1/sync/jobs/{int(job_id)}", {}, request_id=request_id)

    async def trigger_sync(
        self,
        store_id: int,
        resource: str,
        *,
        job_type: str = "incremental",
        wait: bool = False,
        request_id: str | None = None,
    ) -> Any:
        """受控触发一次**只读**同步（从平台拉取 → 本地镜像）。

        仅创建「只读同步」任务；后端再校验：store 属于当前 org、用户角色
        owner/admin/operator、能力门控通过。平台侧永远只读（不写 Shopee）。

        ``wait=False``（默认）：**不等待**——仅创建任务（run_immediately=false），
        立即返回任务句柄（``task_id``/``job_ref``），由调度器/Worker 异步执行。
        ``wait=True``：兼容 P2.8 的同步执行语义（run_immediately=true，等待本次执行结果）。
        """
        body = {
            "store_id": int(store_id),
            "resources": [resource],
            "job_type": job_type,
            "run_immediately": bool(wait),
        }
        return await self._post("/api/v1/sync/jobs", body, request_id=request_id)

    # ------------------------------------------------------------------
    # P2.10-09 分析 API（只读 GET /api/v1/analytics/*；Web 与 MCP 共用分析 Service 层）
    #   指标全部由后端 stats API 计算；MCP 只透传，不重算、不直连 DB。
    # ------------------------------------------------------------------
    async def analytics_store(
        self, *, store_id: int | None = None, request_id: str | None = None
    ) -> Any:
        """店铺/组织经营表现快照（overview 聚合 + 数据新鲜度）。org 由后端按用户 JWT 解析。"""
        return await self._get(
            "/api/v1/analytics/store", {"store_id": store_id}, request_id=request_id
        )

    async def analytics(self, analysis_type: str, *, store_id: int | None = None,
                        request_id: str | None = None) -> Any:
        """商品/订单/库存 AI 分析（product|order|inventory）。金额按币种隔离。（只读）"""
        if analysis_type not in ("product", "order", "inventory"):
            raise BizApiError(
                "invalid_analysis_type",
                f"不支持的分析类型：{analysis_type!r}（允许 product/order/inventory）",
                http_status=None,
            )
        return await self._get(
            f"/api/v1/analytics/{analysis_type}", {"store_id": store_id}, request_id=request_id
        )

    # ------------------------------------------------------------------
    # P2.10-07/08 运营建议 / 报告（只读查询 + 人工触发生成；仅写建议/报告记录，无业务数据写）
    # ------------------------------------------------------------------
    async def list_operation_suggestions(
        self,
        *,
        status: str | None = None,
        store_id: int | None = None,
        priority: str | None = None,
        limit: int = 100,
        request_id: str | None = None,
    ) -> Any:
        """运营建议/待办列表（只读；按状态/店铺/优先级筛选）。"""
        params = {"status": status, "store_id": store_id, "priority": priority, "limit": limit}
        return await self._get("/api/v1/operation-suggestions", params, request_id=request_id)

    async def list_operation_reports(
        self,
        *,
        report_type: str | None = None,
        store_id: int | None = None,
        limit: int = 50,
        request_id: str | None = None,
    ) -> Any:
        """日报/周报历史（只读；按类型/店铺筛选）。"""
        params = {"report_type": report_type, "store_id": store_id, "limit": limit}
        return await self._get("/api/v1/operation-reports", params, request_id=request_id)

    async def generate_operation_report(
        self,
        report_type: str,
        *,
        store_id: int | None = None,
        force: bool = False,
        request_id: str | None = None,
    ) -> Any:
        """人工触发生成日报/周报（daily|weekly）。仅写「报告记录」，不改任何业务数据；
        报告内容全部来自后端只读 stats/analytics；无成功同步 -> STALE（不伪造）。"""
        body = {
            "report_type": str(report_type).lower(),
            "store_id": int(store_id) if store_id is not None else None,
            "force": bool(force),
        }
        return await self._post(
            "/api/v1/operation-reports/generate", body, request_id=request_id
        )


__all__ = ["BizApiClient", "BizApiError", "MAX_PAGE_SIZE", "DEFAULT_PAGE_SIZE"]
