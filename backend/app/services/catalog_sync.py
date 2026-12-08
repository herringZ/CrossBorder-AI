"""P2.8-03 只读同步引擎：拉取 → 归一化 → 幂等写库。

职责边界：
- **取数只走 Adapter**（复用既有 ``ProductService`` / ``OrderService`` / ``InventoryService`` /
  Capability 门控），本层不重复造平台调用、不改契约；真实 Shopee = NOT VERIFIED。
- **归一化 + 幂等 upsert**：把 DTO 映射为本地镜像表（``app.models.catalog``），按
  (org, store, 平台外部 ID) 唯一键先查后写，**重复执行不重复记录**。
- **安全边界**：订单买家 PII **仅脱敏落库**（``***MASKED***``）；绝不明文写库。
- **上限 / 超时 / 重试**：每资源受 ``page_size`` / ``max_pages`` / ``max_items`` 范围上限约束；
  逐页检查 wall-clock 截止时间（超时抛 ``CatalogSyncTimeout``）；限流/抖动在 Adapter 退避重试之上
  再做有限重试（本层上限 ``MAX_RETRIES``）。

本模块不依赖 Celery / API，纯业务引擎，便于单测。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.dto.common import OrderListQuery, ProductListQuery
from app.adapters.platforms.shopee.dto.order import PII_MASK
from app.adapters.platforms.shopee.dto.product import ProductDetail, ProductModel, ProductSummary
from app.adapters.platforms.shopee.exceptions import RateLimitError, ShopeeAdapterError, TransientError
from app.models.catalog import (
    CatalogInventory,
    CatalogOrder,
    CatalogOrderItem,
    CatalogProduct,
    CatalogProductSku,
)
from app.models.enums import SyncResource
from app.models.store import Store
from app.services.order_status import normalize_order_status
from app.services.shopee_biz_access import StoreAccessContext

# --- 契约 / 防护常量（不写死到配置模块，避免跨模块耦合）---
MAX_PAGE_SIZE = 100                      # Adapter 契约：商品/订单 page_size ≤ 100
DEFAULT_PAGE_SIZE = 50
DEFAULT_MAX_PAGES = 200                  # 单资源分页上限（防失控翻页）
DEFAULT_MAX_ITEMS = 5000                 # 单资源抓取条数上限（范围上限）
HARD_MAX_ITEMS = 20000                   # 硬上限（scope 不可突破）
DEFAULT_TIMEOUT_SECONDS = 540            # wall-clock 上限（< celery 硬超时 600）
ORDER_MAX_WINDOW_SECONDS = 15 * 24 * 3600  # 契约 §2.4：订单时间窗 ≤15 天
DEFAULT_ORDER_TIME_RANGE_DAYS = 15
MAX_RETRIES = 2                          # 引擎层额外重试次数（Adapter 已自带 3 次退避）
# 全量同步「连续缺失」多少次才软删除下架/删除商品（默认 3 次；绝不因单次缺失批量删）。
DEFAULT_MISSING_DELETE_THRESHOLD = 3
MIN_MISSING_DELETE_THRESHOLD = 1


class CatalogSyncError(Exception):
    """同步引擎业务错误基类。"""


class CatalogSyncTimeout(CatalogSyncError):
    """超过 wall-clock 超时。"""


class CatalogSyncScopeError(CatalogSyncError):
    """抓取范围（scope）非法。"""


# ---------------------------------------------------------------------------
# 结果统计
# ---------------------------------------------------------------------------
@dataclass
class ResourceSyncResult:
    resource: SyncResource
    fetched: int = 0
    created: int = 0
    updated: int = 0
    # 条目级（顶层商品/订单）计数；created/updated 为含子行（SKU/订单明细）的总行数。
    # 对账「守恒」应以条目级比较（platform_returned == item_created+item_updated+unchanged+failed）。
    item_created: int = 0
    item_updated: int = 0
    skipped: int = 0
    pages: int = 0
    truncated: bool = False
    errors: list[str] = field(default_factory=list)
    next_cursor: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "resource": self.resource.value,
            "fetched": self.fetched,
            "created": self.created,
            "updated": self.updated,
            "item_created": self.item_created,
            "item_updated": self.item_updated,
            "skipped": self.skipped,
            "pages": self.pages,
            "truncated": self.truncated,
            "errors": list(self.errors),
            "next_cursor": self.next_cursor,
        }

    @property
    def ok(self) -> bool:
        return not self.errors


def _now() -> datetime:
    return datetime.utcnow()


def _to_int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 同步引擎
# ---------------------------------------------------------------------------
class CatalogSyncEngine:
    """按资源执行一次同步（拉取 + 归一化 + 幂等写库）。"""

    def __init__(
        self,
        session: Session,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.session = session
        self._clock = clock
        self._sleep = sleep

    # --- 公共入口 ---
    def sync(
        self,
        resource: SyncResource,
        access: StoreAccessContext,
        store: Store,
        *,
        scope: dict | None = None,
        since: int | None = None,
        full: bool | None = None,
        progress_cb: Callable[[dict], None] | None = None,
        resume: dict | None = None,
    ) -> ResourceSyncResult:
        scope = dict(scope or {})
        # 全量 vs 增量：显式 full 优先；否则「无增量游标 since」视为全量（首次/基线拉取）。
        is_full = bool(full) if full is not None else (since is None)
        timeout = self._resolve_timeout(scope)
        deadline = self._clock() + max(timeout, 0.0)
        result = ResourceSyncResult(resource=resource)
        if timeout <= 0:
            raise CatalogSyncTimeout("同步超时（timeout_seconds<=0）")
        if resource == SyncResource.PRODUCTS:
            self._sync_products(access, store, scope, since, deadline, result, progress_cb, is_full, resume)
        elif resource == SyncResource.ORDERS:
            self._sync_orders(access, store, scope, since, deadline, result, progress_cb, is_full, resume)
        elif resource == SyncResource.INVENTORY:
            self._sync_inventory(access, store, scope, deadline, result, progress_cb, is_full)
        else:  # pragma: no cover - 由上层校验，防御式
            raise CatalogSyncScopeError(f"不支持的同步资源: {resource}")
        return result

    # --- scope 解析 / 校验 ---
    def _page_size(self, scope: dict) -> int:
        try:
            size = int(scope.get("page_size", DEFAULT_PAGE_SIZE))
        except (TypeError, ValueError) as exc:
            raise CatalogSyncScopeError("page_size 必须为整数") from exc
        return max(1, min(size, MAX_PAGE_SIZE))

    def _max_pages(self, scope: dict) -> int:
        try:
            val = int(scope.get("max_pages", DEFAULT_MAX_PAGES))
        except (TypeError, ValueError) as exc:
            raise CatalogSyncScopeError("max_pages 必须为整数") from exc
        return max(1, min(val, 10000))

    def _max_items(self, scope: dict) -> int:
        try:
            val = int(scope.get("max_items", DEFAULT_MAX_ITEMS))
        except (TypeError, ValueError) as exc:
            raise CatalogSyncScopeError("max_items 必须为整数") from exc
        return max(1, min(val, HARD_MAX_ITEMS))

    def _resolve_timeout(self, scope: dict) -> float:
        try:
            return float(scope.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
        except (TypeError, ValueError) as exc:
            raise CatalogSyncScopeError("timeout_seconds 必须为数字") from exc

    def _check_deadline(self, deadline: float) -> None:
        if self._clock() >= deadline:
            raise CatalogSyncTimeout("同步超过 wall-clock 超时上限")

    def _retry(self, fn: Callable[[], Any]) -> Any:
        attempt = 0
        while True:
            try:
                return fn()
            except (RateLimitError, TransientError):
                if attempt >= MAX_RETRIES:
                    raise
                attempt += 1
                # 小退避（Adapter 已做指数退避；此处仅防瞬时抖动；测试可注入 sleep=noop）
                try:
                    self._sleep(0.0)
                except Exception:  # noqa: BLE001 - 退避失败不阻断
                    pass

    # ------------------------------------------------------------------
    # 商品 + SKU
    # ------------------------------------------------------------------
    def _sync_products(
        self,
        access: StoreAccessContext,
        store: Store,
        scope: dict,
        since: int | None,
        deadline: float,
        result: ResourceSyncResult,
        progress_cb: Callable[[dict], None] | None,
        is_full: bool,
        resume: dict | None = None,
    ) -> None:
        page_size = self._page_size(scope)
        max_pages = self._max_pages(scope)
        max_items = self._max_items(scope)
        item_status = list(scope.get("item_status") or ["NORMAL"])
        update_to = _to_int(scope.get("update_time_to"))
        # 断点续传：从检查点 offset 继续（上一次按页推进的下一偏移）。
        offset = int(resume.get("offset", 0)) if resume else 0
        max_update = since
        pages = 0
        seen_ids: set[int] = set()
        while True:
            self._check_deadline(deadline)
            query = ProductListQuery(
                offset=offset,
                page_size=page_size,
                item_status=item_status,
                update_time_from=since,
                update_time_to=update_to,
            )
            page = self._retry(lambda q=query: access.adapter.list_products(access.auth, q))
            summaries = list(page.items)
            if not summaries:
                break
            item_ids = [s.item_id for s in summaries if s.item_id is not None]
            details_by_id: dict[int, ProductDetail] = {}
            if item_ids:
                try:
                    # 分批内存控制：详情批量拉取严格 ≤ page_size（不一次性堆积全量）。
                    details = self._retry(
                        lambda ids=item_ids: access.adapter.get_product(access.auth, ids)
                    )
                    details_by_id = {d.item_id: d for d in details if d.item_id is not None}
                except ShopeeAdapterError as exc:  # 详情失败降级为摘要级写入（不丢整页）
                    result.errors.append(f"product.get_item_base_info:{type(exc).__name__}")
            for summary in summaries:
                if result.fetched >= max_items:
                    result.truncated = True
                    break
                detail = details_by_id.get(summary.item_id)
                product = self._upsert_product(store, summary, detail, result)
                if detail is not None and detail.has_model:
                    self._sync_variations(access, store, product, detail.item_id, result)
                result.fetched += 1
                if summary.item_id is not None:
                    seen_ids.add(summary.item_id)
                updated_ts = summary.update_time
                if updated_ts is not None and (max_update is None or updated_ts > max_update):
                    max_update = updated_ts
            pages += 1
            result.pages = pages
            if progress_cb is not None:
                # 断点续传：正常整页消费后指向下一页；若本页中途被截断，则指回本页起点（重取补齐）。
                next_offset = offset if result.truncated else offset + page_size
                progress_cb({
                    "resource": SyncResource.PRODUCTS.value,
                    "pages": pages,
                    "fetched": result.fetched,
                    "offset": next_offset,
                    "last_update": max_update,
                })
            if result.truncated:
                break
            if not page.more:
                break
            if pages >= max_pages:
                result.truncated = True
                break
            offset += page_size
        # 安全对账（仅「全量 + 未截断 + 非断点续传」即完整枚举时才做；缺失只累加计数，达到阈值才软删除）。
        # 断点续传时本次只枚举后续分页，前段 item 不在 seen_ids 内，故跳过对账以免误增缺失计数。
        if is_full and not result.truncated and not resume:
            self._reconcile_products_missing(store, seen_ids, scope)
        # 增量游标：仅在「完整且无错误」时推进，绝不提前推进（否则会漏数据）。
        if max_update is not None and not result.truncated and not result.errors:
            result.next_cursor = str(max_update)

    def _reconcile_products_missing(
        self, store: Store, seen_ids: set[int], scope: dict
    ) -> None:
        """下架/删除安全对账：全量枚举后，未出现的商品**逐次累加缺失计数**。

        安全约束（不因单次缺失批量删）：
        - 绝不物理删除；仅在 ``missing_count`` 达到阈值时置软删除 ``is_deleted=True``；
        - 再次被看到时归零并复活（``is_deleted=False``）。
        """
        raw = scope.get("missing_delete_threshold", DEFAULT_MISSING_DELETE_THRESHOLD)
        try:
            threshold = max(MIN_MISSING_DELETE_THRESHOLD, int(raw))
        except (TypeError, ValueError):
            threshold = DEFAULT_MISSING_DELETE_THRESHOLD
        stmt = select(CatalogProduct).where(
            CatalogProduct.organization_id == store.organization_id,
            CatalogProduct.store_id == store.id,
        )
        for product in self.session.execute(stmt).scalars().all():
            if product.external_item_id in seen_ids:
                continue  # 已在上方 upsert 中归零/刷新 last_seen
            product.missing_count = int(product.missing_count or 0) + 1
            if product.missing_count >= threshold:
                product.is_deleted = True
        self.session.flush()

    def _sync_variations(
        self,
        access: StoreAccessContext,
        store: Store,
        product: CatalogProduct,
        item_id: int,
        result: ResourceSyncResult,
    ) -> None:
        try:
            models = self._retry(
                lambda i=item_id: access.adapter.list_product_variations(access.auth, i)
            )
        except ShopeeAdapterError as exc:
            result.errors.append(f"product.get_model_list:{type(exc).__name__}")
            return
        for model in models.model:
            self._upsert_sku(store, product, item_id, model, result)

    def _upsert_product(
        self,
        store: Store,
        summary: ProductSummary,
        detail: ProductDetail | None,
        result: ResourceSyncResult,
    ) -> CatalogProduct:
        existing = self.session.execute(
            select(CatalogProduct).where(
                CatalogProduct.organization_id == store.organization_id,
                CatalogProduct.store_id == store.id,
                CatalogProduct.external_item_id == summary.item_id,
            )
        ).scalars().first()
        now = _now()
        fields = {
            "item_status": (detail.item_status if detail and detail.item_status else summary.item_status),
            "source_updated_at": summary.update_time,
            "synced_at": now,
            # 被看到即刷新 last_seen / 归零缺失 / 复活（安全对账的另一半）。
            "last_seen_at": now,
            "missing_count": 0,
            "is_deleted": False,
        }
        if detail is not None:
            fields.update(
                {
                    "item_name": detail.item_name,
                    "item_sku": detail.item_sku,
                    "category_id": _to_int(detail.category_id),
                    "has_model": detail.has_model,
                    "price_info": detail.price_info or None,
                    "image": detail.image or None,
                    "weight": detail.weight,
                    "dimension": detail.dimension or None,
                    "logistic_info": detail.logistic_info or None,
                }
            )
        if existing is None:
            product = CatalogProduct(
                organization_id=store.organization_id,
                store_id=store.id,
                platform=store.platform,
                external_item_id=summary.item_id,
                **fields,
            )
            self.session.add(product)
            self.session.flush()
            result.created += 1
            result.item_created += 1
        else:
            for k, v in fields.items():
                setattr(existing, k, v)
            self.session.flush()
            product = existing
            result.updated += 1
            result.item_updated += 1
        return product

    def _upsert_sku(
        self,
        store: Store,
        product: CatalogProduct,
        item_id: int,
        model: ProductModel,
        result: ResourceSyncResult,
    ) -> CatalogProductSku:
        sku_key = f"{item_id}:{model.model_id if model.model_id is not None else (model.model_sku or 'default')}"
        existing = self.session.execute(
            select(CatalogProductSku).where(
                CatalogProductSku.organization_id == store.organization_id,
                CatalogProductSku.store_id == store.id,
                CatalogProductSku.sku_key == sku_key,
            )
        ).scalars().first()
        if existing is None:
            sku = CatalogProductSku(
                organization_id=store.organization_id,
                store_id=store.id,
                product_id=product.id,
                platform=store.platform,
                sku_key=sku_key,
                external_item_id=item_id,
                external_model_id=_to_int(model.model_id),
                model_sku=model.model_sku,
                model_status=model.model_status,
                price_info=model.price_info or None,
                stock_info_v2=model.stock_info_v2 or None,
                synced_at=_now(),
            )
            self.session.add(sku)
            result.created += 1
        else:
            existing.product_id = product.id
            existing.external_model_id = _to_int(model.model_id)
            existing.model_sku = model.model_sku
            existing.model_status = model.model_status
            existing.price_info = model.price_info or None
            existing.stock_info_v2 = model.stock_info_v2 or None
            existing.synced_at = _now()
            sku = existing
            result.updated += 1
        self.session.flush()
        return sku

    # ------------------------------------------------------------------
    # 订单 + 订单明细（时间窗分页 ≤15 天）
    # ------------------------------------------------------------------
    def _sync_orders(
        self,
        access: StoreAccessContext,
        store: Store,
        scope: dict,
        since: int | None,
        deadline: float,
        result: ResourceSyncResult,
        progress_cb: Callable[[dict], None] | None,
        is_full: bool,
        resume: dict | None = None,
    ) -> None:
        # 订单无「删除」概念，不做缺失对账；is_full 仅与商品/库存保持对称签名（并为未来
        # 「回看窗口基线」扩展预留）。
        _ = is_full
        page_size = self._page_size(scope)
        max_pages = self._max_pages(scope)
        max_items = self._max_items(scope)
        time_range_field = str(scope.get("time_range_field") or "update_time")
        if time_range_field not in ("create_time", "update_time"):
            raise CatalogSyncScopeError("time_range_field 必须为 create_time/update_time")
        end = _to_int(scope.get("time_to")) or int(time.time())
        days = int(scope.get("time_range_days", DEFAULT_ORDER_TIME_RANGE_DAYS))
        start = since if since is not None else (end - days * 24 * 3600)
        if start > end:
            start = end
        windows = self._split_windows(start, end)
        pages = 0
        # 断点续传：从已完成窗口索引继续（避免重复拉取已完成时间窗）。
        start_index = int(resume.get("windows_done", 0)) if resume else 0
        for wi, (win_from, win_to) in enumerate(windows):
            if wi < start_index:
                continue
            cursor: str | None = None
            while True:
                self._check_deadline(deadline)
                if result.fetched >= max_items:
                    result.truncated = True
                    return
                query = OrderListQuery(
                    time_range_field=time_range_field,
                    time_from=win_from,
                    time_to=win_to,
                    page_size=page_size,
                    cursor=cursor,
                    order_status=scope.get("order_status"),
                )
                page = self._retry(lambda q=query: access.adapter.list_orders(access.auth, q))
                order_sns = [o.order_sn for o in page.items if o.order_sn]
                if order_sns:
                    try:
                        details = self._retry(
                            lambda sns=list(order_sns): access.adapter.get_order(access.auth, sns)
                        )
                    except ShopeeAdapterError as exc:
                        result.errors.append(f"order.get_order_detail:{type(exc).__name__}")
                        details = []
                    for detail in details:
                        if result.fetched >= max_items:
                            result.truncated = True
                            break
                        self._upsert_order(store, detail, result)
                        result.fetched += 1
                pages += 1
                result.pages = pages
                if progress_cb is not None:
                    progress_cb({
                        "resource": SyncResource.ORDERS.value,
                        "pages": pages,
                        "fetched": result.fetched,
                        "windows_done": wi,          # 当前进行中的窗口索引（断点续传）
                        "cursor": cursor,
                        "win_from": win_from,
                        "win_to": win_to,
                    })
                if result.truncated:
                    return
                if not page.more or not page.next_cursor:
                    break
                if pages >= max_pages:
                    result.truncated = True
                    return
                cursor = page.next_cursor
        # 增量游标：仅在「完整且无错误」时推进到时间窗终点，绝不提前推进（漏数据）。
        if not result.truncated and not result.errors:
            result.next_cursor = str(end)

    def _split_windows(self, start: int, end: int) -> list[tuple[int, int]]:
        """把 [start, end] 切成 ≤15 天的窗口（契约 §2.4 硬限制）。"""
        windows: list[tuple[int, int]] = []
        cursor = start
        while cursor < end:
            nxt = min(cursor + ORDER_MAX_WINDOW_SECONDS, end)
            windows.append((cursor, nxt))
            cursor = nxt
        if not windows:
            windows.append((start, end))
        return windows

    def _upsert_order(self, store: Store, detail, result: ResourceSyncResult) -> CatalogOrder:
        existing = self.session.execute(
            select(CatalogOrder).where(
                CatalogOrder.organization_id == store.organization_id,
                CatalogOrder.store_id == store.id,
                CatalogOrder.external_order_sn == detail.order_sn,
            )
        ).scalars().first()
        addr = detail.recipient_address
        # 强制脱敏：仅当已是脱敏占位才落占位值；若上游意外给明文则用 MASK 覆盖（绝不明文写库）。
        if addr is None:
            name_mask = phone_mask = addr_mask = None
        elif getattr(addr, "masked", True):
            name_mask = addr.name or PII_MASK
            phone_mask = addr.phone or PII_MASK
            addr_mask = addr.full_address or PII_MASK
        else:  # pragma: no cover - 正常情况下不会发生（同步从不要明文 PII）
            name_mask = phone_mask = addr_mask = PII_MASK
        # 状态映射：未知 -> "UNKNOWN"，同时保留平台原始值（order_status_raw）。
        order_status, order_status_raw = normalize_order_status(detail.order_status)
        fields = {
            "order_status": order_status,
            "order_status_raw": order_status_raw,
            "currency": detail.currency,
            "total_amount": detail.total_amount,
            "create_time": _to_int(detail.create_time),
            "update_time": _to_int(detail.update_time),
            "buyer_name_masked": name_mask,
            "buyer_phone_masked": phone_mask,
            "buyer_address_masked": addr_mask,
            "synced_at": _now(),
        }
        if existing is None:
            order = CatalogOrder(
                organization_id=store.organization_id,
                store_id=store.id,
                platform=store.platform,
                external_order_sn=detail.order_sn,
                **fields,
            )
            self.session.add(order)
            self.session.flush()
            result.created += 1
            result.item_created += 1
        else:
            for k, v in fields.items():
                setattr(existing, k, v)
            self.session.flush()
            order = existing
            result.updated += 1
            result.item_updated += 1
        # 明细一致：以本次订单详情为权威，先 upsert 现存明细，再删除「已不存在」的旧行
        # （只针对该订单，非跨订单批量删；空明细来自异常响应时不做删除，避免误删）。
        self._sync_order_items(store, order, detail.item_list, result)
        return order

    def _sync_order_items(
        self, store: Store, order: CatalogOrder, items, result: ResourceSyncResult
    ) -> None:
        seen_keys: set[str] = set()
        # 同一 (item_id, model_id) 出现多次时用序号后缀去重，保证 line_key 非空且稳定。
        dup_counter: dict[str, int] = {}
        for item in items:
            item_id = _to_int(getattr(item, "item_id", None))
            model_id = _to_int(getattr(item, "model_id", None))
            base = f"{item_id}:{model_id}"
            occurrence = dup_counter.get(base, 0)
            dup_counter[base] = occurrence + 1
            line_key = base if occurrence == 0 else f"{base}#{occurrence + 1}"
            seen_keys.add(line_key)
            self._upsert_order_item(store, order, item, line_key, result)
        # 明细一致性对账：仅当本次确有明细时才删除陈旧行（防止异常空响应误删）。
        if seen_keys:
            existing_rows = self.session.execute(
                select(CatalogOrderItem).where(
                    CatalogOrderItem.organization_id == store.organization_id,
                    CatalogOrderItem.store_id == store.id,
                    CatalogOrderItem.order_id == order.id,
                )
            ).scalars().all()
            for row in existing_rows:
                if row.line_key not in seen_keys:
                    self.session.delete(row)
        self.session.flush()

    def _upsert_order_item(
        self, store: Store, order: CatalogOrder, item, line_key: str, result: ResourceSyncResult
    ) -> None:
        item_id = _to_int(getattr(item, "item_id", None))
        model_id = _to_int(getattr(item, "model_id", None))
        existing = self.session.execute(
            select(CatalogOrderItem).where(
                CatalogOrderItem.organization_id == store.organization_id,
                CatalogOrderItem.store_id == store.id,
                CatalogOrderItem.order_id == order.id,
                CatalogOrderItem.line_key == line_key,
            )
        ).scalars().first()
        fields = {
            "external_item_id": item_id,
            "external_model_id": model_id,
            "model_sku": getattr(item, "model_sku", None),
            "item_name": getattr(item, "item_name", None),
            "quantity_purchased": _to_int(getattr(item, "quantity_purchased", None)),
            "synced_at": _now(),
        }
        if existing is None:
            self.session.add(
                CatalogOrderItem(
                    organization_id=store.organization_id,
                    store_id=store.id,
                    order_id=order.id,
                    platform=store.platform,
                    line_key=line_key,
                    **fields,
                )
            )
            result.created += 1
        else:
            for k, v in fields.items():
                setattr(existing, k, v)
            result.updated += 1
        self.session.flush()

    # ------------------------------------------------------------------
    # 库存（库存-SKU）
    # ------------------------------------------------------------------
    def _sync_inventory(
        self,
        access: StoreAccessContext,
        store: Store,
        scope: dict,
        deadline: float,
        result: ResourceSyncResult,
        progress_cb: Callable[[dict], None] | None,
        is_full: bool,
    ) -> None:
        # 库存按「整店快照」处理，删除对账依据是否完整枚举而非 job_type；is_full 仅对称签名保留。
        _ = is_full
        page_size = self._page_size(scope)
        max_pages = self._max_pages(scope)
        max_items = self._max_items(scope)
        # 库存维度来自商品 item_ids（可显式 scope.item_ids 覆盖）。
        explicit_ids = scope.get("item_ids")
        if explicit_ids:
            item_ids = [_to_int(i) for i in explicit_ids]
            item_ids = [i for i in item_ids if i is not None]
        else:
            item_ids = self._collect_item_ids(access, scope, page_size, max_pages, max_items, deadline)
        if not item_ids:
            return
        seen_stock_keys: set[str] = set()
        # 分批 list_inventory（每批 ≤ page_size，内存受控，不一次性全量堆积）。
        for i in range(0, len(item_ids), page_size):
            self._check_deadline(deadline)
            batch = item_ids[i : i + page_size]
            inventories = self._retry(lambda b=batch: access.adapter.list_inventory(access.auth, b))
            for inv in inventories:
                if result.fetched >= max_items:
                    result.truncated = True
                    break
                row = self._upsert_inventory(store, inv, result)
                if row is not None and row.stock_key is not None:
                    seen_stock_keys.add(row.stock_key)
                result.fetched += 1
            result.pages += 1
            if progress_cb is not None:
                progress_cb({"resource": SyncResource.INVENTORY.value, "pages": result.pages, "fetched": result.fetched})
            if result.truncated:
                break
        # SKU 删除安全对账：库存是「整店快照」——只要本次为完整枚举（未走 scope.item_ids
        # 定向子集、且未截断）即对未见 SKU 累加缺失（达阈值才软删除）。**不依赖 job_type**：
        # 库存无 update_time 增量过滤，每次同步都是全量快照。
        enumerated_all = not explicit_ids
        if enumerated_all and not result.truncated:
            self._reconcile_inventory_missing(store, seen_stock_keys, scope)

    def _reconcile_inventory_missing(
        self, store: Store, seen_stock_keys: set[str], scope: dict
    ) -> None:
        raw = scope.get("missing_delete_threshold", DEFAULT_MISSING_DELETE_THRESHOLD)
        try:
            threshold = max(MIN_MISSING_DELETE_THRESHOLD, int(raw))
        except (TypeError, ValueError):
            threshold = DEFAULT_MISSING_DELETE_THRESHOLD
        stmt = select(CatalogInventory).where(
            CatalogInventory.organization_id == store.organization_id,
            CatalogInventory.store_id == store.id,
        )
        for row in self.session.execute(stmt).scalars().all():
            if row.stock_key in seen_stock_keys:
                continue
            row.missing_count = int(row.missing_count or 0) + 1
            if row.missing_count >= threshold:
                row.is_deleted = True
        self.session.flush()

    def _collect_item_ids(
        self,
        access: StoreAccessContext,
        scope: dict,
        page_size: int,
        max_pages: int,
        max_items: int,
        deadline: float,
    ) -> list[int]:
        item_status = list(scope.get("item_status") or ["NORMAL"])
        ids: list[int] = []
        offset = 0
        pages = 0
        while True:
            self._check_deadline(deadline)
            query = ProductListQuery(offset=offset, page_size=page_size, item_status=item_status)
            page = self._retry(lambda q=query: access.adapter.list_products(access.auth, q))
            for s in page.items:
                if s.item_id is not None:
                    ids.append(s.item_id)
                if len(ids) >= max_items:
                    return ids
            pages += 1
            if not page.more or pages >= max_pages:
                break
            offset += page_size
        return ids

    def _upsert_inventory(self, store: Store, inv, result: ResourceSyncResult) -> CatalogInventory:
        item_id = _to_int(getattr(inv, "item_id", None))
        model_id = _to_int(getattr(inv, "model_id", None))
        stock_key = f"{item_id}:{model_id if model_id is not None else ''}"
        existing = self.session.execute(
            select(CatalogInventory).where(
                CatalogInventory.organization_id == store.organization_id,
                CatalogInventory.store_id == store.id,
                CatalogInventory.stock_key == stock_key,
            )
        ).scalars().first()
        now = _now()
        new_available = _to_int(getattr(inv, "available", None))
        new_reserved = _to_int(getattr(inv, "reserved", None))
        # 共享字段：标记已看到（last_seen 刷新、缺失归零、复活）。
        base_fields = {
            "external_model_id": model_id,
            "item_status": getattr(inv, "item_status", None),
            "model_status": getattr(inv, "model_status", None),
            "stock_info_v2": getattr(inv, "stock_info_v2", None),
            "synced_at": now,
            "last_seen_at": now,
            "missing_count": 0,
            "is_deleted": False,
        }
        if existing is None:
            # 新建即快照：缺失（None）就存 None，绝不伪装成 0。
            row = CatalogInventory(
                organization_id=store.organization_id,
                store_id=store.id,
                platform=store.platform,
                stock_key=stock_key,
                external_item_id=item_id,
                available=new_available,
                reserved=new_reserved,
                **base_fields,
            )
            self.session.add(row)
            result.created += 1
            self.session.flush()
            return row
        # 更新：唯一快照整体替换（非累加）；但上游「缺失(None)」时不覆盖已有已知值（避免数据丢失，
        # 亦绝不写成 0）；真实为 0 时（new_available==0）会如实写 0。
        for k, v in base_fields.items():
            setattr(existing, k, v)
        if new_available is not None:
            existing.available = new_available
        if new_reserved is not None:
            existing.reserved = new_reserved
        result.updated += 1
        self.session.flush()
        return existing


# ---------------------------------------------------------------------------
# 序列化（只读投影，供 API 返回；绝不含明文 PII / Secret）
# ---------------------------------------------------------------------------
def serialize_product(product: CatalogProduct, *, include_skus: bool = True) -> dict[str, Any]:
    data = {
        # L3（P2.9-05）：不暴露内部主键 id；以业务键 item_id 标识。
        "store_id": product.store_id,
        "platform": product.platform.value if hasattr(product.platform, "value") else str(product.platform),
        "item_id": product.external_item_id,
        "item_name": product.item_name,
        "item_sku": product.item_sku,
        "category_id": product.category_id,
        "item_status": product.item_status,
        "has_model": product.has_model,
        "synced_at": product.synced_at.isoformat() if product.synced_at else None,
        # 安全对账观测字段（软删除，不物理删）
        "is_deleted": bool(product.is_deleted),
        "missing_count": int(product.missing_count or 0),
        "last_seen_at": product.last_seen_at.isoformat() if product.last_seen_at else None,
    }
    if include_skus:
        data["skus"] = [
            {
                "model_id": s.external_model_id,
                "model_sku": s.model_sku,
                "model_status": s.model_status,
            }
            for s in (product.skus or [])
        ]
    return data


def serialize_order(order: CatalogOrder, *, include_items: bool = True) -> dict[str, Any]:
    data = {
        # L3（P2.9-05）：不暴露内部主键 id；以业务键 order_sn 标识。
        "store_id": order.store_id,
        "order_sn": order.external_order_sn,
        "order_status": order.order_status,
        "order_status_raw": order.order_status_raw,
        "currency": order.currency,
        "total_amount": float(order.total_amount) if order.total_amount is not None else None,
        "create_time": order.create_time,
        "update_time": order.update_time,
        # 仅脱敏占位（绝无明文 PII）
        "recipient": {
            "name": order.buyer_name_masked,
            "phone": order.buyer_phone_masked,
            "full_address": order.buyer_address_masked,
            "masked": True,
        },
        "synced_at": order.synced_at.isoformat() if order.synced_at else None,
    }
    if include_items:
        data["items"] = [
            {
                "item_id": it.external_item_id,
                "model_id": it.external_model_id,
                "model_sku": it.model_sku,
                "item_name": it.item_name,
                "quantity_purchased": it.quantity_purchased,
            }
            for it in (order.items or [])
        ]
    return data


def serialize_inventory(inv: CatalogInventory) -> dict[str, Any]:
    return {
        # L3（P2.9-05）：不暴露内部主键 id；以 (item_id, model_id) 标识。
        "store_id": inv.store_id,
        "item_id": inv.external_item_id,
        "model_id": inv.external_model_id,
        "item_status": inv.item_status,
        "model_status": inv.model_status,
        "available": inv.available,
        "reserved": inv.reserved,
        "synced_at": inv.synced_at.isoformat() if inv.synced_at else None,
        "is_deleted": bool(inv.is_deleted),
        "missing_count": int(inv.missing_count or 0),
        "last_seen_at": inv.last_seen_at.isoformat() if inv.last_seen_at else None,
    }


__all__ = [
    "CatalogSyncEngine",
    "CatalogSyncError",
    "CatalogSyncTimeout",
    "CatalogSyncScopeError",
    "ResourceSyncResult",
    "serialize_product",
    "serialize_order",
    "serialize_inventory",
    "DEFAULT_MAX_ITEMS",
    "DEFAULT_MAX_PAGES",
    "MAX_PAGE_SIZE",
    "DEFAULT_MISSING_DELETE_THRESHOLD",
]
