"""P2.6-SYNC：按店铺 + 资源（商品/订单/库存）的定时同步 Service（Mock 可跑）。

- 复用 Adapter / resolve_biz_access（服务端 org/store/凭证/能力校验），不重复造取数逻辑。
- run_now：一次同步 → 走 Adapter 取数（Mock）→ 记 SyncJob + 更新 SyncCursor + 更新 SyncConfig 状态/下次时间。
- run_due：供 Celery Beat 扫描调用（enabled 且 next_run_at<=now 的配置逐条执行）。
真实 Shopee = NOT VERIFIED；本层在 Mock 客户端下可跑通"配置 → 执行 → 记结果/游标"。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.dto.common import OrderListQuery, ProductListQuery
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.models.enums import SyncJobStatus, SyncJobType, SyncResource
from app.models.sync import SyncCursor, SyncJob
from app.models.sync_config import SyncConfig
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext
from app.services.shopee_biz_access import resolve_biz_access


def _now() -> datetime:
    return datetime.utcnow()


class SyncError(Exception):
    """同步业务错误基类。"""


class SyncConfigNotFound(SyncError):
    """同步配置不存在（404）。"""


class SyncInvalidResource(SyncError):
    """非法同步资源（422）。"""


class SyncService:
    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        client: ShopeeClient,
        registry: CapabilityRegistry | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.client = client
        self.registry = registry or CapabilityRegistry()

    # ---------- DB 兼容（SQLite 下 BigInteger 主键不自增；MySQL 下返回 None 交给自增） ----------
    def _sqlite_next_id(self, model):
        try:
            if self.session.get_bind().dialect.name == "sqlite":
                from sqlalchemy import func
                mx = self.session.execute(select(func.max(model.id))).scalar()
                return (mx or 0) + 1
        except Exception:  # noqa: BLE001
            return None
        return None

    # ---------- 配置读写 ----------
    def list_configs(self) -> list[SyncConfig]:
        stmt = (
            select(SyncConfig)
            .where(SyncConfig.organization_id == self.context.organization_id)
            .order_by(SyncConfig.store_id, SyncConfig.resource)
        )
        return list(self.session.execute(stmt).scalars().all())

    def _get(self, config_id: int) -> SyncConfig:
        cfg = self.session.get(SyncConfig, config_id)
        if cfg is None or int(cfg.organization_id) != int(self.context.organization_id):
            raise SyncConfigNotFound("同步配置不存在")
        return cfg

    def upsert_config(
        self,
        store_id: int,
        resource: str,
        *,
        enabled: bool = True,
        interval_minutes: int = 60,
        scope: dict | None = None,
        job_type: str = "incremental",
    ) -> SyncConfig:
        try:
            res = SyncResource(resource)
        except ValueError as exc:
            raise SyncInvalidResource(f"非法资源: {resource}") from exc
        try:
            jt = SyncJobType(job_type)
        except ValueError as exc:
            raise SyncInvalidResource(f"非法 job_type: {job_type}") from exc
        # 店铺归属校验（TenantScopedRepository：跨租户 403 / 不存在 404）
        store = StoreRepository(self.session, self.context).get(store_id)
        if store is None:
            raise SyncConfigNotFound("店铺不存在")

        stmt = select(SyncConfig).where(
            SyncConfig.organization_id == self.context.organization_id,
            SyncConfig.store_id == store_id,
            SyncConfig.resource == res,
        )
        cfg = self.session.execute(stmt).scalars().first()
        now = _now()
        if cfg is None:
            kwargs = dict(
                organization_id=self.context.organization_id,
                store_id=store_id,
                resource=res,
                job_type=jt,
                enabled=bool(enabled),
                interval_minutes=int(interval_minutes),
                scope=scope or {},
                next_run_at=(now if enabled else None),
            )
            _id = self._sqlite_next_id(SyncConfig)
            if _id is not None:
                kwargs["id"] = _id
            cfg = SyncConfig(**kwargs)
            self.session.add(cfg)
        else:
            cfg.job_type = jt
            cfg.enabled = bool(enabled)
            cfg.interval_minutes = int(interval_minutes)
            if scope is not None:
                cfg.scope = scope
            cfg.next_run_at = now if enabled else None
        self.session.flush()
        self.session.commit()
        self.session.refresh(cfg)
        return cfg

    def update_config(self, config_id: int, **fields) -> SyncConfig:
        cfg = self._get(config_id)
        if "enabled" in fields and fields["enabled"] is not None:
            cfg.enabled = bool(fields["enabled"])
            cfg.next_run_at = _now() if cfg.enabled else None
        if "interval_minutes" in fields and fields["interval_minutes"] is not None:
            cfg.interval_minutes = int(fields["interval_minutes"])
        if "scope" in fields and fields["scope"] is not None:
            cfg.scope = fields["scope"]
        self.session.flush()
        self.session.commit()
        self.session.refresh(cfg)
        return cfg

    # ---------- 执行同步 ----------
    def _fetch_count(self, access, cfg: SyncConfig) -> int:
        scope = cfg.scope or {}
        page_size = int(scope.get("page_size", 50))
        if cfg.resource == SyncResource.PRODUCTS:
            page = access.adapter.list_products(access.auth, ProductListQuery(offset=0, page_size=page_size))
            return len(page.items)
        if cfg.resource == SyncResource.ORDERS:
            now = _now()
            days = int(scope.get("time_range_days", 15))
            q = OrderListQuery(
                time_range_field="update_time",
                time_from=int((now - timedelta(days=days)).timestamp()),
                time_to=int(now.timestamp()),
                page_size=page_size,
            )
            page = access.adapter.list_orders(access.auth, q)
            return len(page.items)
        if cfg.resource == SyncResource.INVENTORY:
            item_ids = scope.get("item_ids") or [111]
            items = access.adapter.list_inventory(access.auth, list(item_ids))
            return len(items)
        return 0

    def _update_cursor(self, cfg: SyncConfig, count: int) -> None:
        stmt = select(SyncCursor).where(
            SyncCursor.organization_id == self.context.organization_id,
            SyncCursor.store_id == cfg.store_id,
            SyncCursor.resource == cfg.resource,
        )
        cur = self.session.execute(stmt).scalars().first()
        now = _now()
        if cur is None:
            kwargs = dict(
                organization_id=self.context.organization_id,
                store_id=cfg.store_id,
                resource=cfg.resource,
                cursor_value=str(int(now.timestamp())),
                last_synced_at=now,
            )
            _id = self._sqlite_next_id(SyncCursor)
            if _id is not None:
                kwargs["id"] = _id
            self.session.add(SyncCursor(**kwargs))
        else:
            cur.cursor_value = str(int(now.timestamp()))
            cur.last_synced_at = now

    def run_now(self, config_id: int) -> dict:
        cfg = self._get(config_id)
        now = _now()
        job_kwargs = dict(
            organization_id=self.context.organization_id,
            store_id=cfg.store_id,
            resource=cfg.resource,
            job_type=cfg.job_type,
            status=SyncJobStatus.RUNNING,
            idempotency_key=f"manual-{cfg.id}-{int(now.timestamp() * 1000)}",
            requested_by_user_id=self.context.user_id,
            started_at=now,
            attempts=1,
        )
        _jid = self._sqlite_next_id(SyncJob)
        if _jid is not None:
            job_kwargs["id"] = _jid
        job = SyncJob(**job_kwargs)
        self.session.add(job)
        self.session.flush()
        try:
            access = resolve_biz_access(
                self.session, self.context, cfg.store_id, client=self.client, registry=self.registry
            )
            count = self._fetch_count(access, cfg)
            job.status = SyncJobStatus.SUCCEEDED
            job.finished_at = _now()
            job.stats = {"count": count}
            self._update_cursor(cfg, count)
            cfg.last_run_at = _now()
            cfg.last_status = "succeeded"
            cfg.last_count = count
            cfg.next_run_at = _now() + timedelta(minutes=cfg.interval_minutes)
            self.session.commit()
            return {"job_id": job.id, "status": "succeeded", "count": count, "resource": cfg.resource.value}
        except Exception as exc:  # noqa: BLE001 - 失败可追踪（记录 job failed）
            self.session.rollback()
            job2 = self.session.get(SyncJob, job.id)
            if job2 is not None:
                job2.status = SyncJobStatus.FAILED
                job2.finished_at = _now()
                job2.error_message = type(exc).__name__
                cfg2 = self.session.get(SyncConfig, cfg.id)
                if cfg2 is not None:
                    cfg2.last_run_at = _now()
                    cfg2.last_status = "failed"
                self.session.commit()
            raise SyncError(f"同步失败: {type(exc).__name__}") from exc

    def list_jobs(self, limit: int = 50) -> list[SyncJob]:
        stmt = (
            select(SyncJob)
            .where(SyncJob.organization_id == self.context.organization_id)
            .order_by(SyncJob.id.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def run_due(self) -> list[dict]:
        """执行所有到期（enabled 且 next_run_at<=now）的配置（供 Celery Beat 调用）。"""
        now = _now()
        stmt = select(SyncConfig).where(
            SyncConfig.organization_id == self.context.organization_id,
            SyncConfig.enabled.is_(True),
        )
        out: list[dict] = []
        for cfg in self.session.execute(stmt).scalars().all():
            if cfg.next_run_at is not None and cfg.next_run_at > now:
                continue
            try:
                out.append(self.run_now(cfg.id))
            except SyncError as exc:
                out.append({"config_id": cfg.id, "status": "failed", "error": str(exc)})
        return out


def serialize_config(cfg: SyncConfig) -> dict:
    return {
        "id": cfg.id,
        "store_id": cfg.store_id,
        "resource": cfg.resource.value if hasattr(cfg.resource, "value") else str(cfg.resource),
        "job_type": cfg.job_type.value if hasattr(cfg.job_type, "value") else str(cfg.job_type),
        "enabled": bool(cfg.enabled),
        "interval_minutes": cfg.interval_minutes,
        "scope": cfg.scope or {},
        "last_run_at": cfg.last_run_at.isoformat() if cfg.last_run_at else None,
        "last_status": cfg.last_status,
        "last_count": cfg.last_count,
        "next_run_at": cfg.next_run_at.isoformat() if cfg.next_run_at else None,
    }


def serialize_job(job: SyncJob) -> dict:
    return {
        "id": job.id,
        "store_id": job.store_id,
        "resource": job.resource.value if hasattr(job.resource, "value") else str(job.resource),
        "job_type": job.job_type.value if hasattr(job.job_type, "value") else str(job.job_type),
        "status": job.status.value if hasattr(job.status, "value") else str(job.status),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "stats": job.stats,
        "error": job.error_message,
    }


__all__ = [
    "SyncService",
    "SyncError",
    "SyncConfigNotFound",
    "SyncInvalidResource",
    "serialize_config",
    "serialize_job",
]
