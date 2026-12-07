"""P2.8-03 同步编排 Service：配置 / 任务创建 / 执行 / 查询（P2.9-05 加固）。

架构（服务端任务创建，租户绑定 org/store/platform/sync_type）：
    Celery Beat → Sync Scheduler → SyncService.create_job（服务端绑定+去重）
    → Celery Task → SyncService.run_job（Worker 复验店铺归属+凭证，不只信消息 org）
    → Shopee Adapter（能力门控 + TokenManager 401 刷新重试）→ CatalogSyncEngine（归一化+幂等 upsert）→ DB

P2.9-05 加固点（本文件）：
- **合法状态机**：一切状态写入经 ``sync_state``（PENDING→RUNNING→SUCCESS/PARTIAL/FAILED/CANCELLED；
  终态不可变，非法转移 409）；幂等/重试合法。
- **分布式互斥锁**：``sync_lock``（Redis SET NX PX / 进程内），同 (org,job) 单 worker 执行；
  TTL 到期可恢复、按持有者 token 安全释放；获取失败即跳过（多 worker 安全）。
- **超时回收**：PENDING/RUNNING 超阈值 -> FAILED（``reap_stale_jobs``，阈值可配、> 锁 TTL），
  修复后不再永久阻塞后续同步。
- **断点续传**：进度检查点写入 ``job.checkpoint``（offset/cursor/pages_done/windows_done）；
  ``run_job(resume=True)`` 从检查点继续（配合资源级增量游标；截断/出错不早推游标）。
- **统计字段**：``job.stats`` 含 task_id/org/store/type/status/times/total/success/failed/retry/
  last_cursor/error/request_id；``job.reconciliation`` 为任务级对账快照。

安全不变量（fail-closed，保持 P2.8）：
- org 仅服务端解析；Worker 复验 store 归属 + 凭证 + 能力门控，不只信消息 org。
- 幂等/去重；真实 Shopee = NOT VERIFIED（无凭证/未联网）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, func, or_, and_
from sqlalchemy.orm import Session

from app.adapters.platforms.shopee.client import ShopeeClient
from app.adapters.platforms.shopee.exceptions import ShopeeAdapterError
from app.adapters.platforms.shopee.registry import CapabilityRegistry
from app.core.config import get_settings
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
from app.services.data_quality import build_reconciliation, reconciliation_from_result
from app.services.shopee_biz_access import (
    BizStoreAccessError,
    StoreAccessContext,
    resolve_biz_access,
)
from app.services.sync_lock import acquire_sync_lock, release_sync_lock
from app.services.sync_state import (
    SyncJobStateError,
    apply_transition,
    can_retry,
    can_transition,
    is_terminal,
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

# 可恢复 / 可重试状态：PENDING（首次）/ FAILED（修复后重试）。
_RETRYABLE = (SyncJobStatus.PENDING, SyncJobStatus.FAILED)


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
        self.settings = get_settings()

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

    def reap_stale_jobs(
        self, *, store_id: int | None = None, resource: SyncResource | None = None
    ) -> int:
        """回收卡死（worker 崩溃/被杀）的 PENDING/RUNNING 任务（P2.8 M3 / P2.9-05）。

        阈值来自配置（``sync_stale_running_seconds`` / ``sync_stale_pending_seconds``），均须
        大于锁 TTL，避免误回收仍在持锁执行的任务。仅动本租户（可选 store/resource 收窄）。
        RUNNING 以 ``started_at``（或心跳 heartbeat_at）为准，PENDING 以 ``created_at`` 为准。
        标记 FAILED + 错误码，使去重不再永久阻塞；修复后由下一次调度/手动触发重新入队（可重试）。
        返回被回收的任务数。
        """
        now = _now()
        run_cutoff = now - timedelta(seconds=int(self.settings.sync_stale_running_seconds))
        pend_cutoff = now - timedelta(seconds=int(self.settings.sync_stale_pending_seconds))
        conds = [SyncJob.organization_id == self.context.organization_id]
        if store_id is not None:
            conds.append(SyncJob.store_id == store_id)
        if resource is not None:
            conds.append(SyncJob.resource == resource)
        running_cond = and_(
            SyncJob.status == SyncJobStatus.RUNNING,
            or_(
                and_(SyncJob.heartbeat_at.is_not(None), SyncJob.heartbeat_at < run_cutoff),
                and_(SyncJob.heartbeat_at.is_(None), SyncJob.started_at.is_not(None), SyncJob.started_at < run_cutoff),
            ),
        )
        pending_cond = and_(
            SyncJob.status == SyncJobStatus.PENDING, SyncJob.created_at < pend_cutoff
        )
        stmt = select(SyncJob).where(*conds, or_(running_cond, pending_cond))
        reaped = 0
        for job in self.session.execute(stmt).scalars().all():
            code = (
                "stale_running_reaped"
                if _enum_value(job.status) == SyncJobStatus.RUNNING.value
                else "stale_pending_reaped"
            )
            try:
                apply_transition(job, SyncJobStatus.FAILED)
            except SyncJobStateError:
                continue
            job.last_error_code = code
            job.error_message = code
            job.finished_at = now
            reaped += 1
        if reaped:
            self.session.flush()
        return reaped

    def _reap_stale_running(self, store_id: int, resource: SyncResource) -> None:
        """兼容旧接口名：仅回收本店本资源的卡死任务。"""
        self.reap_stale_jobs(store_id=store_id, resource=resource)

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

        # 回收卡死任务后再去重（避免 worker 崩溃导致永久无法再同步）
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
            job_ref=f"sj_{uuid.uuid4().hex}",
            request_id=f"req_{uuid.uuid4().hex}",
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
    # 任务执行（锁 + 状态机 + 心跳 + 引擎 + 断点续传 + 对账）
    # ==================================================================
    def _get_job(self, job_id: int) -> SyncJob:
        job = self.session.get(SyncJob, job_id)
        if job is None or int(job.organization_id) != int(self.context.organization_id):
            raise SyncJobNotFound("同步任务不存在")
        return job

    def _local_total(self, resource: SyncResource, store_id: int) -> int:
        model = {
            SyncResource.PRODUCTS: CatalogProduct,
            SyncResource.ORDERS: CatalogOrder,
            SyncResource.INVENTORY: CatalogInventory,
        }.get(resource)
        if model is None:
            return 0
        return int(
            self.session.execute(
                select(func.count()).select_from(model).where(
                    model.organization_id == self.context.organization_id,
                    model.store_id == store_id,
                )
            ).scalar()
            or 0
        )

    def _build_stats(self, job: SyncJob, result, started: datetime, finished: datetime) -> dict:
        """构造丰富统计字段（task_id/org/store/type/status/times/total/success/failed/retry/
        last_cursor/error/request_id），并保留引擎明细。"""
        status = _enum_value(job.status)
        errors = list(getattr(result, "errors", []) or [])
        created = int(getattr(result, "created", 0))
        updated = int(getattr(result, "updated", 0))
        base = dict(result.as_dict()) if hasattr(result, "as_dict") else {}
        stats = {
            **base,
            "task_id": job.job_ref or job.id,
            "job_ref": job.job_ref,
            "organization_id": int(job.organization_id),  # 内部观测；序列化时按 L3 剔除
            "store_id": int(job.store_id),
            "sync_type": _enum_value(job.job_type),
            "status": status,
            "created_at": job.created_at.isoformat() if getattr(job, "created_at", None) else None,
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "duration_ms": int((finished - started).total_seconds() * 1000),
            "total": int(getattr(result, "fetched", 0)),
            "success": created + updated,
            "failed": len(errors),
            "retry": max(0, int(job.attempts or 0) - 1),
            "last_cursor": getattr(result, "next_cursor", None),
            "error": "；".join(errors) if errors else None,
            "request_id": job.request_id,
        }
        return stats

    def run_job(self, job_id: int, *, resume: bool = False) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        if self.context.role != "system" and int(job.organization_id) != int(self.context.organization_id):
            raise SyncJobNotFound("同步任务不存在")
        # 终态/进行中快速返回（不抢占锁）。
        if job.status == SyncJobStatus.CANCELLED:
            return serialize_job(job)
        if job.status == SyncJobStatus.RUNNING:
            # 另一 worker 执行中（或极短窗口内）；直接返回现状，避免重复执行。
            return serialize_job(job)
        if not can_retry(job.status):
            # 终态（SUCCESS/PARTIAL_SUCCESS）不可再执行。
            raise SyncJobStateError(f"任务处于终态 {_enum_value(job.status)}，不可执行")

        org_id = int(job.organization_id)
        # 分布式互斥锁：同 (org, job) 单 worker；获取失败即跳过（多 worker 安全）。
        lock_token = acquire_sync_lock(org_id, int(job.id))
        if lock_token is None:
            out = serialize_job(job)
            out["locked"] = True
            return out
        try:
            return self._run_job_locked(job_id, resume=resume)
        finally:
            release_sync_lock(org_id, int(job_id), lock_token)

    def _run_job_locked(self, job_id: int, *, resume: bool) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        # 锁内二次确认状态（可能被并发改变）。
        if not can_retry(job.status):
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

        # 状态机：PENDING/FAILED -> RUNNING（合法转移；终态已在上面排除）。
        apply_transition(job, SyncJobStatus.RUNNING)
        job.started_at = _now()
        job.finished_at = None
        job.error_message = None
        job.last_error_code = None
        job.heartbeat_at = _now()
        job.attempts = int(job.attempts or 0) + 1
        if not job.request_id:
            job.request_id = f"req_{uuid.uuid4().hex}"
        job.stats = {"resource": _enum_value(job.resource), "progress": {"pages": 0, "fetched": 0}}
        self.session.commit()

        # --- 复验 platform 账号 / 店铺授权 / 凭证 / 能力门控（fail-closed；TokenManager 已注入）---
        try:
            access: StoreAccessContext = resolve_biz_access(
                self.session, worker_ctx, job.store_id,
                client=self.client, registry=self.registry,
            )
        except BizStoreAccessError as exc:
            return self._fail_job(job, type(exc).__name__, str(exc))
        except TenantAccessError:
            return self._fail_job(job, "TenantAccessError", "跨租户访问被拒绝")

        # --- 增量游标 + 断点续传检查点 ---
        since = None
        if job.job_type == SyncJobType.INCREMENTAL:
            cursor = self._get_cursor(job.store_id, job.resource)
            if cursor is not None and cursor.cursor_value:
                try:
                    since = int(cursor.cursor_value)
                except (TypeError, ValueError):
                    since = None
        resume_info: dict | None = None
        if resume and job.checkpoint:
            resume_info = dict(job.checkpoint)
            # 产品/订单可按检查点内的 last_update 覆盖 since（更精确续传点）。
            lu = resume_info.get("last_update")
            if lu is not None:
                try:
                    since = int(lu)
                except (TypeError, ValueError):
                    pass

        started = _now()
        progress: dict = {}
        if resume_info:
            progress.update(resume_info)

        def _on_progress(info: dict) -> None:
            progress.update(info)

        try:
            result = self.engine.sync(
                job.resource, access, store,
                scope=job.scope or {}, since=since,
                full=(job.job_type == SyncJobType.FULL),
                progress_cb=_on_progress,
                resume=resume_info,
            )
        except CatalogSyncTimeout as exc:
            self.session.rollback()
            return self._finish_partial(job.id, reason=f"timeout:{exc}", checkpoint=dict(progress))
        except (ShopeeAdapterError, CatalogSyncScopeError) as exc:
            self.session.rollback()
            return self._fail_job_by_id(
                job.id, type(exc).__name__, str(exc), checkpoint=dict(progress)
            )
        except SyncJobStateError:
            raise
        except Exception as exc:  # noqa: BLE001 - 兜底：任何异常记为 FAILED（可追踪）
            self.session.rollback()
            return self._fail_job_by_id(
                job.id, type(exc).__name__, "同步执行异常", checkpoint=dict(progress)
            )

        # 成功：更新游标 + 状态（状态机）+ 统计 + 对账 + 检查点
        job = self.session.get(SyncJob, job_id)
        finished = _now()
        if result.next_cursor:
            self._upsert_cursor(job.store_id, job.resource, result.next_cursor, finished)

        if result.errors and (result.created + result.updated) == 0:
            target = SyncJobStatus.FAILED
        elif result.errors or result.truncated:
            target = SyncJobStatus.PARTIAL_SUCCESS
        else:
            target = SyncJobStatus.SUCCESS
        apply_transition(job, target)
        job.finished_at = finished
        job.heartbeat_at = finished
        job.error_message = "；".join(result.errors) if result.errors else None
        job.last_error_code = (result.errors[0] if result.errors else None)
        job.checkpoint = {**progress, "next_cursor": result.next_cursor}
        local_total = self._local_total(job.resource, job.store_id)
        job.reconciliation = reconciliation_from_result(result, local_total=local_total)
        job.stats = self._build_stats(job, result, started, finished)
        self.session.commit()
        self.session.refresh(job)
        return serialize_job(job)

    def _finish_partial(self, job_id: int, *, reason: str, checkpoint: dict | None = None) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        if job.status == SyncJobStatus.RUNNING:
            apply_transition(job, SyncJobStatus.PARTIAL_SUCCESS)
        job.finished_at = _now()
        job.heartbeat_at = _now()
        job.error_message = reason
        job.last_error_code = "timeout"
        if checkpoint is not None:
            job.checkpoint = checkpoint
        self.session.commit()
        self.session.refresh(job)
        return serialize_job(job)

    def _fail_job(self, job: SyncJob, code: str, message: str, *, checkpoint: dict | None = None) -> dict:
        if job.status == SyncJobStatus.RUNNING:
            apply_transition(job, SyncJobStatus.FAILED)
        elif not is_terminal(job.status):
            apply_transition(job, SyncJobStatus.FAILED)
        job.finished_at = _now()
        job.heartbeat_at = _now()
        job.last_error_code = code
        job.error_message = f"{code}: {message}" if message else code
        if checkpoint is not None:
            job.checkpoint = checkpoint
        self.session.commit()
        self.session.refresh(job)
        return serialize_job(job)

    def _fail_job_by_id(
        self, job_id: int, code: str, message: str, *, checkpoint: dict | None = None
    ) -> dict:
        job = self.session.get(SyncJob, job_id)
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        return self._fail_job(job, code, message, checkpoint=checkpoint)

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
            except (SyncError, BizStoreAccessError, SyncJobStateError) as exc:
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

    def get_job_by_ref(self, job_ref: str) -> SyncJob:
        stmt = select(SyncJob).where(
            SyncJob.organization_id == self.context.organization_id,
            SyncJob.job_ref == str(job_ref),
        )
        job = self.session.execute(stmt).scalars().first()
        if job is None:
            raise SyncJobNotFound("同步任务不存在")
        return job

    def resolve_job_id(self, ref: str) -> int:
        """对外引用解析：支持不透明 ``job_ref``（sj_...）或兼容的数值 job_id。"""
        try:
            return self._get_job(int(ref)).id  # 数值：走租户校验
        except (TypeError, ValueError):
            pass
        job = self.get_job_by_ref(str(ref))
        return int(job.id)

    def cancel_job(self, job_id: int) -> SyncJob:
        job = self._get_job(job_id)
        if is_terminal(job.status):
            raise SyncError(f"任务已结束，不可取消: {_enum_value(job.status)}")
        apply_transition(job, SyncJobStatus.CANCELLED)
        job.finished_at = _now()
        job.heartbeat_at = _now()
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
    """任务投影（L3 最小暴露）。

    - **不含**内部租户/用户主键：``organization_id`` / ``requested_by_user_id``（含 stats 内的组织 id）；
    - 提供对外不透明引用 ``job_ref``（兼容保留数值 ``job_id`` 作为 org 作用域任务句柄，供既有 Web/MCP 契约）；
    - 统计字段对账/检查点/心跳可供观测。
    """
    stats = dict(job.stats or {})
    stats.pop("organization_id", None)
    stats.pop("requested_by_user_id", None)
    return {
        "id": job.id,
        "job_id": job.id,
        "job_ref": job.job_ref,
        "request_id": job.request_id,
        "store_id": job.store_id,
        "platform": _enum_value(job.platform),
        "resource": _enum_value(job.resource),
        "job_type": _enum_value(job.job_type),
        "sync_type": _enum_value(job.job_type),
        "status": _enum_value(job.status),
        "attempts": job.attempts,
        "idempotency_key": job.idempotency_key,
        "scope": job.scope or {},
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "heartbeat_at": job.heartbeat_at.isoformat() if job.heartbeat_at else None,
        "checkpoint": job.checkpoint,
        "reconciliation": job.reconciliation,
        "stats": stats,
        "error": job.error_message,
        "error_code": job.last_error_code,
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
