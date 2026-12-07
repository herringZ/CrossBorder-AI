"""P2.8-03 同步编排 Service：配置 / 任务创建 / 执行 / 查询。

架构（服务端任务创建，租户绑定 org/store/platform/sync_type）：
    Celery Beat → Sync Scheduler → SyncService.create_job（服务端绑定+去重）
    → Celery Task → SyncService.run_job（Worker 复验店铺归属+凭证，不只信消息 org）
    → Shopee Adapter（能力门控）→ CatalogSyncEngine（归一化+幂等 upsert）→ DB（镜像表）

安全不变量（fail-closed）：
- **org 仅服务端解析**：``TenantContext`` 由认证/系统上下文产生，绝不读取客户端/消息中的 org。
- **Worker 复验**：``run_job`` 以 DB 中的 ``job.organization_id`` 为权威，重新读取 store 并校验
  ``store.organization_id == job.organization_id``，再经 ``resolve_biz_access`` 复验 platform 账号 /
  店铺授权状态 / 凭证有效性 / 能力门控；**不只信任任务消息里的 org**。
- **幂等 / 去重**：``create_job`` 对同一 (org, store, resource) 的 PENDING/RUNNING 任务去重；
  写库按业务唯一键先查后写，重复执行不重复记录。
- **状态机**：PENDING → RUNNING → SUCCESS/PARTIAL_SUCCESS/FAILED；可 CANCELLED（终态）。

复用既有模型（sync_jobs / sync_cursors / sync_configs），不重复建表；数据镜像见 ``models.catalog``。
真实 Shopee 联调 = NOT VERIFIED（无 Partner 凭证/未联网）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, func, or_, and_
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.exceptions import ShopeeAdapterError
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.models.catalog import CatalogInventory, CatalogOrder, CatalogProduct
from app.models.enums import Platform, SyncJobStatus, SyncJobType, SyncResource
from app.models.store import Store
from app.models.sync import SyncCursor, SyncJob
from app.models.sync_config import SyncConfig
from app.repositories.store import StoreRepository
from app.security.tenant import TenantContext, TenantAccessError
from app.services.catalog_sync import (
    CatalogSyncEngine,
    CatalogSyncError,
    CatalogSyncScopeError,
    CatalogSyncTimeout,
    serialize_inventory,
    serialize_order,
    serialize_product,
)
from app.services.shopee_biz_access import (
    BizStoreAccessError,
    StoreAccessContext,
    resolve_biz_access,
)


def _now() -> datetime:
    return datetime.utcnow()


def _enum_value(value) -> str:
    return value.value if hasattr(value, "value") else str(value)


class SyncError(Exception):
    """同步业务错误基类。"""


class SyncConfigNotFound(SyncError):
    """同步配置不存在（404）。"""


class SyncInvalidResource(SyncError):
    """非法同步资源 / 参数（422）。"""


class SyncJobNotFound(SyncError):
    """同步任务不存在或不属于当前租户（404）。"""


# 允许直接触发的手动同步资源（SHOP 走凭证测试，不在此处理）。
_MANUAL_RESOURCES = (SyncResource.PRODUCTS, SyncResource.ORDERS, SyncResource.INVENTORY)


class SyncService:
    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        client: ShopeeClient,
        registry: CapabilityRegistry | None = None,
        engine: CatalogSyncEngine | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.client = client
        self.registry = registry or CapabilityRegistry()
        self.engine = engine or CatalogSyncEngine(session)

    # ---------- DB 兼容（SQLite 下 BigInteger 主键不自增；MySQL 下返回 None 交给自增） ----------
    def _sqlite_next_id(self, model):
        try:
            if self.session.get_bind().dialect.name == "sqlite":
                mx = self.session.execute(select(func.max(model.id))).scalar()
                return (mx or 0) + 1
        except Exception:  # noqa: BLE001
            return None
        return None

    # ==================================================================
    # 配置读写（复用既有 sync_configs 模型，不重复建表）
    # ==================================================================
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
        if res not in _MANUAL_RESOURCES:
            raise SyncInvalidResource(f"不支持的同步资源: {resource}")
        try:
            jt = SyncJobType(job_type)
        except ValueError as exc:
            raise SyncInvalidResource(f"非法 job_type: {job_type}") from exc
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

    def set_config_enabled(self, config_id: int, enabled: bool) -> SyncConfig:
        return self.update_config(config_id, enabled=enabled)

    # ==================================================================
    # 任务创建（服务端绑定 org/store/platform/sync_type + 去重）
    # ==================================================================
    def _find_inflight(self, store_id: int, resource: SyncResource) -> SyncJob | None:
        stmt = (
            select(SyncJob)
            .where(
                SyncJob.organization_id == self.context.organization_id,
                SyncJob.store_id == store_id,
                SyncJob.resource == resource,
                SyncJob.status.in_([SyncJobStatus.PENDING, SyncJobStatus.RUNNING]),
            )
            .order_by(SyncJob.id.desc())
        )
        return self.session.execute(stmt).scalars().first()

    def _reap_stale_running(self, store_id: int, resource: SyncResource) -> None:
        """回收卡死（worker 崩溃/被杀）的 PENDING/RUNNING 任务（Reviewer M3）。

        阈值 3600s（远大于单次同步 timeout）；仅动本租户本店本资源；标记 FAILED + 错误码，
        使去重不再永久阻塞该店该资源的后续同步。修复后由下一次调度/手动触发重新入队。
        """
        cutoff = _now() - timedelta(seconds=3600)
        cond = or_(
            and_(
                SyncJob.status == SyncJobStatus.RUNNING,
                SyncJob.started_at.is_not(None),
                SyncJob.started_at < cutoff,
            ),
            and_(
                SyncJob.status == SyncJobStatus.PENDING,
                SyncJob.created_at < cutoff,
            ),
        )
        stmt = select(SyncJob).where(
            SyncJob.organization_id == self.context.organization_id,
            SyncJob.store_id == store_id,
            SyncJob.resource == resource,
            cond,
        )
        reaped = False
        for job in self.session.execute(stmt).scalars().all():
            job.status = SyncJobStatus.FAILED
            job.error_message = "stale_running_reaped"
            job.finished_at = _now()
            reaped = True
        if reaped:
            self.session.flush()

    def create_job(
        self,
        store_id: int,
        resource: str,
        *,
        job_type: str = "incremental",
        scope: dict | None = None,
        requested_by_user_id: int | None = None,
        dedup: bool = True,
    ) -> tuple[SyncJob, bool]:
        """创建一个同步任务（服务端绑定）。返回 (job, deduplicated)。"""
        try:
            res = SyncResource(resource)
        except ValueError as exc:
            raise SyncInvalidResource(f"非法资源: {resource}") from exc
        if res not in _MANUAL_RESOURCES:
            raise SyncInvalidResource(f"不支持的同步资源: {resource}")
        try:
            jt = SyncJobType(job_type)
        except ValueError as exc:
            raise SyncInvalidResource(f"非法 job_type: {job_type}") from exc
        # 店铺归属校验：跨租户 -> TenantAccessError(403)；不存在 -> None(404)
        store = StoreRepository(self.session, self.context).get(store_id)
        if store is None:
            raise SyncConfigNotFound("店铺不存在")

        # 回收卡死任务后再去重（避免 worker 崩溃导致永久无法再同步，Reviewer M3）
        self._reap_stale_running(store_id, res)

        if dedup:
            existing = self._find_inflight(store_id, res)
            if existing is not None:
                return existing, True

        now = _now()
        idem = f"{self.context.organization_id}:{store_id}:{res.value}:{uuid.uuid4().hex}"
        kwargs = dict(
            organization_id=self.context.organization_id,
            store_id=store_id,
            platform=store.platform,
            resource=res,
            job_type=jt,
            status=SyncJobStatus.PENDING,
            idempotency_key=idem,
            scope=scope or {},
            requested_by_user_id=requested_by_user_id,
            attempts=0,
        )
        _id = self._sqlite_next_id(SyncJob)
        if _id is not None:
            kwargs["id"] = _id
        job = SyncJob(**kwargs)
        self.session.add(job)
        self.session.flush()
        self.session.commit()
        self.session.refresh(job)
        return job, False

    def create_jobs(
        self,
        store_id: int,
        resources: list[str],
        *,
        job_type: str = "incremental",
        scope: dict | None = None,
        requested_by_user_id: int | None = None,
    ) -> list[tuple[SyncJob, bool]]:
        if not resources:
            raise SyncInvalidResource("resources 不能为空")
        # 去重资源列表并保持顺序
        seen: list[str] = []
        for r in resources:
            if r not in seen:
                seen.append(r)
        return [
            self.create_job(
                store_id,
                r,
                job_type=job_type,
                scope=scope,
                requested_by_user_id=requested_by_user_id,
            )
            for r in seen
        ]

    # ==================================================================
    # 任务执行（Worker 复验 + 引擎执行 + 状态流转）
    # ==================================================================
    def _get_job(self, job_id: int) -> SyncJob:
        job = self.session.get(SyncJob, job_id)
        if job is None or int(job.organization_id) != int(self.context.organization_id):
            raise SyncJobNotFound("同步任务不存在")
        return job

    def run_job(self, job_id: int) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        # 若调用方上下文与任务归属不一致（非系统角色），拒绝（防跨租户执行）
        if self.context.role != "system" and int(job.organization_id) != int(self.context.organization_id):
            raise SyncJobNotFound("同步任务不存在")
        if job.status == SyncJobStatus.CANCELLED:
            return serialize_job(job)
        if job.status == SyncJobStatus.RUNNING:
            return serialize_job(job)

        # --- Worker 复验：以 DB 中 job.organization_id 为权威，重新校验店铺归属 ---
        authoritative_org = int(job.organization_id)
        store = self.session.get(Store, job.store_id)
        if store is None or int(store.organization_id) != authoritative_org:
            return self._fail_job(job, "store_not_owned", "店铺归属校验失败（store 不属于任务租户）")

        worker_ctx = TenantContext(
            organization_id=authoritative_org,
            user_id=job.requested_by_user_id,
            role="system",
        )

        job.status = SyncJobStatus.RUNNING
        job.started_at = _now()
        job.finished_at = None
        job.error_message = None
        job.attempts = int(job.attempts or 0) + 1
        job.stats = {"resource": _enum_value(job.resource), "progress": {"pages": 0, "fetched": 0}}
        self.session.commit()

        # --- 复验 platform 账号 / 店铺授权 / 凭证 / 能力门控（fail-closed）---
        try:
            access: StoreAccessContext = resolve_biz_access(
                self.session, worker_ctx, job.store_id,
                client=self.client, registry=self.registry,
            )
        except BizStoreAccessError as exc:
            return self._fail_job(job, type(exc).__name__, str(exc))
        except TenantAccessError:
            return self._fail_job(job, "TenantAccessError", "跨租户访问被拒绝")

        # --- 增量游标 ---
        since = None
        if job.job_type == SyncJobType.INCREMENTAL:
            cursor = self._get_cursor(job.store_id, job.resource)
            if cursor is not None and cursor.cursor_value:
                try:
                    since = int(cursor.cursor_value)
                except (TypeError, ValueError):
                    since = None

        started = _now()
        try:
            result = self.engine.sync(
                job.resource, access, store,
                scope=job.scope or {}, since=since,
                full=(job.job_type == SyncJobType.FULL),
            )
        except CatalogSyncTimeout as exc:
            self.session.rollback()
            return self._finish_partial(job.id, reason=f"timeout:{exc}")
        except (ShopeeAdapterError, CatalogSyncScopeError) as exc:
            self.session.rollback()
            return self._fail_job_by_id(job.id, type(exc).__name__, str(exc))
        except Exception as exc:  # noqa: BLE001 - 兜底：任何异常记为 FAILED（可追踪）
            self.session.rollback()
            return self._fail_job_by_id(job.id, type(exc).__name__, "同步执行异常")

        # 成功：更新游标 + 任务状态
        job = self.session.get(SyncJob, job_id)
        finished = _now()
        if result.next_cursor:
            self._upsert_cursor(job.store_id, job.resource, result.next_cursor, finished)

        if result.errors and (result.created + result.updated) == 0:
            job.status = SyncJobStatus.FAILED
        elif result.errors or result.truncated:
            job.status = SyncJobStatus.PARTIAL_SUCCESS
        else:
            job.status = SyncJobStatus.SUCCESS
        job.finished_at = finished
        job.error_message = "；".join(result.errors) if result.errors else None
        job.stats = {
            **result.as_dict(),
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "duration_ms": int((finished - started).total_seconds() * 1000),
        }
        self.session.commit()
        self.session.refresh(job)
        return serialize_job(job)

    def _finish_partial(self, job_id: int, *, reason: str) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        job.finished_at = _now()
        job.status = SyncJobStatus.PARTIAL_SUCCESS
        job.error_message = reason
        self.session.commit()
        self.session.refresh(job)
        return serialize_job(job)

    def _fail_job(self, job: SyncJob, code: str, message: str) -> dict:
        job.status = SyncJobStatus.FAILED
        job.finished_at = _now()
        job.error_message = f"{code}: {message}" if message else code
        self.session.commit()
        self.session.refresh(job)
        return serialize_job(job)

    def _fail_job_by_id(self, job_id: int, code: str, message: str) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        return self._fail_job(job, code, message)

    # --- 游标 ---
    def _get_cursor(self, store_id: int, resource: SyncResource) -> SyncCursor | None:
        stmt = select(SyncCursor).where(
            SyncCursor.organization_id == self.context.organization_id,
            SyncCursor.store_id == store_id,
            SyncCursor.resource == resource,
        )
        return self.session.execute(stmt).scalars().first()

    def _upsert_cursor(self, store_id: int, resource: SyncResource, value: str, at: datetime) -> None:
        cur = self._get_cursor(store_id, resource)
        if cur is None:
            kwargs = dict(
                organization_id=self.context.organization_id,
                store_id=store_id,
                resource=resource,
                cursor_value=value,
                last_synced_at=at,
            )
            _id = self._sqlite_next_id(SyncCursor)
            if _id is not None:
                kwargs["id"] = _id
            self.session.add(SyncCursor(**kwargs))
        else:
            cur.cursor_value = value
            cur.last_synced_at = at

    # ==================================================================
    # 配置触发（run_now / run_due）
    # ==================================================================
    def run_config_now(self, config_id: int) -> dict:
        cfg = self._get(config_id)
        job, dedup = self.create_job(
            cfg.store_id,
            cfg.resource.value,
            job_type=cfg.job_type.value,
            scope=cfg.scope or {},
            requested_by_user_id=self.context.user_id,
            dedup=True,
        )
        result = self.run_job(job.id)
        # 回写配置最近运行状态/下次时间
        cfg2 = self.session.get(SyncConfig, cfg.id)
        if cfg2 is not None:
            cfg2.last_run_at = _now()
            cfg2.last_status = _enum_value(result.get("status"))
            cfg2.last_count = (result.get("stats") or {}).get("created", 0) + (result.get("stats") or {}).get("updated", 0)
            cfg2.next_run_at = _now() + timedelta(minutes=cfg2.interval_minutes)
            self.session.commit()
        out = dict(result)
        out["config_id"] = cfg.id
        out["deduplicated"] = dedup
        return out

    # 兼容旧接口名
    def run_now(self, config_id: int) -> dict:
        return self.run_config_now(config_id)

    def run_due(self) -> list[dict]:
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
                out.append(self.run_config_now(cfg.id))
            except (SyncError, BizStoreAccessError) as exc:
                out.append({"config_id": cfg.id, "status": "failed", "error": str(exc)})
        return out

    # ==================================================================
    # 查询 / 取消
    # ==================================================================
    def list_jobs(self, limit: int = 50, store_id: int | None = None) -> list[SyncJob]:
        stmt = select(SyncJob).where(SyncJob.organization_id == self.context.organization_id)
        if store_id is not None:
            stmt = stmt.where(SyncJob.store_id == store_id)
        stmt = stmt.order_by(SyncJob.id.desc()).limit(limit)
        return list(self.session.execute(stmt).scalars().all())

    def get_job(self, job_id: int) -> SyncJob:
        return self._get_job(job_id)

    def cancel_job(self, job_id: int) -> SyncJob:
        job = self._get_job(job_id)
        if job.status in (SyncJobStatus.SUCCESS, SyncJobStatus.PARTIAL_SUCCESS,
                          SyncJobStatus.FAILED, SyncJobStatus.CANCELLED):
            raise SyncError(f"任务已结束，不可取消: {_enum_value(job.status)}")
        job.status = SyncJobStatus.CANCELLED
        job.finished_at = _now()
        self.session.commit()
        self.session.refresh(job)
        return job

    # --- 读取本地镜像数据（只读，租户 + 店铺双重过滤）---
    def _read_store(self, store_id: int) -> Store:
        store = StoreRepository(self.session, self.context).get(store_id)
        if store is None:
            raise SyncConfigNotFound("店铺不存在")
        return store

    def list_synced(self, store_id: int, resource: str, *, limit: int = 100, offset: int = 0) -> list[dict]:
        self._read_store(store_id)
        org = self.context.organization_id
        if resource == SyncResource.PRODUCTS.value:
            stmt = (
                select(CatalogProduct)
                .where(CatalogProduct.organization_id == org, CatalogProduct.store_id == store_id)
                .order_by(CatalogProduct.id.desc()).offset(offset).limit(limit)
            )
            return [serialize_product(p) for p in self.session.execute(stmt).scalars().all()]
        if resource == SyncResource.ORDERS.value:
            stmt = (
                select(CatalogOrder)
                .where(CatalogOrder.organization_id == org, CatalogOrder.store_id == store_id)
                .order_by(CatalogOrder.id.desc()).offset(offset).limit(limit)
            )
            return [serialize_order(o) for o in self.session.execute(stmt).scalars().all()]
        if resource == SyncResource.INVENTORY.value:
            stmt = (
                select(CatalogInventory)
                .where(CatalogInventory.organization_id == org, CatalogInventory.store_id == store_id)
                .order_by(CatalogInventory.id.desc()).offset(offset).limit(limit)
            )
            return [serialize_inventory(i) for i in self.session.execute(stmt).scalars().all()]
        raise SyncInvalidResource(f"不支持读取的同步资源: {resource}")


# ======================================================================
# 序列化
# ======================================================================
def serialize_config(cfg: SyncConfig) -> dict:
    return {
        "id": cfg.id,
        "store_id": cfg.store_id,
        "resource": _enum_value(cfg.resource),
        "job_type": _enum_value(cfg.job_type),
        "sync_type": _enum_value(cfg.job_type),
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
        "job_id": job.id,
        "store_id": job.store_id,
        "organization_id": job.organization_id,
        "platform": _enum_value(job.platform),
        "resource": _enum_value(job.resource),
        "job_type": _enum_value(job.job_type),
        "sync_type": _enum_value(job.job_type),
        "status": _enum_value(job.status),
        "attempts": job.attempts,
        "idempotency_key": job.idempotency_key,
        "requested_by_user_id": job.requested_by_user_id,
        "scope": job.scope or {},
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
    "SyncJobNotFound",
    "serialize_config",
    "serialize_job",
]
